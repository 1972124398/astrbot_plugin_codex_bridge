from pathlib import Path
import tempfile
import time
import unittest

from desktop_jobs import match_turn, output_files, turn_result
from cloud_jobs import receive_command, remote_request
from bridge import JobStore


class DesktopRecoveryTests(unittest.TestCase):
    def test_created_desktop_chat_without_user_message_is_matched(self):
        job = {
            "id": "abc123abc123",
            "prompt": "【自娱自乐主动小作品】做一个小游戏",
            "thread_id": "thread",
            "created": 1796862008,
            "dispatched_at": 1796862008,
            "owned": 1,
        }
        detail = {
            "thread": {"id": "thread", "createdAt": 1796862008},
            "turns": [
                {
                    "id": "turn",
                    "startedAt": 1796862008,
                    "status": "completed",
                    "items": [
                        {
                            "type": "agentMessage",
                            "phase": "final_answer",
                            "text": "已完成，成果在 outputs/index.html",
                        }
                    ],
                }
            ],
        }
        turn = match_turn(job, detail)
        self.assertEqual(turn["id"], "turn")
        self.assertIn("outputs/index.html", turn_result(turn))

    def test_file_changes_are_limited_to_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "outputs"
            output.mkdir()
            good = output / "index.html"
            good.write_text("ok", encoding="utf-8")
            outside = root / "secret.txt"
            outside.write_text("no", encoding="utf-8")
            turn = {
                "items": [
                    {
                        "type": "fileChange",
                        "status": "completed",
                        "changes": [
                            {"path": str(good), "kind": {"type": "add"}},
                            {"path": str(outside), "kind": {"type": "add"}},
                        ],
                    }
                ]
            }
            self.assertEqual(output_files(str(root), turn), [good.resolve()])

    def test_remote_dispatch_is_destination_bound_and_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            store = JobStore(Path(temp))
            self.addCleanup(store.db.close)
            event = {
                "source": "astrbot-controller",
                "topic": "codex.task",
                "event_id": "codex-task:abc123abc123",
                "payload": {
                    "job_id": "abc123abc123",
                    "prompt": "做个网页",
                    "project": "",
                    "thread_id": "",
                    "expires_at": int(time.time()) + 60,
                },
            }
            receive_command(store, event, "other-controller")
            self.assertIsNone(store.get("abc123abc123"))
            receive_command(store, event, "astrbot-controller")
            receive_command(store, event, "astrbot-controller")
            job = store.get("abc123abc123")
            self.assertEqual(job["source"], "cloud")
            self.assertEqual(job["state"], "queued")
            self.assertEqual(remote_request(job)["job_id"], job["id"])
            store.db.close()

    def test_recovered_hobby_completion_reopens_result_delivery(self):
        with tempfile.TemporaryDirectory() as temp:
            store = JobStore(Path(temp))
            self.addCleanup(store.db.close)
            job_id = store.add(
                "idle work", "", None, time.time(), "admin", source="self_amusement"
            )
            store.dispatch(job_id, "thread", "local")
            store.finish(job_id, "unconfirmed", "old interrupted check")
            store.complete_desktop(store.get(job_id), "completed", "实际结果", [])
            self.assertEqual(store.get(job_id)["delivery"], "pending")
            self.assertEqual(store.get(job_id)["result"], "实际结果")
            store.db.close()
