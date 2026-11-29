import ast
import asyncio
from html import escape
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock


ROOT = Path(__file__).resolve().parents[1]


def load_function(path, name, namespace):
    tree = ast.parse(path.read_text())
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<isolated function>", "exec"), namespace)
    return namespace[name]


class MirrorControlAlertTests(unittest.IsolatedAsyncioTestCase):
    async def test_control_helper_connects_and_sends_to_topic(self):
        client = SimpleNamespace(send_message=AsyncMock(return_value="sent"))
        connect = AsyncMock()
        send = load_function(ROOT / "main.py", "send_control_message", {
            "user_client": client, "ensure_client_connected": connect,
            "CONTROL_CHAT_ID": -1001, "CONTROL_TOPIC_ID": 42,
        })
        self.assertEqual(await send("hello"), "sent")
        connect.assert_awaited_once_with(client)
        client.send_message.assert_awaited_once_with(-1001, "hello", reply_to=42, parse_mode="html")

    async def test_exhausted_retries_alert_once_and_continue_even_if_alert_fails(self):
        for alert_fails in (False, True):
            with self.subTest(alert_fails=alert_fails):
                queue = asyncio.Queue()
                for caption in ("123", "456"):
                    await queue.put(dict(media="media", caption=caption, source_chat_id=10, source_message_id=20))
                notifier = AsyncMock(side_effect=RuntimeError("cannot notify") if alert_fails else None)
                client = SimpleNamespace(
                    get_input_entity=AsyncMock(return_value="target"),
                    send_file=AsyncMock(side_effect=[RuntimeError("<denied>")] * 3 + [SimpleNamespace(id=77)]),
                )
                instance = SimpleNamespace(config={"mirror_forward_interval": 0},
                    media_forward_queue=queue, mirror_bot="@mirror_bot", user_client=client,
                    control_notifier=notifier)
                worker = load_function(ROOT / "utils.py", "media_forward_worker", {
                    "asyncio": SimpleNamespace(sleep=AsyncMock(), CancelledError=asyncio.CancelledError),
                    "escape": escape,
                    "FloodWaitError": type("FloodWaitError", (Exception,), {}),
                    "ChatForwardsRestrictedError": type("ChatForwardsRestrictedError", (Exception,), {}),
                })
                task = asyncio.create_task(worker(instance))
                try:
                    await asyncio.wait_for(queue.join(), timeout=2)
                    self.assertEqual(client.send_file.await_count, 4)
                    notifier.assert_awaited_once()
                    alert = notifier.await_args.args[0]
                    self.assertIn("转发失败，已放弃", alert)
                    self.assertIn("doc_id：123", alert)
                    self.assertIn("&lt;denied&gt;", alert)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
