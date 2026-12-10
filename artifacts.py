"""Keep an immutable, per-job copy of small deliverable files."""

import base64
import binascii
import hashlib
from pathlib import Path
import re


REMOTE_BYTES = 48 * 1024
LOCAL_BYTES = 8 * 1024 * 1024
NAME = re.compile(r"[\w][\w. -]{0,119}")
JOB = re.compile(r"[0-9a-f]{12}")


def encode_files(paths):
    files = []
    remaining = REMOTE_BYTES
    for path in paths:
        if not NAME.fullmatch(path.name):
            continue
        try:
            with path.open("rb") as stream:
                data = stream.read(remaining + 1)
        except OSError:
            continue
        if 0 < len(data) <= remaining:
            files.append(
                {"name": path.name, "data": base64.b64encode(data).decode("ascii")}
            )
            remaining -= len(data)
    return files


def save_files(data_dir, job_id, *, paths=(), encoded=()):
    if not JOB.fullmatch(job_id):
        return []
    root = data_dir / "artifacts" / job_id
    files = []
    remaining = REMOTE_BYTES if encoded else LOCAL_BYTES
    for source in list(paths or encoded)[:8]:
        if isinstance(source, Path):
            name = source.name
        elif isinstance(source, dict):
            name = source.get("name")
        else:
            continue
        if (
            not isinstance(name, str)
            or not NAME.fullmatch(name)
            or name.endswith((".", " "))
        ):
            continue
        try:
            if isinstance(source, Path):
                with source.open("rb") as stream:
                    data = stream.read(remaining + 1)
            else:
                value = source.get("data")
                if not isinstance(value, str) or len(value) > 4 * (
                    (remaining + 2) // 3
                ):
                    continue
                data = base64.b64decode(value, validate=True)
        except (OSError, ValueError, binascii.Error):
            continue
        if not 0 < len(data) <= remaining:
            continue
        digest = hashlib.sha256(data).hexdigest()
        target = root / f"{len(files) + 1}-{digest[:16]}.bin"
        root.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        files.append({"name": name, "size": len(data), "sha256": digest})
        remaining -= len(data)
    return files


def attachment(data_dir, job_id, files, number):
    if not JOB.fullmatch(job_id) or not 1 <= number <= len(files):
        return None
    item = files[number - 1]
    digest = item["sha256"]
    path = data_dir / "artifacts" / job_id / f"{number}-{digest[:16]}.bin"
    try:
        if path.is_symlink() or path.stat().st_size != item["size"]:
            return None
        if hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            return item["name"], path
    except OSError:
        pass
    return None
