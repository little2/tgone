import asyncio
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from telethon.errors import FloodWaitError
from telethon.sessions import MemorySession
from telethon.tl.functions.messages import GetHistoryRequest
from telethon.tl.functions.updates import GetStateRequest
from telethon.tl.types import InputPeerUser
from telethon.tl.types.messages import Messages

from account_request_gate import AccountRequestGate, AccountTelegramClient, _gates
from media_request_queue import MediaJobStore, RateLimitedClient


class AccountGateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clients = []

    async def asyncTearDown(self):
        for gate in _gates.pop(asyncio.get_running_loop(), {}).values():
            gate.store.db.close()
        self.tmp.cleanup()

    def client(self, account_id=123):
        client = AccountTelegramClient(MemorySession(), 1, 'test', account_gate_config={
            'account_gate_dir': self.tmp.name, 'media_request_interval': 0.1,
        })
        client._mb_entity_cache.set_self_user(account_id, False, 1)
        self.clients.append(client)
        return client

    async def test_raw_high_level_and_iterator_requests_share_account_gate(self):
        clock = [1000.0]
        client, other = self.client(), self.client()
        dispatches = []
        async def send(request, ordered=False):
            dispatches.append((type(request).__name__, clock[0]))
            if isinstance(request, GetHistoryRequest):
                return Messages(messages=[], topics=[], chats=[], users=[])
            return True
        sender = SimpleNamespace(send=send)
        client._sender = other._sender = sender
        async def sleep(delay):
            clock[0] += delay
        with patch('media_request_queue.time.time', side_effect=lambda: clock[0]), \
             patch('media_request_queue.asyncio.sleep', side_effect=sleep):
            await client(GetStateRequest())
            await other.get_messages(InputPeerUser(7, 1), limit=1)
            async for _ in client.iter_messages(InputPeerUser(7, 1), limit=1):
                pass
        self.assertEqual([name for name, _ in dispatches],
                         ['GetStateRequest', 'GetHistoryRequest', 'GetHistoryRequest'])
        self.assertEqual([round(t, 1) for _, t in dispatches], [1000, 1000.1, 1000.2])
        self.assertIs(client._account_gate(), other._account_gate())
        self.assertIsNot(client._account_gate(), self.client(456)._account_gate())

    async def test_batch_flood_retries_only_failed_member_and_persists_cooldown(self):
        clock = [1000.0]
        client = self.client()
        one, two = GetStateRequest(), GetStateRequest()
        sends = []
        async def send(request, ordered=False):
            sends.append((request, clock[0]))
            if request is two and sum(r is two for r, _ in sends) == 1:
                raise FloodWaitError(request=request, capture=76)
            return True
        async def sleep(delay):
            clock[0] += delay
        with patch('media_request_queue.time.time', side_effect=lambda: clock[0]), \
             patch('media_request_queue.asyncio.sleep', side_effect=sleep):
            result = await client._call(SimpleNamespace(send=send), [one, two], ordered=True)
        self.assertEqual(result, [True, True])
        self.assertEqual([r for r, _ in sends], [one, two, two])
        self.assertAlmostEqual(sends[2][1] - sends[1][1], 78)
        gate = client._account_gate()
        self.assertEqual(gate.store.get_setting('cooldown_until'), sends[1][1] + 78)

    async def test_resolution_rpc_does_not_deadlock_and_proxy_does_not_double_gate(self):
        client = self.client()
        sender = SimpleNamespace(send=AsyncMock(return_value=True))
        class ResolvingRequest(GetStateRequest):
            resolved = False
            async def resolve(self, raw_client, utils):
                if not self.resolved:
                    await raw_client._call(sender, GetStateRequest())
                    self.resolved = True
        await asyncio.wait_for(client._call(sender, ResolvingRequest()), 2)
        self.assertEqual(sender.send.await_count, 2)
        client.send_message = AsyncMock(return_value='sent')
        unused_gate = SimpleNamespace(call=AsyncMock(), store=SimpleNamespace(pending_count=lambda: 0))
        self.assertEqual(await RateLimitedClient(client, unused_gate).send_message(
            7, 'missing', _media_purpose='file_missing'), 'sent')
        client.send_message.assert_awaited_once_with(7, 'missing')
        unused_gate.call.assert_not_awaited()

    async def test_other_process_lock_blocks_rpc_and_cancellation_releases_local_lock(self):
        gate = self.client()._account_gate()
        script = '''import fcntl, sys
with open(sys.argv[1], 'a') as handle:
    fcntl.flock(handle, fcntl.LOCK_EX)
    print('locked', flush=True)
    sys.stdin.read()
'''
        process = await asyncio.create_subprocess_exec(
            sys.executable, '-c', script, str(gate.path.with_suffix('.lock')),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        task = None
        try:
            self.assertEqual(await asyncio.wait_for(process.stdout.readline(), 2), b'locked\n')
            rpc = AsyncMock(return_value=True)
            task = asyncio.create_task(gate.call(rpc))
            await asyncio.sleep(0.05)
            rpc.assert_not_awaited()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertFalse(gate.process_lock.locked())
        finally:
            process.stdin.close()
            await asyncio.wait_for(process.wait(), 2)
        self.assertTrue(await asyncio.wait_for(gate.call(rpc), 2))

    async def test_independent_gate_reads_persisted_cooldown_and_rate_slot(self):
        path = Path(self.tmp.name) / 'shared.sqlite3'
        first = AccountRequestGate(path, interval=0.1)
        second = AccountRequestGate(path, interval=0.1)
        clock = [1000.0]
        async def sleep(delay):
            clock[0] += delay
        try:
            first.store.set_setting('cooldown_until', 1100)
            rpc = AsyncMock(side_effect=lambda: clock[0])
            with patch('media_request_queue.time.time', side_effect=lambda: clock[0]), \
                 patch('media_request_queue.asyncio.sleep', side_effect=sleep):
                self.assertEqual(await first.call(rpc), 1100)
                self.assertAlmostEqual(await second.call(rpc), 1100.1)
            self.assertEqual(second.cooldown_until, 1100)
        finally:
            first.store.db.close()
            second.store.db.close()

    async def test_cancelled_batch_cannot_send_remaining_requests(self):
        client = self.client()
        entered = asyncio.Event()
        async def send(request, ordered=False):
            entered.set()
            await asyncio.Event().wait()
        sender = SimpleNamespace(send=AsyncMock(side_effect=send))
        task = asyncio.create_task(client._call(sender, [GetStateRequest(), GetStateRequest()]))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(sender.send.await_count, 1)
        self.assertFalse(client._account_gate().process_lock.locked())

    async def test_upgrade_preserves_old_media_cooldown_for_raw_client_reference(self):
        from utils import MediaUtils
        path = Path(self.tmp.name) / 'legacy.sqlite3'
        store = MediaJobStore(path)
        store.set_setting('cooldown_until', 1100)
        store.db.close()
        client = self.client()
        MediaUtils(object(), client, 0, {'media_queue_path': str(path)},
                   target_group_id=456, target_group_id_from_bot=123)
        clock = [1000.0]
        sender = SimpleNamespace(send=AsyncMock(return_value=True))
        async def sleep(delay):
            sender.send.assert_not_awaited()
            clock[0] += delay
        with patch('media_request_queue.time.time', side_effect=lambda: clock[0]), \
             patch('media_request_queue.asyncio.sleep', side_effect=sleep):
            await client._call(sender, GetStateRequest())
        self.assertEqual(clock[0], 1100)
        self.assertEqual(client._account_gate().store.get_setting('cooldown_until'), 1100)

    async def test_media_purpose_and_pending_count_survive_rpc_gate(self):
        client = self.client()
        notify = client.account_gate_notifier = AsyncMock()
        clock = [1000.0]
        sender = SimpleNamespace(send=AsyncMock(side_effect=[
            FloodWaitError(request=GetStateRequest(), capture=76), True]))
        async def send_message(*args, **kwargs):
            return await client._call(sender, GetStateRequest())
        client.send_message = send_message
        proxy = RateLimitedClient(client, SimpleNamespace(
            store=SimpleNamespace(pending_count=lambda: 3)))
        async def sleep(delay):
            clock[0] += delay
        with patch('media_request_queue.time.time', side_effect=lambda: clock[0]), \
             patch('media_request_queue.asyncio.sleep', side_effect=sleep):
            await proxy.send_message(7, 'missing', _media_purpose='file_missing')
        self.assertIn('用途：file_missing', notify.await_args.args[0])
        self.assertIn('实际目标：7', notify.await_args.args[0])
        self.assertIn('待处理：3', notify.await_args.args[0])
