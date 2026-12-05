"""Allowlisted Telegram bot operations; sending requires explicit confirmation."""

import json
import os
from urllib.request import Request, urlopen

from fastmcp import FastMCP

mcp = FastMCP("ME3 Telegram MCP")


def _token() -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    return token


@mcp.tool
def telegram_health() -> dict[str, str]:
    """Check Telegram bot authentication without returning its token."""
    request = Request(f"https://api.telegram.org/bot{_token()}/getMe")
    with urlopen(request, timeout=10) as response:
        data = json.load(response)
    return {"status": "ok", "bot_username": data["result"].get("username", "")}


@mcp.tool
def send_telegram_message(chat_id: str, text: str, confirmed: bool = False) -> dict[str, str]:
    """Send text to an allowlisted chat only after user confirmation."""
    allowed = {item.strip() for item in os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",") if item.strip()}
    target = str(chat_id).strip()
    if not allowed or target not in allowed:
        raise ValueError("Recipient is not on the configured Telegram allowlist")
    if not confirmed:
        raise ValueError("Ask the user to confirm this exact message before sending")
    if not text.strip() or len(text) > 4096:
        raise ValueError("Message must contain 1–4096 characters")
    payload = json.dumps({"chat_id": target, "text": text}).encode()
    request = Request(f"https://api.telegram.org/bot{_token()}/sendMessage", data=payload, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=10) as response:
        data = json.load(response)
    return {"status": "sent", "message_id": str(data["result"]["message_id"])}
