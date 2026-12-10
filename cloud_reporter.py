"""Report an additional device's Codex App activity without running AstrBot."""

import argparse
import asyncio
import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path

from cloud_outbox import CloudOutbox, CloudSender
from desktop import DesktopClient
from reports import GlobalMonitor, ReportStore
from settings import DEFAULTS


LOG = logging.getLogger("codex-cloud-reporter")
CLOUD_SESSION = "cloud"


class UnownedThreads:
    """On a reporting-only device there are no jobs submitted by AstrBot."""

    def owned_threads(self):
        return set()


def stage_notice(data_dir, content):
    content = content.strip()
    if not content:
        raise ValueError("请填写汇报正文。")
    outbox = CloudOutbox(data_dir)
    event_id = "codex-notice:" + uuid.uuid4().hex
    try:
        if not outbox.stage(
            event_id,
            {"kind": "codex_notice", "content": content, "observed_at": time.time()},
        ):
            raise ValueError("云中继消息超过 128 KiB。")
        return {"event_id": event_id, "delivery": "queued", "recipient": "AstrBot"}
    finally:
        outbox.db.close()


async def run_reporter(args):
    token = args.token_file.read_text(encoding="ascii").strip()
    sender = CloudSender(args.data_dir, args.url, token, LOG)
    reports = None
    worker = asyncio.create_task(sender.run())
    try:
        reports = ReportStore(args.data_dir)
        settings = {
            **DEFAULTS,
            "desktop_pipe": args.pipe,
            "codex_home": args.codex_home,
            "controller_thread_id": args.controller_thread_id,
            "desktop_local_only": True,
            "notification_session": CLOUD_SESSION,
        }
        monitor = GlobalMonitor(
            DesktopClient(settings), reports, UnownedThreads(), settings, LOG
        )
        while True:
            if worker.done():
                await worker
                raise RuntimeError("Codex 云中继发件任务已停止。")
            try:
                await monitor.scan()
                if monitor.last_error:
                    LOG.warning("部分 Codex 聊天暂时无法读取。")
            except Exception as exc:
                LOG.warning("Codex 扫描暂不可用（%s）。", type(exc).__name__)
            try:
                while delivery := reports.pending():
                    report_id = delivery["report_id"]
                    sender.stage(
                        f"codex-report:{report_id}", json.loads(delivery["payload"])
                    )
                    reports.delivered(report_id, delivery["session"], True)
            except (OSError, sqlite3.Error) as exc:
                LOG.warning("暂时无法写入发件箱（%s）。", type(exc).__name__)
            await asyncio.sleep(args.interval)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        if reports:
            reports.db.close()
        sender.outbox.db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(
            os.environ.get("ASTRBOT_CODEX_CLOUD_REPORT_DIR", "data/cloud-reporter")
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--url", required=True)
    run.add_argument("--token-file", type=Path, required=True)
    run.add_argument("--pipe", default="")
    run.add_argument("--codex-home", default="")
    run.add_argument("--controller-thread-id", default="")
    run.add_argument(
        "--interval", type=int, default=15, choices=range(1, 301), metavar="1-300"
    )
    notify = commands.add_parser("notify")
    notify.add_argument("message")
    args = parser.parse_args()
    if args.command == "notify":
        print(json.dumps(stage_notice(args.data_dir, args.message), ensure_ascii=False))
    else:
        logging.basicConfig(level=logging.INFO)
        try:
            asyncio.run(run_reporter(args))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
