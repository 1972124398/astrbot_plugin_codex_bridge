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

from aiohttp import ClientSession, ClientTimeout
from artifacts import encode_files
from bridge import JobStore
from cloud_jobs import receive_command, TASK_TOPIC, UPDATE_TOPIC
from cloud_outbox import CloudOutbox, CloudSender
from control import ChatControl
from desktop import DesktopClient
from desktop_jobs import dispatch_desktop, read_desktop_job, turn_result, output_files
from reports import GlobalMonitor, ReportStore
from settings import DEFAULTS


LOG = logging.getLogger("codex-cloud-reporter")
CLOUD_SESSION = "cloud"


async def receive_tasks(http, args, token, store):
    after = 0
    while True:
        async with http.get(
            args.url.rstrip("/") + "/v1/inbox",
            headers={"Authorization": "Bearer " + token},
            params={"after": after},
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise RuntimeError(f"收件 HTTP {response.status}")
            events = (await response.json())["events"]
        if not events:
            return
        ack = []
        for event in events:
            if event.get("topic") == TASK_TOPIC:
                # receive_command commits before acknowledging the cloud event.
                receive_command(store, event, args.task_source)
                ack.append(event["seq"])
        if ack:
            async with http.post(
                args.url.rstrip("/") + "/v1/ack",
                headers={"Authorization": "Bearer " + token},
                json={"sequences": ack},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"确认 HTTP {response.status}")
        after = events[-1]["seq"]


async def run_device_jobs(desktop, chats, store, sender, timeout):
    while True:
        job = store.next()
        if job:
            try:
                if json.loads(job["target_json"])["expires_at"] <= time.time():
                    store.finish(job["id"], "failed", "设备领取任务时已过期。")
                else:
                    await dispatch_desktop(desktop, chats, store, job)
                    current = store.get(job["id"])
                    sender.stage(
                        "codex-update:" + job["id"] + ":running",
                        {
                            "job_id": job["id"],
                            "state": "running",
                            "thread_id": current["thread_id"],
                        },
                        UPDATE_TOPIC,
                    )
            except Exception as exc:
                LOG.warning("设备任务派发待核对（%s）。", type(exc).__name__)
                store.finish(
                    job["id"],
                    "unconfirmed",
                    "设备派发请求的结果尚未确认，请检查本机聊天。",
                )
        for job in store.dispatched():
            try:
                matched = await read_desktop_job(desktop, store, job, timeout=timeout)
                if matched and matched[1].get("status") in {
                    "completed",
                    "failed",
                    "interrupted",
                }:
                    thread, turn = matched
                    paths = output_files(thread.get("cwd"), turn)
                    files = encode_files(paths)
                    result = turn_result(turn)[:8000]
                    if len(files) < len(paths):
                        result += "\n部分成果保存在该设备的聊天工作目录中。"
                    store.complete_desktop(job, turn["status"], result, files)
            except Exception as exc:
                LOG.debug("设备结果暂不可读（%s）。", type(exc).__name__)
        while result := store.next_reply():
            state = (
                "unconfirmed"
                if result["state"] == "interrupted" and not result.get("turn_id")
                else result["state"]
            )
            facts = {
                "job_id": result["id"],
                "state": state,
                "result": result.get("result")
                or (
                    "设备领取任务时已过期。"
                    if result["state"] == "failed" and not result.get("dispatched_at")
                    else ""
                ),
                "thread_id": result.get("thread_id"),
                "artifacts": json.loads(result.get("artifacts") or "[]"),
            }
            if sender.stage("codex-update:" + result["id"], facts, UPDATE_TOPIC):
                store.record_delivery(result["id"], "handed_off")
            else:
                store.record_delivery(result["id"], "unconfirmed")
        await asyncio.sleep(2)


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
    jobs = None
    device_worker = None
    receiver = None
    worker = asyncio.create_task(sender.run())
    try:
        reports = ReportStore(args.data_dir)
        jobs = JobStore(args.data_dir)
        settings = {
            **DEFAULTS,
            "desktop_pipe": args.pipe,
            "codex_home": args.codex_home,
            "controller_thread_id": args.controller_thread_id,
            "desktop_local_only": True,
            "notification_session": CLOUD_SESSION,
        }
        monitor = GlobalMonitor(DesktopClient(settings), reports, jobs, settings, LOG)
        chats = ChatControl(monitor.desktop, settings, lambda: None)
        if args.consumer_key_file:
            consumer_key = args.consumer_key_file.read_text(encoding="ascii").strip()
            receiver = ClientSession(timeout=ClientTimeout(total=20))
            device_worker = asyncio.create_task(
                run_device_jobs(monitor.desktop, chats, jobs, sender, args.task_timeout)
            )
        while True:
            if worker.done():
                await worker
                raise RuntimeError("Codex 云中继发件任务已停止。")
            if device_worker and device_worker.done():
                await device_worker
                raise RuntimeError("设备任务工作进程已停止。")
            try:
                if receiver:
                    await receive_tasks(receiver, args, consumer_key, jobs)
                await monitor.scan()
                if monitor.last_error:
                    LOG.warning("部分 Codex 聊天暂时无法读取。")
            except Exception as exc:
                LOG.warning("Codex 扫描暂不可用（%s）。", type(exc).__name__)
            try:
                while delivery := reports.pending():
                    report_id = delivery["report_id"]
                    accepted = sender.stage(
                        f"codex-report:{report_id}", json.loads(delivery["payload"])
                    )
                    reports.delivered(report_id, delivery["session"], accepted)
            except (OSError, sqlite3.Error) as exc:
                LOG.warning("暂时无法写入发件箱（%s）。", type(exc).__name__)
            await asyncio.sleep(args.interval)
    finally:
        if device_worker:
            device_worker.cancel()
            await asyncio.gather(device_worker, return_exceptions=True)
        if receiver:
            await receiver.close()
        if jobs:
            jobs.db.close()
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
    run.add_argument("--consumer-key-file", type=Path)
    run.add_argument("--task-source", default="")
    run.add_argument("--task-timeout", type=int, default=1800)
    run.add_argument(
        "--interval", type=int, default=15, choices=range(1, 301), metavar="1-300"
    )
    notify = commands.add_parser("notify")
    notify.add_argument("message")
    args = parser.parse_args()
    if args.command == "run" and args.consumer_key_file and not args.task_source:
        parser.error("--consumer-key-file requires --task-source")
    if args.command == "run" and args.task_timeout <= 0:
        parser.error("--task-timeout must be positive")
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
