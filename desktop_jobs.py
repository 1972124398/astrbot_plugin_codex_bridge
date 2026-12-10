"""Dispatch and recover jobs using the Codex desktop chat contract."""

from datetime import datetime
import json
from pathlib import Path
import time

try:
    from .desktop import DesktopError
    from .protocol import forward_prompt, original_prompt
except ImportError:
    from desktop import DesktopError
    from protocol import forward_prompt, original_prompt


TERMINAL = {"completed", "failed", "interrupted"}


async def dispatch_desktop(desktop, chats, store, job):
    if job["thread_id"]:
        host = job.get("host_id") or "local"
        await desktop.call(
            "send_message_to_thread",
            {
                "threadId": job["thread_id"],
                "hostId": host,
                "prompt": forward_prompt(job["prompt"]),
            },
        )
        store.dispatch(job["id"], job["thread_id"], host)
        return
    target = (
        json.loads(job["target_json"])
        if job.get("target_json") and job["source"] != "cloud"
        else await chats.project_target(job["cwd"])
    )
    receipt = await desktop.call(
        "create_thread", {"prompt": forward_prompt(job["prompt"]), "target": target}
    )
    if not receipt.get("threadId"):
        raise DesktopError("桌面未返回聊天 ID。执行尚未确认，未自动重发。")
    store.dispatch(job["id"], receipt["threadId"], receipt.get("hostId") or "local")


def turn_time(turn):
    started = turn.get("startedAt")
    if isinstance(started, str):
        try:
            return datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    if isinstance(started, (int, float)):
        return started / 1000 if started >= 10**12 else started
    return None


def match_turn(job, detail):
    dispatched = job.get("dispatched_at") or job["created"]
    earliest = dispatched - 60
    turns = detail.get("turns", [])
    prompt = job["prompt"]
    for turn in turns:
        if job.get("turn_id") and turn.get("id") == job["turn_id"]:
            return turn
        observed = turn_time(turn)
        if observed is not None and observed < earliest:
            continue
        for item in turn.get("items", []):
            if item.get("type") != "userMessage":
                continue
            user_text = "".join(
                part.get("text", "")
                for part in item.get("content", [])
                if part.get("type") == "text"
            ).strip()
            if original_prompt(user_text) == prompt or (
                len(user_text) >= 1500
                and user_text[:1500] == forward_prompt(prompt)[:1500]
            ):
                return turn
    # Codex App records the initial turn of an App Tools-created chat as a
    # delegation without a userMessage item. Use the creation window only for
    # jobs whose dispatch actually created this chat.
    thread = detail.get("thread") or {}
    if (
        not job.get("owned")
        or job.get("turn_id")
        or thread.get("id") != job["thread_id"]
    ):
        return None
    created = turn_time({"startedAt": thread.get("createdAt")})
    if created is None or not earliest <= created <= dispatched + 60:
        return None
    first_turns = [
        turn
        for turn in turns
        if (started := turn_time(turn)) is not None
        and created - 5 <= started <= created + 15
    ]
    return min(first_turns, key=turn_time) if first_turns else None


async def read_desktop_job(desktop, store, job, *, timeout):
    detail = await desktop.call(
        "read_thread",
        {
            "threadId": job["thread_id"],
            "hostId": job.get("host_id") or "local",
            "turnLimit": 10 if job.get("owned") and not job.get("turn_id") else 3,
            "includeOutputs": False,
            "maxOutputCharsPerItem": 20000,
        },
    )
    turn = match_turn(job, detail)
    if turn is None:
        if (
            job["state"] == "dispatched"
            and time.time() - (job.get("dispatched_at") or job["created"]) > timeout
        ):
            store.finish(
                job["id"],
                "unconfirmed",
                "未匹配到 Codex 执行轮次。可在桌面核对，任务未自动重发。",
            )
        return None
    if turn.get("id") and turn["id"] != job.get("turn_id"):
        store.record_turn(job["id"], job["thread_id"], turn["id"])
    return detail.get("thread") or {}, turn


def turn_result(turn):
    final = [
        item["text"]
        for item in turn.get("items", [])
        if item.get("type") == "agentMessage"
        and item.get("phase") != "commentary"
        and isinstance(item.get("text"), str)
        and item["text"].strip()
    ]
    error = turn.get("error")
    if isinstance(error, dict):
        error = error.get("message") or ""
    return ("\n\n".join(final[-2:]) or str(error or ""))[:80000]


def output_files(workspace, turn):
    """Consider only regular files produced by the matched turn in outputs/."""
    if not workspace or not Path(workspace).is_absolute():
        return []
    root = Path(workspace) / "outputs"
    try:
        if (
            root.resolve(strict=True)
            != Path(workspace).resolve(strict=True) / "outputs"
        ):
            return []
    except OSError:
        return []
    files = {}
    for item in turn.get("items", []):
        if item.get("type") != "fileChange" or item.get("status") != "completed":
            continue
        for change in item.get("changes", []):
            raw = change.get("path")
            if not isinstance(raw, str):
                continue
            path = Path(raw)
            if not path.is_absolute():
                path = Path(workspace) / path
            try:
                resolved = path.resolve(strict=True)
                if (
                    path.is_symlink()
                    or not resolved.is_relative_to(root.resolve())
                    or not resolved.is_file()
                ):
                    continue
                files[resolved] = None
            except (OSError, ValueError):
                continue
    return list(files)[:8]
