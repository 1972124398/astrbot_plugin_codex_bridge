"""Durable publishing for Codex reports, independent of local delivery."""

import asyncio
import json
import sqlite3
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout


TOPIC = "codex.report"
MAX_BODY = 128 * 1024 - 1


class CloudOutbox:
    def __init__(self, data_dir):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(data_dir / "cloud-outbox.sqlite")
        self.db.executescript("""
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS outbox (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                body BLOB NOT NULL,
                rejected INTEGER
            );
        """)

    def stage(self, event_id, facts, topic=TOPIC):
        body = json.dumps(
            {"event_id": event_id, "topic": topic, "payload": facts},
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        rejected = 413 if len(body) > MAX_BODY else None
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO outbox(event_id, body, rejected) VALUES (?, ?, ?)",
                (event_id, body, rejected),
            )
        return rejected is None

    def counts(self):
        queued, rejected = self.db.execute("""
            SELECT count(*) FILTER (WHERE rejected IS NULL),
                   count(*) FILTER (WHERE rejected IS NOT NULL) FROM outbox
        """).fetchone()
        return {"queued": queued, "rejected": rejected}


class CloudSender:
    def __init__(self, data_dir, url, key, logger):
        url = url.strip().rstrip("/")
        key = key.strip()
        parts = urlsplit(url)
        if (
            not parts.hostname
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
            or (
                parts.scheme != "https"
                and not (
                    parts.scheme == "http"
                    and parts.hostname in {"127.0.0.1", "::1", "localhost"}
                )
            )
            or not key
        ):
            raise ValueError(
                "云中继需要 HTTPS 地址和发布凭据，本机测试可使用环回 HTTP。"
            )
        self.url, self.key, self.logger = url, key, logger
        self.outbox = CloudOutbox(data_dir)
        self.last_error = None

    def stage(self, event_id, facts, topic=TOPIC):
        if not self.outbox.stage(event_id, facts, topic):
            self.logger.warning("Codex 云中继消息 %s 超过 128 KiB。", event_id)
            return False
        return True

    async def run(self):
        headers = {
            "Authorization": "Bearer " + self.key,
            "Content-Type": "application/json",
        }
        async with ClientSession(
            timeout=ClientTimeout(total=15), headers=headers
        ) as http:
            delay = 1
            while True:
                try:
                    await self.flush(http)
                    self.last_error = None
                    delay = 1
                except (ClientError, TimeoutError, OSError, sqlite3.Error) as exc:
                    error = str(exc) if type(exc) is ClientError else type(exc).__name__
                    if self.last_error != error:
                        self.logger.warning("Codex 云中继暂未上传（%s）。", error)
                    self.last_error = error
                    delay = min(delay * 2, 60)
                await asyncio.sleep(delay)

    async def flush(self, http):
        rows = self.outbox.db.execute(
            "SELECT seq, body FROM outbox WHERE rejected IS NULL ORDER BY seq LIMIT 16"
        ).fetchall()
        for seq, body in rows:
            async with http.post(
                self.url + "/v1/events", data=body, allow_redirects=False
            ) as response:
                status = response.status
            with self.outbox.db:
                if status in (200, 202):
                    self.outbox.db.execute("DELETE FROM outbox WHERE seq=?", (seq,))
                elif status in (400, 409, 413):
                    self.outbox.db.execute(
                        "UPDATE outbox SET rejected=? WHERE seq=?", (status, seq)
                    )
                    self.logger.warning(
                        "Codex 云中继拒收消息 %s（HTTP %s）。", seq, status
                    )
                else:
                    raise ClientError(f"HTTP {status}")
