import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from bridge import BRIDGE_HOST, BRIDGE_PORT, CALLBACK_TOKEN_FILE
from cloud_outbox import CloudOutbox
from cloud_reporter import stage_notice

server = FastMCP("astrbot-codex-bridge")
read = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = build_opener(ProxyHandler({}), NoRedirects())


def request(route, body=None):
    data_dir = Path(os.environ["ASTRBOT_CODEX_BRIDGE_DATA_DIR"])
    token = (data_dir / CALLBACK_TOKEN_FILE).read_text(encoding="ascii").strip()
    data = None if body is None else json.dumps(body).encode("utf-8")
    port = int(os.environ.get("ASTRBOT_CODEX_BRIDGE_PORT", str(BRIDGE_PORT)))
    req = Request(
        f"http://{BRIDGE_HOST}:{port}{route}",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with opener.open(req, timeout=95) as response:
            return json.loads(response.read(4 * 1024 * 1024))
    except HTTPError as exc:
        summary = "Request failed."
        try:
            details = json.loads(exc.read(8192))
            summary = details.get("error") or details.get("message") or summary
        except (ValueError, AttributeError):
            pass
        raise RuntimeError(f"HTTP {exc.code}: {summary}") from None


@server.tool(annotations=read)
def astrbot_status() -> dict:
    """Read live AstrBot/Codex bridge status."""
    if cloud_dir := os.environ.get("ASTRBOT_CODEX_CLOUD_REPORT_DIR"):
        outbox = CloudOutbox(Path(cloud_dir))
        try:
            return {"mode": "cloud", "outbox": outbox.counts()}
        finally:
            outbox.db.close()
    return request("/status")


@server.tool()
def astrbot_notify(message: str, session: str = "") -> dict:
    """Hand a Codex result to AstrBot as a background event for the paired conversation. AstrBot controls any reply and further actions; acceptance does not mean a user message was sent."""
    if cloud_dir := os.environ.get("ASTRBOT_CODEX_CLOUD_REPORT_DIR"):
        if session:
            raise ValueError("云端汇报会话由接收端 AstrBot 配置。")
        return stage_notice(Path(cloud_dir), message)
    payload = {"message": message}
    if session:
        payload["session"] = session
    return request("/notify", payload)


if __name__ == "__main__":
    server.run(transport="stdio")
