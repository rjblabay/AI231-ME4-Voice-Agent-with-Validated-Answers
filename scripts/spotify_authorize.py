"""Run one local Spotify PKCE authorization without exposing callback codes."""
import asyncio
import html
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from fastmcp import Client


async def call(name, args=None):
    async with Client("http://127.0.0.1:8770/mcp") as client:
        result = await client.call_tool(name, args or {})
        return result.data


redirect = urlparse(os.environ.get("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8769/callback"))
if redirect.scheme != "http" or redirect.hostname != "127.0.0.1" or not redirect.port:
    raise SystemExit("Spotify redirect must be an explicit http://127.0.0.1:<port>/ path")


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # The callback URL contains a short-lived authorization code.

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path != redirect.path:
            self.send_error(404)
            return
        try:
            if "error" in query:
                raise ValueError("Spotify authorization was denied")
            result = asyncio.run(call("spotify_complete_authorization", {"code": query["code"][0], "state": query["state"][0]}))
            message = "Spotify authorized. You may close this window."
            print("AUTHORIZED", result, flush=True)
        except Exception:
            message = "Authorization failed. Return to the terminal for help."
            print("AUTHORIZATION_FAILED", flush=True)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html.escape(message).encode())
        self.server.finished = True


server = HTTPServer(("127.0.0.1", redirect.port), Callback)
server.timeout = 300
server.finished = False
result = asyncio.run(call("spotify_authorization_url"))
print("OPEN THIS URL ON THE RASPBERRY PI:", result["authorization_url"], flush=True)
while not server.finished:
    server.handle_request()
