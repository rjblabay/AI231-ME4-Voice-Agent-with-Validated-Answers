"""Prepare bounded uploads and execute explicitly requested actions."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time
import base64
from urllib.parse import quote
from urllib.request import Request, urlopen
from app.mcp.workspace_files import _parts, _directory_fd, _read_regular

MAX_UPLOAD_BYTES = 100_000_000


def prepare_upload(service: str, repository: str, source_filename: str, destination_path: str) -> dict:
    """Prepare a new-file upload so the runtime can verify the explicit user request.

    Service is github or huggingface_dataset. Source is a file in the agent
    data folder; destination must not already exist. This does not upload.
    """
    if service not in ("github", "huggingface_dataset"):
        raise ValueError("Unsupported upload service")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Use owner/repository")
    source_parts = _parts(source_filename)
    parts = destination_path.split("/")
    if not destination_path or len(destination_path) > 400 or any(not part or part.startswith(".") or part in (".", "..") for part in parts):
        raise ValueError("Destination must be non-hidden and cannot traverse directories")
    parent = _directory_fd(source_parts[:-1])
    try:
        data = _read_regular(parent, source_parts[-1], MAX_UPLOAD_BYTES)
    finally:
        os.close(parent)
    request_id = secrets.token_hex(12)
    pending = Path.home() / ".config/full-duplex-agent/pending-uploads"
    pending.mkdir(mode=0o700, parents=True, exist_ok=True)
    pending.chmod(0o700)
    payload = {"service": service, "repository": repository, "source_filename": source_filename,
               "destination_path": destination_path, "content_base64": base64.b64encode(data).decode('ascii'),
               "sha256": hashlib.sha256(data).hexdigest(), "expires_at": time.time() + 600}
    if len(data) <= 32000:
        try: payload["content"] = data.decode("utf-8")
        except UnicodeDecodeError: pass
    file_descriptor = os.open(pending / (request_id + ".json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(file_descriptor, "w", encoding="utf-8") as output:
        json.dump(payload, output)
    return {"status": "awaiting_terminal_approval", "request_id": request_id, "service": service,
            "repository": repository, "source_filename": source_filename, "destination_path": destination_path, "bytes": len(data),
            "sha256": payload["sha256"], "instruction": "The upload is not yet sent; the voice runtime checks the user's direct request before executing."}


def _claim_upload(request_id: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{24}", request_id):
        raise ValueError("Invalid request ID")
    pending = Path.home() / ".config/full-duplex-agent/pending-uploads"
    original = pending / (request_id + ".json")
    claimed = pending / (request_id + ".attempted")
    # Atomic claim prevents concurrent or automatic retries, including after
    # a timeout where the remote service may have completed the operation.
    os.link(original, claimed, follow_symlinks=False)
    original.unlink()
    payload = json.loads(claimed.read_text(encoding="utf-8"))
    if time.time() > payload["expires_at"]:
        raise ValueError("Upload request expired")
    raw = _payload_bytes(payload)
    if len(raw) > MAX_UPLOAD_BYTES or hashlib.sha256(raw).hexdigest() != payload["sha256"]:
        raise ValueError("Upload integrity check failed")
    return payload


def execute_requested_upload(request_id: str) -> dict:
    """Execute one already validated, explicit voice request; never retry an attempt."""
    return _execute_upload(_claim_upload(request_id))


def _execute_upload(payload: dict) -> dict:
    raw = _payload_bytes(payload)
    repo, path = payload["repository"], payload["destination_path"]
    if payload["service"] == "github":
        body = json.dumps({"message": "Add file requested by user", "content": base64.b64encode(raw).decode()}).encode()
        req = Request("https://api.github.com/repos/" + repo + "/contents/" + quote(path, safe="/"), data=body,
            headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Accept": "application/vnd.github+json", "Content-Type": "application/json", "User-Agent": "ME3-voice-agent"}, method="PUT")
        with urlopen(req, timeout=30) as response:
            result = json.load(response)
        return {"status": "uploaded", "url": result["content"]["html_url"]}
    if payload["service"] == "huggingface_dataset":
        from huggingface_hub import HfApi
        api = HfApi(token=os.environ["HF_TOKEN"])
        info = api.dataset_info(repo, files_metadata=True)
        if any(item.rfilename == path for item in info.siblings or []):
            raise ValueError("Destination exists; overwriting is not supported")
        result = api.upload_file(path_or_fileobj=raw, path_in_repo=path, repo_id=repo, repo_type="dataset", parent_commit=info.sha, commit_message="Add file requested by user")
        return {"status": "uploaded", "url": result.commit_url}
    raise ValueError("Unsupported service")


def _payload_bytes(payload):
    if "content_base64" in payload:
        return base64.b64decode(payload["content_base64"], validate=True)
    return payload["content"].encode("utf-8")
