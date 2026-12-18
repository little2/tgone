import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from telethon.errors import FloodWaitError
from telethon.tl.types import InputPeerUser

from media_request_queue import (
    DurableMediaQueue, MediaJobStore, RateLimitedClient, TelethonRequestGate,
)
from utils import MediaUtils


class MediaQueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'jobs.sqlite3'
        self.store = MediaJobStore(self.path)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    async def test_gate_persists_wait_retries_same_rpc_and_alerts(self):
        clock = [1000.0]
        sleep = AsyncMock(side_effect=lambda delay: clock.__setitem__(0, clock[0] + delay))
        notify = AsyncMock()
        method = AsyncMock(side_effect=[FloodWaitError(request=None, capture=6707), 'sent'])
        gate = TelethonRequestGate(self.store, notify)
        with patch('media_request_queue.time.time', side_effect=lambda: clock[0]), \
             patch('media_request_queue.asyncio.sleep', sleep):
            self.assertEqual(await gate.call(method, 'target', caption='file'), 'sent')
        sleep.assert_awaited_once_with(6709)
        self.assertEqual(method.await_count, 2)
        self.assertEqual(method.await_args_list[0], method.await_args_list[1])
        self.assertEqual(self.store.get_setting('cooldown_until'), 7709)
        notify.assert_awaited_once()
        self.assertIn('6707', notify.await_args.args[0])

    async def test_other_workers_cannot_send_during_cooldown_and_cancellation_releases_lock(self):
        entered, resume = asyncio.Event(), asyncio.Event()
        async def sleep(delay):
            entered.set()
            await resume.wait()
        gate = TelethonRequestGate(self.store)
        failing = AsyncMock(side_effect=FloodWaitError(request=None, capture=100))
        other = AsyncMock(return_value='other')
        with patch('media_request_queue.asyncio.sleep', side_effect=sleep):
            first = asyncio.create_task(gate.call(failing))
            await asyncio.wait_for(entered.wait(), 1)
            second = asyncio.create_task(gate.call(other))
            await asyncio.wait_for(asyncio.shield(entered.wait()), 1)
            other.assert_not_awaited()
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            second.cancel()
            await asyncio.gather(second, return_exceptions=True)
            self.assertFalse(gate.lock.locked())
        self.assertGreater(TelethonRequestGate(self.store).cooldown_until, 0)

    async def test_proxy_shares_gate_across_rpc_types(self):
        gate = SimpleNamespace(call=AsyncMock(return_value='ok'))
        raw = SimpleNamespace(send_file=AsyncMock(), get_input_entity=AsyncMock())
        client = RateLimitedClient(raw, gate)
        await client.send_file(7, 'media')
        await client.get_input_entity('bot')
        self.assertEqual(gate.call.await_args_list[0].args, (raw.send_file, 7, 'media'))
        self.assertEqual(gate.call.await_args_list[1].args, (raw.get_input_entity, 'bot'))

    async def test_text_flood_log_reports_resolved_recipient_and_purpose(self):
        clock = [1000.0]
        async def sleep(delay):
            clock[0] += delay
        raw = SimpleNamespace(
            get_input_entity=AsyncMock(return_value=InputPeerUser(12345, 999999)),
            send_message=AsyncMock(side_effect=[FloodWaitError(request=None, capture=219), 'sent']),
        )
        notify = AsyncMock()
        gate = TelethonRequestGate(self.store, notify)
        self.assertEqual(gate.interval, 5)
        client = RateLimitedClient(raw, gate)
        with patch('media_request_queue.time.time', side_effect=lambda: clock[0]), \
             patch('media_request_queue.asyncio.sleep', side_effect=sleep), \
             patch('builtins.print') as log:
            result = await client.send_message('source_bot', '/start', _media_purpose='bot_start')
        self.assertEqual(result, 'sent')
        output = log.call_args.args[0]
        self.assertIn('target=12345 purpose=bot_start', output)
        self.assertNotIn('999999', output)
        self.assertNotIn('/start', output)
        self.assertIn('实际目标：12345', notify.await_args.args[0])
        self.assertIn('用途：bot_start', notify.await_args.args[0])
        raw.send_message.assert_awaited_with(InputPeerUser(12345, 999999), '/start')
        raw.get_input_entity.assert_awaited_once_with('source_bot')

    async def test_resolution_failure_keeps_requested_target_and_message_purpose(self):
        gate = SimpleNamespace(call=AsyncMock(side_effect=RuntimeError('stop')))
        raw = SimpleNamespace(get_input_entity=AsyncMock(), send_message=AsyncMock())
        with self.assertRaises(RuntimeError):
            await RateLimitedClient(raw, gate).send_message('source_bot', '/start',
                                                           _media_purpose='bot_start')
        self.assertEqual(gate.call.call_args.kwargs,
                         {'_media_target': 'source_bot', '_media_purpose': 'resolve:bot_start'})
        raw.send_message.assert_not_awaited()

    async def test_concurrent_duplicate_requests_share_one_delivery(self):
        entered, resume = asyncio.Event(), asyncio.Event()
        async def handler(kind, payload):
            entered.set()
            await resume.wait()
            return 'sent'
        handle = AsyncMock(side_effect=handler)
        queue = DurableMediaQueue(self.store, handle)
        one = asyncio.create_task(queue.submit({'file': 'a', 'destination': 1}))
        await asyncio.wait_for(entered.wait(), 1)
        two = asyncio.create_task(queue.submit({'file': 'a', 'destination': 1}))
        # Let the second submit register without releasing the active delivery.
        await asyncio.sleep(0)
        self.assertEqual(self.store.pending_count(), 1)
        resume.set()
        try:
            self.assertEqual(await asyncio.wait_for(asyncio.gather(one, two), 1), ['sent', 'sent'])
            handle.assert_awaited_once()
        finally:
            await queue.close()

    async def test_pending_job_survives_cancellation_and_restart(self):
        entered = asyncio.Event()
        async def blocked(kind, payload):
            entered.set()
            await asyncio.Event().wait()
        queue = DurableMediaQueue(self.store, blocked)
        task = asyncio.create_task(queue.submit({'file': 'a'}))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.store.pending_count(), 1)
        await queue.close()
        self.store = MediaJobStore(self.path)
        done = asyncio.Event()
        async def restored(kind, payload):
            self.assertEqual(payload, {'file': 'a'})
            done.set()
        queue = DurableMediaQueue(self.store, restored)
        queue.start()
        try:
            await asyncio.wait_for(done.wait(), 1)
            self.assertEqual(self.store.pending_count(), 0)
        finally:
            await queue.close()

    async def test_backup_dedupe_survives_restart_and_failed_jobs_are_retained(self):
        key = 'backup:one'
        self.store.put(key, 'backup', {'target': 1}, 0)
        self.store.finish(key, retain=True)
        self.store.db.close()
        self.store = MediaJobStore(self.path)
        self.assertFalse(self.store.put(key, 'backup', {'target': 1}, 0))
        self.store.put('bad', 'request', {}, 0)
        self.store.fail('bad', 3, 'denied')
        self.assertIsNone(self.store.next_job('request'))
        self.assertEqual(self.store.db.execute("SELECT state,error FROM jobs WHERE job_key='bad'").fetchone(),
                         ('failed', 'denied'))
        # An explicit new request can retry an earlier failed job.
        self.assertTrue(self.store.put('bad', 'request', {}, 0))
        self.assertIsNotNone(self.store.next_job('request'))

    async def test_backups_use_separate_interval(self):
        queue = DurableMediaQueue(self.store, AsyncMock(), backup_interval=30)
        queue.enqueue('backup', {'target': 'a'})
        queue.enqueue('backup', {'target': 'b'})
        self.store.set_setting('next_backup', 0)
        queue.start()
        try:
            for _ in range(20):
                await asyncio.sleep(0)
                if queue.handler.await_count:
                    break
            queue.handler.assert_awaited_once()
            self.assertEqual(self.store.pending_count(), 1)
            self.assertGreater(self.store.get_setting('next_backup'), 0)
        finally:
            await queue.close()

    async def test_worker_failure_retains_job_and_notifies_after_retry_limit(self):
        notify = AsyncMock()
        queue = DurableMediaQueue(self.store, AsyncMock(side_effect=RuntimeError('denied')), notify)
        key = queue.enqueue('request', {'file': 'bad'})
        # Simulate the persisted third attempt after two earlier failures.
        self.store.db.execute("UPDATE jobs SET attempts=2 WHERE job_key=?", (key,))
        self.store.db.commit()
        queue.start()
        try:
            for _ in range(20):
                await asyncio.sleep(0)
                if notify.await_count:
                    break
            notify.assert_awaited_once()
            self.assertIsNone(self.store.next_job('request'))
            self.assertEqual(self.store.db.execute(
                "SELECT state,attempts FROM jobs WHERE job_key=?", (key,)
            ).fetchone(), ('failed', 3))
        finally:
            await queue.close()

    async def test_restored_cooldown_precedes_first_rpc(self):
        clock = [1000.0]
        self.store.set_setting('cooldown_until', 1100)
        gate = TelethonRequestGate(self.store)
        method = AsyncMock()
        async def sleep(delay):
            method.assert_not_awaited()
            clock[0] += delay
        with patch('media_request_queue.time.time', side_effect=lambda: clock[0]), \
             patch('media_request_queue.asyncio.sleep', side_effect=sleep) as wait:
            await gate.call(method)
        wait.assert_awaited_once_with(100)
        method.assert_awaited_once()


class BotWakeupTests(unittest.IsolatedAsyncioTestCase):
    def make_instance(self):
        instance = MediaUtils.__new__(MediaUtils)
        instance._kick_cooldown_until = {}
        instance.user_client = SimpleNamespace(send_message=AsyncMock(), delete_messages=AsyncMock())
        instance.bot_id = 123
        instance.update_bot_status = AsyncMock()
        return instance

    async def test_deleted_source_bot_stays_disabled_without_integer_conversion_or_own_bot_ban(self):
        instance = self.make_instance()
        instance.user_client.send_message.side_effect = RuntimeError('Nobody is using this username')
        self.assertFalse(await instance._kick_bot_with_cooldown('missingbot'))
        self.assertEqual(instance._kick_cooldown_until['missingbot'], float('inf'))
        self.assertFalse(await instance._kick_bot_with_cooldown('missingbot'))
        instance.user_client.send_message.assert_awaited_once()
        instance.update_bot_status.assert_not_awaited()

    async def test_private_command_for_disabled_bot_does_not_overflow(self):
        instance = self.make_instance()
        instance._kick_cooldown_until['missingbot'] = float('inf')
        msg = SimpleNamespace(is_private=True, media=None, text='|_kick_| missingbot',
                              from_id=7, chat_id=7, id=9)
        event = SimpleNamespace(message=msg, get_sender=AsyncMock(return_value=SimpleNamespace(id=7)))
        await instance.handle_user_private_text(event)
        instance.user_client.send_message.assert_not_awaited()
        instance.user_client.delete_messages.assert_awaited_once_with(7, 9)

    async def test_finite_cooldown_and_normal_wakeup_keep_existing_behavior(self):
        instance = self.make_instance()
        instance._kick_cooldown_until['sourcebot'] = 1100
        with patch('utils.time.time', return_value=1000):
            self.assertFalse(await instance._kick_bot_with_cooldown('sourcebot'))
        instance.user_client.send_message.assert_not_awaited()
        with patch('utils.time.time', return_value=1200):
            self.assertTrue(await instance._kick_bot_with_cooldown('sourcebot'))
        self.assertEqual(instance._kick_cooldown_until['sourcebot'], 1500)
        self.assertEqual(instance.user_client.send_message.await_count, 2)


class MediaFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_retrieved_file_job_waits_for_final_delivery_before_completion(self):
        process = AsyncMock(side_effect=['retrieved', None])
        instance = SimpleNamespace(bot_client=object(), user_client=object(),
                                   _process_media_by_file_unique_id=process)
        payload = dict(client_type='bot', file_unique_id='abc', to_user_id=7, msg_id=9)
        with patch('utils.asyncio.sleep', new_callable=AsyncMock) as sleep:
            await MediaUtils._run_media_job(instance, 'request', payload)
        sleep.assert_awaited_once_with(5)
        self.assertEqual(process.await_count, 2)
        self.assertEqual(process.await_args.kwargs, dict(client=instance.bot_client, **payload))

    async def test_history_floodwait_does_not_trigger_ref_fallback_or_refresh(self):
        client = SimpleNamespace(get_messages=AsyncMock(side_effect=FloodWaitError(request=None, capture=6707)),
                                 send_file=AsyncMock())
        instance = SimpleNamespace(start_media_request_worker=Mock(), user_client=client,
                                   send_media_via_bot=AsyncMock())
        with self.assertRaises(FloodWaitError):
            await MediaUtils.send_media_via_man(instance, client, 7, {'file_type': 'video'})
        client.send_file.assert_not_awaited()
        instance.send_media_via_bot.assert_not_awaited()

    async def test_db_reference_floodwait_does_not_trigger_bot_refresh(self):
        client = SimpleNamespace(get_messages=AsyncMock(side_effect=RuntimeError('deleted')),
                                 send_file=AsyncMock(side_effect=FloodWaitError(request=None, capture=100)))
        instance = SimpleNamespace(start_media_request_worker=Mock(), user_client=client,
                                   send_media_via_bot=AsyncMock())
        with self.assertRaises(FloodWaitError):
            await MediaUtils.send_media_via_man(instance, client, 7, {
                'file_type': 'video', 'doc_id': 1, 'access_hash': 2, 'file_reference': 'aa',
            })
        instance.send_media_via_bot.assert_not_awaited()

    async def test_backup_queue_failure_never_replays_successful_user_delivery(self):
        client = SimpleNamespace(
            get_messages=AsyncMock(return_value=SimpleNamespace(document='media')),
            send_file=AsyncMock(),
        )
        instance = SimpleNamespace(
            start_media_request_worker=Mock(), user_client=client,
            _media_queue=SimpleNamespace(enqueue=Mock(side_effect=RuntimeError('full'))),
        )
        await MediaUtils.send_media_via_man(instance, client, 7, {
            'chat_id': 1, 'message_id': 2, 'file_type': 'video',
        })
        client.send_file.assert_awaited_once_with(7, 'media', reply_to=None)
