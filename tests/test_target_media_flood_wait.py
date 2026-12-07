import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock


class FloodWaitError(Exception):
    def __init__(self, seconds):
        self.seconds = seconds


class TargetMediaFloodWaitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / "utils.py"
        tree = ast.parse(source.read_text())
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)
                    and n.name == "_send_target_media")
        self.sleep = AsyncMock()
        ns = {"asyncio": SimpleNamespace(sleep=self.sleep), "FloodWaitError": FloodWaitError}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), ns)
        self.send = ns["_send_target_media"]
        self.instance = SimpleNamespace(
            _target_media_send_lock=asyncio.Lock(), target_group_id=7514761121,
            user_client=SimpleNamespace(send_file=AsyncMock()),
        )

    async def test_flood_wait_retries_same_media_after_requested_delay(self):
        self.instance.user_client.send_file.side_effect = [FloodWaitError(98), "sent"]
        result = await self.send(self.instance, "media", caption="123")
        self.assertEqual(result, "sent")
        self.sleep.assert_awaited_once_with(99)
        self.assertEqual(self.instance.user_client.send_file.await_count, 2)
        for call in self.instance.user_client.send_file.await_args_list:
            self.assertEqual(call.args, (7514761121, "media"))
            self.assertEqual(call.kwargs, {"caption": "123"})

    async def test_other_errors_are_not_retried(self):
        self.instance.user_client.send_file.side_effect = ValueError("protected media")
        with self.assertRaisesRegex(ValueError, "protected media"):
            await self.send(self.instance, "media", caption="123")
        self.sleep.assert_not_awaited()
        self.instance.user_client.send_file.assert_awaited_once()

    async def test_cancellation_during_wait_releases_lock(self):
        self.instance.user_client.send_file.side_effect = FloodWaitError(98)
        self.sleep.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.send(self.instance, "media", caption="123")
        self.assertFalse(self.instance._target_media_send_lock.locked())

    async def test_other_sends_wait_until_flood_retry_finishes(self):
        entered_wait = asyncio.Event()
        resume = asyncio.Event()
        async def sleep(seconds):
            entered_wait.set()
            await resume.wait()
        self.sleep.side_effect = sleep
        self.instance.user_client.send_file.side_effect = [FloodWaitError(98), "first", "second"]
        first = asyncio.create_task(self.send(self.instance, "one", caption="1"))
        second = None
        try:
            await asyncio.wait_for(entered_wait.wait(), timeout=1)
            second = asyncio.create_task(self.send(self.instance, "two", caption="2"))
            await asyncio.sleep(0)
            self.assertEqual(self.instance.user_client.send_file.await_count, 1)
            resume.set()
            self.assertEqual(await asyncio.wait_for(first, timeout=1), "first")
            self.assertEqual(await asyncio.wait_for(second, timeout=1), "second")
        finally:
            for task in (first, second):
                if task is not None:
                    task.cancel()
            await asyncio.gather(*(task for task in (first, second) if task is not None), return_exceptions=True)
