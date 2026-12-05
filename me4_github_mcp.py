"""ME4's scoped GitHub import and cited text search MCP."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from app.task_engine import Tasks, Retryable
from urllib.parse import urlparse

from fastmcp import FastMCP
from app.remote_repositories import repository_read, prepare_repository_change
from app.mcp.task_tools import web_search
from app.mcp.task_server import (
    propose_spotify_play, propose_spotify_control, propose_telegram_message,
    spotify_status, telegram_status, current_weather, pi_status, simulated_room,
)
from app.mcp.workspace_files import list_workspace, read_workspace_file, propose_workspace_change

mcp = FastMCP("ME4 GitHub knowledge")
mcp.tool(repository_read)
mcp.tool(prepare_repository_change)
mcp.tool(web_search, name='search')
mcp.tool(list_workspace)
mcp.tool(read_workspace_file)
mcp.tool(propose_workspace_change)
for capability in (propose_spotify_play, propose_spotify_control, propose_telegram_message,
                   spotify_status, telegram_status, current_weather, pi_status, simulated_room):
    mcp.tool(capability)
from app.knowledge_tools import TOOLS as knowledge_tools
for knowledge_tool in knowledge_tools:
    mcp.tool(knowledge_tool)
ROOT = Path(__file__).resolve().parent / "data" / "github_collections"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")
WORD = re.compile(r"[a-z0-9]+")
DB = ROOT / "jobs.sqlite3"
tasks = Tasks(Path(__file__).resolve().parent / 'data/tasks/tasks.sqlite3')


def github_job(context, payload):
    return import_github_repository(payload['repository'], context=context)


@mcp.tool
def start_github_import(repository: str) -> dict:
    """Start a GitHub import in the background and immediately return a durable task ID; other questions may proceed."""
    owner, repo = reference(repository)
    normalized = f"{owner}/{repo}"
    return tasks.create('github_import', f'Import {normalized}', {'repository': normalized})


@mcp.tool
def github_import_status(task_id: str) -> dict:
    """Report actual state of a background GitHub import; completed result includes the pinned commit."""
    return tasks.get(task_id)


@mcp.tool
def task_list() -> list:
    """List durable jobs and their actual checkpoints and results."""
    return [_task_view(job) for job in tasks.list()]


def _task_view(job):
    if job['kind'] == 'document_extract':
        from app.document_pipeline import Documents
        job = {**job, 'extraction': Documents().summary(job['payload']['import_id'])}
    if job['kind'] == 'research_report':
        job = {**job, 'checkpoints': {name: 'saved' for name in job['checkpoints']}}
    return job


@mcp.tool
def task_status(task_id: str) -> dict:
    """Actual saved state, scope, completed steps, result and recent execution events."""
    return {**_task_view(tasks.get(task_id)), 'events': tasks.events(task_id)[-30:]}


@mcp.tool
def task_control(task_id: str, action: str) -> dict:
    """Pause, resume or cancel a task. Controls take effect between bounded stages."""
    return tasks.control(task_id, action)


@mcp.tool
def task_inbox(acknowledge: str = '') -> list:
    """Read undelivered results. Acknowledge an ID only after presenting its result."""
    return [_task_view(job) for job in tasks.inbox(acknowledge or None)]


def reference(value: str) -> tuple[str, str]:
    value = value.strip()
    if value.startswith("https://"):
        parsed = urlparse(value)
        if parsed.scheme != "https" or parsed.netloc != "github.com" or parsed.query or parsed.fragment:
            raise ValueError("Expected a github.com repository URL")
        value = parsed.path.strip("/")
    parts = value.removesuffix(".git").split("/")
    if len(parts) != 2 or not all(NAME.fullmatch(part) and part not in (".", "..") for part in parts):
        raise ValueError("Expected OWNER/REPO or https://github.com/OWNER/REPO")
    return parts[0], parts[1]


def _git(*args: str, timeout: int = 30) -> str:
    result = subprocess.run(["git", "-c", "protocol.file.allow=never", "-c", "core.hooksPath=/dev/null", *args],
                            capture_output=True, text=True, timeout=timeout, check=False,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"})
    if result.returncode:
        raise RuntimeError("GitHub acquisition failed; verify repository access and network")
    return result.stdout.strip()


def _manifest(folder: Path, owner: str, repo: str, commit: str) -> dict:
    files = []
    for relative in _git("-C", str(folder), "ls-files", "-z").split("\0"):
        if not relative:
            continue
        path = folder / relative
        if path.is_symlink() or not path.is_file() or any(p.startswith(".") for p in Path(relative).parts):
            continue
        size = path.stat().st_size
        if size > 20_000_000:
            files.append({"path": relative, "size": size, "status": "too_large"})
            continue
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        files.append({"path": relative, "size": size, "sha256": digest.hexdigest(),
                      "status": "searchable" if path.suffix.lower() in {".md", ".txt", ".rst"} else "unsupported"})
    return {"repository": f"{owner}/{repo}", "commit": commit, "files": files,
            "searchable_files": sum(x["status"] == "searchable" for x in files)}


def import_github_repository(repository: str, *, context=None) -> dict:
    """Download a public OWNER/REPO from GitHub directly to this Pi; pin commit and index text. No code is executed."""
    owner, repo = reference(repository)
    ROOT.mkdir(parents=True, exist_ok=True)
    destination = ROOT / f"{owner}-{repo}"
    destination.mkdir(exist_ok=True)
    def acquire():
      with tempfile.TemporaryDirectory(prefix=".incoming-", dir=destination) as temporary:
        checkout = Path(temporary) / "checkout"
        _git("clone", "--depth", "1", "--single-branch", "--no-tags", "--config", "submodule.recurse=false",
             f"https://github.com/{owner}/{repo}.git", str(checkout), timeout=600)
        commit = _git("-C", str(checkout), "rev-parse", "HEAD")
        target = destination / commit
        if target.exists():
            checkout = target
        else:
            checkout.rename(target)
            checkout = target
        return commit
    try:
        commit = context.step('acquire', acquire) if context else acquire()
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        raise Retryable() from exc
    def index():
        manifest = _manifest(destination / commit, owner, repo, commit)
        temporary = destination / f"{commit}.json.tmp"
        temporary.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        temporary.replace(destination / f"{commit}.json")
        return {'manifest': str(destination / f'{commit}.json')}
    if context:
        context.step('index', index)
    else:
        index()
    manifest = json.loads((destination / f'{commit}.json').read_text(encoding='utf-8'))
    from app.import_pipeline import register_directory
    import_manifest = register_directory('github', f'{owner}/{repo}', commit,
                                         destination / commit, manifest['files'])
    def activate():
        temporary = ROOT / 'active.json.tmp'
        temporary.write_text(json.dumps({'repository': f'{owner}/{repo}', 'commit': commit}), encoding='utf-8')
        temporary.replace(ROOT / 'active.json')
        return {'commit': commit}
    if context:
        context.step('activate', activate)
    else:
        activate()
    return {"status": "ready", "repository": manifest["repository"], "commit": commit,
            "import_manifest": import_manifest,
            "files": len(manifest["files"]), "searchable_files": manifest["searchable_files"],
            "limitations": "Only repository Markdown/TXT/RST is searchable; linked external PDFs are not imported."}


@mcp.tool
def search_imported_knowledge(question: str) -> dict:
    """Find exact source lines in the active imported GitHub repository. Cite returned commit/path/line; do not invent unsupported facts."""
    if not question.strip() or len(question) > 500:
        raise ValueError("Question must contain 1-500 characters")
    active = json.loads((ROOT / "active.json").read_text(encoding="utf-8"))
    owner, repo = reference(active["repository"])
    commit = active["commit"]
    destination = ROOT / f"{owner}-{repo}"
    manifest = json.loads((destination / f"{commit}.json").read_text(encoding="utf-8"))
    wanted = set(WORD.findall(question.lower())) - {"what", "which", "where", "when", "who", "how", "the", "is", "are", "does", "this", "repo", "repository", "about", "tell", "me"}
    if not wanted:
        return {"status": "insufficient_evidence", "evidence": []}
    ranked = []
    for item in manifest["files"]:
        if item["status"] != "searchable" or item["size"] > 1_000_000:
            continue
        path = destination / commit / item["path"]
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            line = line.strip()
            score = len(wanted & set(WORD.findall(line.lower())))
            if score and len(line) >= 12:
                ranked.append((score, {"text": line[:500], "repository": active["repository"], "commit": commit,
                                       "path": item["path"], "line": number,
                                       "url": f"https://github.com/{owner}/{repo}/blob/{commit}/{item['path']}#L{number}"}))
    ranked.sort(key=lambda row: -row[0])
    return {"status": "evidence_found" if ranked else "insufficient_evidence", "evidence": [row[1] for row in ranked[:5]],
            "coverage": {"searchable_files": manifest["searchable_files"], "total_files": len(manifest["files"])}}


def _recover_jobs():
    # Preserve legacy IDs and completed results; unfinished jobs enter the new queue.
    if not DB.exists():
        return
    import sqlite3
    with sqlite3.connect(DB) as db:
        rows = db.execute('SELECT id,repository,state,result FROM jobs').fetchall()
    for task_id, repository, state, result in rows:
        reference(repository)
        with tasks.db() as db:
            if db.execute('SELECT 1 FROM tasks WHERE id=?', (task_id,)).fetchone():
                continue
        tasks.create('github_import', f'Import {repository}', {'repository': repository}, task_id)
        if state in ('completed', 'failed'):
            with tasks.db() as db:
                db.execute('UPDATE tasks SET state=?,result=?,notified=1 WHERE id=? AND state="queued"',
                           (state, result, task_id))


_recover_jobs()
