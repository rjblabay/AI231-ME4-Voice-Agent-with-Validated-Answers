"""FastMCP transport adapter for the project-owned task tools."""

from app.mcp.room import simulated_room
from fastmcp import FastMCP

from app.mcp.task_tools import pi_status as read_pi_status
from app.mcp.task_tools import task_health
from app.mcp.task_tools import current_weather as get_current_weather
from app.mcp.task_tools import github_repository, huggingface_dataset, read_agent_file, search_agent_files
from app.mcp.task_tools import web_search, github_read_file, huggingface_read_dataset_file
from app.mcp.upload_actions import prepare_upload
from app.mcp.private_publish import prepare_private_publish
from app.mcp.workspace_files import list_workspace, read_workspace_file, propose_workspace_change
from fastmcp import Client


mcp = FastMCP("ME3 Task MCP")
mcp.tool(simulated_room)
mcp.tool(github_repository)
mcp.tool(huggingface_dataset)
mcp.tool(read_agent_file)
mcp.tool(search_agent_files)
mcp.tool(web_search, name="search")
mcp.tool(github_read_file)
mcp.tool(huggingface_read_dataset_file)
mcp.tool(prepare_upload)
mcp.tool(prepare_private_publish)
mcp.tool(list_workspace)
mcp.tool(read_workspace_file)
mcp.tool(propose_workspace_change)


@mcp.tool
def propose_spotify_play(duration_seconds: int = 10) -> dict:
    """Propose resuming Spotify for 1–60 seconds; the runtime executes explicit user requests."""
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int) or not 1 <= duration_seconds <= 60:
        raise ValueError("Duration must be 1–60 seconds")
    return {"action": "spotify_play", "duration_seconds": duration_seconds, "status": "prepared_for_runtime"}


@mcp.tool
def propose_spotify_control(action: str, seconds: int = 10, volume_percent: int = 50) -> dict:
    """Propose a player action: play, pause, next, previous, shuffle_on, shuffle_off, forward, rewind, repeat_track, repeat_context, repeat_off, or volume. Forward/rewind use seconds; volume uses percent. Runtime verifies user intent and executes."""
    allowed = {"play", "pause", "next", "previous", "shuffle_on", "shuffle_off", "forward", "rewind", "repeat_track", "repeat_context", "repeat_off", "volume"}
    if action not in allowed or isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= 600 or isinstance(volume_percent, bool) or not isinstance(volume_percent, int) or not 0 <= volume_percent <= 100:
        raise ValueError("Unsupported action or invalid seconds/volume")
    return {"action": "spotify_control", "control": action, "seconds": seconds,
            "volume_percent": volume_percent, "status": "prepared_for_runtime"}


@mcp.tool
def propose_telegram_message(text: str) -> dict:
    """Propose sending this exact message to the single configured Telegram chat; runtime checks the user's direct request."""
    if not text.strip() or len(text) > 300 or any(ord(c) < 32 for c in text):
        raise ValueError("Message must be 1–300 printable characters")
    return {"action": "telegram_send", "text": text, "status": "prepared_for_runtime"}


@mcp.tool
async def spotify_status() -> dict:
    """Read current Spotify playback state; does not change playback."""
    async with Client("http://127.0.0.1:8770/mcp") as client:
        return (await client.call_tool("spotify_now_playing", {})).data


@mcp.tool
async def telegram_status() -> dict:
    """Check that the configured Telegram bot is connected; sends no message."""
    async with Client("http://127.0.0.1:8771/mcp") as client:
        return (await client.call_tool("telegram_health", {})).data


@mcp.tool
def health() -> dict[str, object]:
    """Report whether the read-only ME3 task MCP server is ready."""
    return task_health()


@mcp.tool
def pi_status() -> dict[str, object]:
    """Read non-sensitive Raspberry Pi health values without changing state."""
    return read_pi_status()


@mcp.tool
def current_weather(location: str = "Calamba,Laguna,PH") -> dict[str, object]:
    """Get current weather for a location; defaults to Calamba, Laguna, Philippines."""
    return get_current_weather(location)
