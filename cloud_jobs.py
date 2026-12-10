"""Wire contract and durable state for device-targeted Codex work."""

import re
import time

TASK_TOPIC = "codex.task"
UPDATE_TOPIC = "codex.task.update"
JOB_ID = re.compile(r"[0-9a-f]{12}")
REMOTE_MAX_AGE = 24 * 3600


def remote_request(job):
    return {
        "job_id": job["id"],
        "prompt": job["prompt"],
        "project": job["cwd"],
        "thread_id": job["thread_id"] or "",
        "expires_at": int(job["created"]) + REMOTE_MAX_AGE,
    }


def receive_command(store, event, controller):
    if event.get("topic") != TASK_TOPIC or event.get("source") != controller:
        return
    packet = event.get("payload")
    if not isinstance(packet, dict):
        return
    job_id, prompt, project, thread_id, expires = (
        packet.get(key)
        for key in ("job_id", "prompt", "project", "thread_id", "expires_at")
    )
    if (
        not isinstance(job_id, str)
        or not JOB_ID.fullmatch(job_id)
        or event.get("event_id") != "codex-task:" + job_id
        or not isinstance(prompt, str)
        or not prompt.strip()
        or len(prompt) > 24000
        or not isinstance(project, str)
        or len(project) > 500
        or not isinstance(thread_id, str)
        or len(thread_id) > 128
        or type(expires) is not int
        or expires > time.time() + REMOTE_MAX_AGE + 60
        or (project and thread_id)
    ):
        return
    if not store.get(job_id):
        expired = expires <= time.time()
        store.add(
            prompt,
            project,
            thread_id or None,
            time.time(),
            job_id=job_id,
            source="cloud",
            target={"expires_at": expires},
            state="failed" if expired else "queued",
        )
