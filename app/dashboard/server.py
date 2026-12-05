"""Local-only dashboard for the Pi voice agent and its existing MCP services."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import socket
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastmcp import Client
from pydantic import BaseModel
from app.mcp.room import RoomSettings, simulated_room
from app.mcp.workspace_files import _parts, _directory_fd, _read_regular

ROOT = Path(__file__).resolve().parents[2]
TASK_URL = "http://127.0.0.1:8766/mcp"
SPOTIFY_URL = "http://127.0.0.1:8770/mcp"
messages = deque(maxlen=80)
voice = {"pid": None, "phase": "offline"}
cache = {"weather": None, "pi": None, "spotify": None, "files": None}
errors = {key: "Waiting for service" for key in cache}


class Events(asyncio.DatagramProtocol):
    def datagram_received(self, raw, addr):
        if addr[0] != "127.0.0.1" or len(raw) > 8192:
            return
        try:
            data = json.loads(raw)
            kind, pid = data.get("type"), data.get("pid")
            text = data.get("text", "")
            if kind not in {"user", "assistant", "listening", "interrupted", "stopped"} or type(pid) is not int or not isinstance(text, str):
                return
            voice.update(pid=pid, phase="offline" if kind == "stopped" else "listening")
            if kind in {"user", "assistant"}:
                messages.append({"role": kind, "text": text[:1500], "time": time.time()})
        except (ValueError, TypeError, AttributeError):
            return


async def call(url, name, args=None):
    async with Client(url) as client:
        return (await client.call_tool(name, args or {})).data


async def refresh(key, url, name, args, delay):
    while True:
        try:
            result = await asyncio.wait_for(call(url, name, args), timeout=16)
            cache[key] = result
            errors[key] = None
        except Exception:
            cache[key] = None
            errors[key] = "Service unavailable"
        await asyncio.sleep(delay)


@asynccontextmanager
async def lifespan(app):
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(Events, local_addr=("127.0.0.1", 8792), family=socket.AF_INET)
    jobs = [asyncio.create_task(refresh(*item)) for item in [
        ("weather", TASK_URL, "current_weather", {}, 600),
        ("pi", TASK_URL, "pi_status", {}, 15),
        ("files", TASK_URL, "list_workspace", {}, 15),
        ("spotify", SPOTIFY_URL, "spotify_now_playing", {}, 6),
    ]]
    try:
        yield
    finally:
        transport.close()
        for job in jobs: job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def local_requests_only(request: Request, call_next):
    # The dashboard is served over a local SSH tunnel. Restrict Host and Origin
    # as well as the listening interface to reduce browser-based cross-site calls.
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if host not in {"127.0.0.1:8780", "localhost:8780"} or (origin and origin not in {"http://127.0.0.1:8780", "http://localhost:8780"}):
        return JSONResponse({"error": "Local dashboard access only"}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def voice_status():
    pid = voice["pid"]
    if pid and voice["phase"] != "offline":
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            if b"app.live_voice" in cmdline:
                return voice["phase"]
        except OSError:
            pass
    for entry in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            if b"app.live_voice" in entry.read_bytes().split(b"\0"):
                return "running"
        except OSError:
            pass
    return "offline"


@app.get("/api/state")
async def state():
    return {"voice": voice_status(), "messages": list(messages), "data": {**cache, "room": await asyncio.to_thread(simulated_room)}, "errors": errors}


@app.post("/api/room")
def update_room(settings: RoomSettings, request: Request):
    if request.headers.get("x-me3-dashboard") != "1":
        raise HTTPException(403, "Dashboard request required")
    return simulated_room(**settings.model_dump(exclude_none=True))


class Control(BaseModel):
    action: str


@app.post("/api/spotify")
async def spotify_control(control: Control, request: Request):
    if request.headers.get("x-me3-dashboard") != "1":
        raise HTTPException(403, "Dashboard request required")
    if control.action not in {"play", "pause", "next", "previous", "shuffle_on", "shuffle_off"}:
        raise HTTPException(400, "Unsupported action")
    try:
        result = await asyncio.wait_for(call(SPOTIFY_URL, "spotify_control", {"action": control.action}), timeout=16)
        cache["spotify"] = await asyncio.wait_for(call(SPOTIFY_URL, "spotify_now_playing"), timeout=16)
        errors["spotify"] = None
        return result
    except Exception:
        raise HTTPException(503, "Spotify command failed. Check the active device.") from None


@app.get("/preview/{path:path}")
async def preview(path: str):
    """Render a workspace HTML file in a sandbox with scripts and network disabled."""
    if not path.casefold().endswith((".html", ".htm")):
        raise HTTPException(404, "Preview unavailable")
    try:
        parts = _parts(path)
        parent = _directory_fd(parts[:-1])
        try:
            content = _read_regular(parent, parts[-1], 128000).decode("utf-8")
        finally:
            os.close(parent)
    except (ValueError, OSError, UnicodeError):
        raise HTTPException(404, "Preview unavailable") from None
    return HTMLResponse(content, headers={
        "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'",
        "Referrer-Policy": "no-referrer",
    })


from app.dashboard.import_routes import router as import_router
app.include_router(import_router)
from app.dashboard.knowledge_routes import router as knowledge_router
app.include_router(knowledge_router)
app.mount("/", StaticFiles(directory=ROOT / "app/dashboard/static", html=True), name="dashboard")
