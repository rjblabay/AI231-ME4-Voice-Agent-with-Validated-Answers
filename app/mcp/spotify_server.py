"""Spotify PKCE setup and playback MCP tools."""

import base64
import hashlib
import json
import os
import secrets
import time
import asyncio
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastmcp import FastMCP

mcp = FastMCP("ME3 Spotify MCP")
_timed_pause_task = None
TOKEN_FILE = Path(os.environ.get("SPOTIFY_TOKEN_FILE", "~/.config/full-duplex-agent/spotify-token.json")).expanduser()
SCOPES = "user-read-playback-state user-modify-playback-state"


def _client_id() -> str:
    value = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
    if not value:
        raise RuntimeError("SPOTIFY_CLIENT_ID is not configured")
    return value


@mcp.tool
def spotify_authorization_url() -> dict[str, str]:
    """Start Spotify PKCE authorization; open the returned URL and approve access."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    redirect = os.environ.get("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8769/callback")
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.parent.chmod(0o700)
    TOKEN_FILE.write_text(json.dumps({"state": state, "verifier": verifier}))
    TOKEN_FILE.chmod(0o600)
    query = urlencode({"client_id": _client_id(), "response_type": "code", "redirect_uri": redirect, "scope": SCOPES, "state": state, "code_challenge_method": "S256", "code_challenge": challenge})
    return {"authorization_url": "https://accounts.spotify.com/authorize?" + query, "redirect_uri": redirect}


@mcp.tool
def spotify_complete_authorization(code: str, state: str) -> dict[str, str]:
    """Exchange the callback code after validating the PKCE state."""
    saved = json.loads(TOKEN_FILE.read_text())
    if not secrets.compare_digest(state, saved.get("state", "")):
        raise ValueError("Spotify authorization state mismatch")
    redirect = os.environ.get("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8769/callback")
    payload = urlencode({"client_id": _client_id(), "grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "code_verifier": saved["verifier"]}).encode()
    req = Request("https://accounts.spotify.com/api/token", data=payload, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urlopen(req, timeout=15) as response:
        token = json.load(response)
    saved.update({"access_token": token["access_token"], "refresh_token": token.get("refresh_token", ""), "expires_at": int(time.time()) + int(token.get("expires_in", 3600))})
    TOKEN_FILE.write_text(json.dumps(saved))
    TOKEN_FILE.chmod(0o600)
    return {"status": "authorized", "scopes": token.get("scope", "")}


def _spotify_request(path: str, method: str = "GET"):
    saved = json.loads(TOKEN_FILE.read_text())
    if int(saved.get("expires_at", 0)) <= int(time.time()):
        if not saved.get("refresh_token"):
            raise RuntimeError("Spotify authorization is missing; reauthorize to continue")
        payload = urlencode({"grant_type": "refresh_token", "refresh_token": saved["refresh_token"], "client_id": _client_id()}).encode()
        req = Request("https://accounts.spotify.com/api/token", data=payload, headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urlopen(req, timeout=15) as response:
                refreshed = json.load(response)
        except Exception:
            raise RuntimeError("Spotify token refresh failed; reauthorize if expired or revoked") from None
        saved["access_token"] = refreshed["access_token"]
        saved["refresh_token"] = refreshed.get("refresh_token", saved["refresh_token"])
        saved["expires_at"] = int(time.time()) + int(refreshed.get("expires_in", 3600))
        TOKEN_FILE.write_text(json.dumps(saved))
        TOKEN_FILE.chmod(0o600)
    req = Request("https://api.spotify.com/v1/" + path, method=method, headers={"Authorization": "Bearer " + saved["access_token"]})
    try:
        with urlopen(req, timeout=12) as response:
            if method != "GET":
                return response.status, {}
            body = response.read()
            return response.status, json.loads(body) if body else {}
    except Exception as exc:
        if getattr(exc, "code", None) == 204:
            return 204, {}
        raise


@mcp.tool
def spotify_now_playing() -> dict[str, object]:
    """Read the current Spotify track and playback state."""
    status, data = _spotify_request("me/player")
    if status == 204 or not data:
        return {"playing": False}
    item = data.get("item") or {}
    return {"playing": bool(data.get("is_playing")), "track": item.get("name", ""), "artists": [a.get("name", "") for a in item.get("artists", [])]}


@mcp.tool
def spotify_playback(action: str, confirmed: bool = False) -> dict[str, str]:
    """Pause or resume Spotify after explicit user confirmation."""
    if action not in {"play", "pause"}:
        raise ValueError("action must be play or pause")
    if not confirmed:
        raise ValueError("Ask the user to confirm this playback change")
    status, _ = _spotify_request("me/player/" + action, method="PUT")
    return {"status": "ok" if status in (200, 202, 204) else str(status), "action": action}


@mcp.tool
async def spotify_start_timed(duration_seconds: int) -> dict:
    """Start playback and independently pause after the requested duration."""
    global _timed_pause_task
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int) or not 1 <= duration_seconds <= 60:
        raise ValueError("Duration must be 1–60 seconds")
    await _cancel_timed_pause()
    _, data = await asyncio.to_thread(_spotify_request, "me/player/devices")
    devices = [d for d in data.get("devices", []) if d.get("id") and not d.get("is_restricted")]
    if not devices:
        raise ValueError("No available Spotify device; open Spotify and start playback first")
    device = next((d for d in devices if d.get("is_active")), devices[0])
    query = "?" + urlencode({"device_id": device["id"]})
    await asyncio.to_thread(_spotify_request, "me/player/play" + query, "PUT")
    async def pause_later():
        global _timed_pause_task
        try:
            await asyncio.sleep(duration_seconds)
            request = asyncio.create_task(asyncio.to_thread(_spotify_request, "me/player/pause" + query, "PUT"))
            try:
                await asyncio.shield(request)
            except asyncio.CancelledError:
                await request
                raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print("Timed Spotify pause failed:", type(exc).__name__, flush=True)
        finally:
            if _timed_pause_task is asyncio.current_task():
                _timed_pause_task = None
    _timed_pause_task = asyncio.create_task(pause_later())
    return {"status": "playing", "seconds": duration_seconds}


async def _cancel_timed_pause():
    global _timed_pause_task
    task, _timed_pause_task = _timed_pause_task, None
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@mcp.tool
async def spotify_play_for(duration_seconds: int) -> dict:
    """Resume the active Spotify device and pause it after a bounded duration."""
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int) or not 1 <= duration_seconds <= 60:
        raise ValueError("Duration must be 1–60 seconds")
    _, data = await asyncio.to_thread(_spotify_request, "me/player/devices")
    devices = [d for d in data.get("devices", []) if d.get("id") and not d.get("is_restricted")]
    if not devices:
        raise ValueError("No available Spotify device; open Spotify and start playback first")
    device = next((d for d in devices if d.get("is_active")), devices[0])
    query = "?" + urlencode({"device_id": device["id"]})
    attempted = False
    try:
        attempted = True
        play_task = asyncio.create_task(asyncio.to_thread(_spotify_request, "me/player/play" + query, "PUT"))
        try:
            await asyncio.shield(play_task)
        except asyncio.CancelledError:
            try:
                await play_task
            finally:
                raise
        await asyncio.sleep(duration_seconds)
    finally:
        if attempted:
            await asyncio.shield(asyncio.to_thread(_spotify_request, "me/player/pause" + query, "PUT"))
    return {"status": "paused_after_playback", "seconds": duration_seconds}


@mcp.tool
async def spotify_control(action: str, seconds: int = 10, volume_percent: int = 50) -> dict:
    """Control the available Spotify Connect player; invoked after voice confirmation."""
    allowed = {"play", "pause", "next", "previous", "shuffle_on", "shuffle_off", "forward", "rewind", "repeat_track", "repeat_context", "repeat_off", "volume"}
    if action not in allowed:
        raise ValueError("Unsupported Spotify action")
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= 600:
        raise ValueError("Seconds must be 1–600")
    if isinstance(volume_percent, bool) or not isinstance(volume_percent, int) or not 0 <= volume_percent <= 100:
        raise ValueError("Volume must be 0–100")
    if action in ("play", "pause"):
        await _cancel_timed_pause()
    _, data = await asyncio.to_thread(_spotify_request, "me/player/devices")
    devices = [item for item in data.get("devices", []) if item.get("id") and not item.get("is_restricted")]
    if not devices:
        raise ValueError("No Spotify device found; open Spotify and start playback")
    device = next((item for item in devices if item.get("is_active")), devices[0])
    params = {"device_id": device["id"]}
    method = "PUT"
    if action in ("play", "pause"):
        endpoint = action
    elif action in ("next", "previous"):
        endpoint, method = action, "POST"
    elif action in ("shuffle_on", "shuffle_off"):
        endpoint = "shuffle"
        params["state"] = "true" if action == "shuffle_on" else "false"
    elif action in ("repeat_track", "repeat_context", "repeat_off"):
        endpoint = "repeat"
        params["state"] = action.removeprefix("repeat_")
    elif action == "volume":
        endpoint = "volume"
        params["volume_percent"] = volume_percent
    else:
        _, state = await asyncio.to_thread(_spotify_request, "me/player")
        if not state or state.get("progress_ms") is None:
            raise ValueError("No track position available to seek")
        progress = int(state["progress_ms"])
        length = (state.get("item") or {}).get("duration_ms")
        position = max(0, progress + (seconds * 1000 if action == "forward" else -seconds * 1000))
        if length:
            position = min(position, max(0, int(length) - 1))
        endpoint = "seek"
        params["position_ms"] = position
    status, _ = await asyncio.to_thread(_spotify_request, "me/player/" + endpoint + "?" + urlencode(params), method)
    return {"status": "accepted", "action": action, "http_status": status, "device": device.get("name", "")}
