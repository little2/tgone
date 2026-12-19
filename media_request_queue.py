"""Durable media jobs and a shared, conservative Telethon request gate.

Use one MediaUtils owner per account/database. Put the database on a persistent
volume to retain jobs and cooldowns across container replacement.
"""

import asyncio
from contextvars import ContextVar
from datetime import datetime
from html import escape
import json
from pathlib import Path
import sqlite3
import time

from app_timezone import APP_TIMEZONE
from telethon.errors import FloodWaitError
from telethon.utils import get_peer_id

CURRENT_MEDIA_JOB = ContextVar('current_media_job', default='background')


def describe_target(target):
    if target is None:
        return 'unknown'
    if isinstance(target, (int, str)):
        return str(target)
    try:
        return str(get_peer_id(target))
    except (TypeError, ValueError, AttributeError):
        # Never dump entity objects: their repr can contain access hashes.
        return type(target).__name__


class MediaJobStore:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                job_key TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
                due REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL DEFAULT 'pending', error TEXT
            );
            CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value REAL NOT NULL);
        """)
        self.db.commit()

    def get_setting(self, name):
        row = self.db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        return row[0] if row else 0.0

    def set_setting(self, name, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, value))

    def put(self, key, kind, payload, due):
        with self.db:
            self.db.execute("DELETE FROM jobs WHERE job_key=? AND state='failed'", (key,))
            return self.db.execute(
                "INSERT OR IGNORE INTO jobs(job_key,kind,payload,due) VALUES (?,?,?,?)",
                (key, kind, json.dumps(payload), due),
            ).rowcount == 1

    def next_job(self, kind):
        return self.db.execute(
            "SELECT job_key,payload,due,attempts FROM jobs "
            "WHERE kind=? AND state='pending' ORDER BY due,rowid LIMIT 1", (kind,),
        ).fetchone()

    def pending_count(self):
        return self.db.execute("SELECT COUNT(*) FROM jobs WHERE state='pending'").fetchone()[0]

    def finish(self, key, retain=False):
        with self.db:
            if retain:
                self.db.execute("UPDATE jobs SET state='done' WHERE job_key=?", (key,))
            else:
                self.db.execute("DELETE FROM jobs WHERE job_key=?", (key,))

    def fail(self, key, attempts, error):
        # Keep failed work inspectable without endlessly repeating bad requests.
        with self.db:
            self.db.execute(
                "UPDATE jobs SET attempts=?,error=?,state=?,due=? WHERE job_key=?",
                (attempts, error, 'failed' if attempts >= 3 else 'pending',
                 time.time() + min(60 * 2 ** attempts, 3600), key),
            )


class TelethonRequestGate:
    def __init__(self, store, notifier=None, interval=5.0):
        self.store = store
        self.notifier = notifier
        self.interval = max(0.1, float(interval))
        self.lock = asyncio.Lock()
        self.cooldown_until = store.get_setting('cooldown_until')
        self.next_request = 0.0

    async def call(self, method, *args, _media_target=None, _media_purpose=None,
                   _media_pending_count=None, **kwargs):
        # Only one RPC is in flight. Holding this lock during a cooldown makes
        # every media worker observe the same deadline; the event loop stays free.
        async with self.lock:
            while True:
                delay = max(self.cooldown_until, self.next_request) - time.time()
                if delay > 0:
                    await asyncio.sleep(delay)
                try:
                    result = await method(*args, **kwargs)
                    return result
                except FloodWaitError as exc:
                    now = time.time()
                    already_cooling = now < self.cooldown_until
                    seconds = max(1, int(exc.seconds))
                    self.cooldown_until = max(self.cooldown_until, now + seconds + 2)
                    self.store.set_setting('cooldown_until', self.cooldown_until)
                    request = type(getattr(exc, 'request', None)).__name__
                    stage = getattr(method, '__name__', type(method).__name__)
                    target = describe_target(_media_target if _media_target is not None
                                             else args[0] if args else kwargs.get('entity'))
                    purpose = _media_purpose or stage
                    resume = datetime.fromtimestamp(self.cooldown_until, APP_TIMEZONE).isoformat()
                    print(f'[media-rate] stage={stage} request={request} wait={seconds}s '
                          f'target={target} purpose={purpose} '
                          f'resume={resume} job={CURRENT_MEDIA_JOB.get()} error={exc}', flush=True)
                    if not already_cooling and self.notifier:
                        try:
                            await self.notifier(
                                '⏳ Telegram 媒体请求限流\n'
                                f'阶段：{escape(stage)} / {escape(request)}\n'
                                f'实际目标：{escape(target)}\n用途：{escape(purpose)}\n'
                                f'等待：{seconds} 秒\n恢复时间：{resume}\n'
                                f'任务：{escape(CURRENT_MEDIA_JOB.get())}\n'
                                f'待处理：{(_media_pending_count or self.store.pending_count)()}\n'
                                f'错误：{escape(str(exc))}'
                            )
                        except Exception as error:
                            print(f'[media-rate] 通知发送失败：{error}', flush=True)
                    # Retry this exact RPC, rather than replaying successful sends.
                finally:
                    self.next_request = time.time() + self.interval


class RateLimitedClient:
    """Route media RPCs through one gate; keep client properties accessible."""
    METHODS = {'send_file', 'send_message', 'get_messages', 'get_entity',
               'get_input_entity', 'get_me', 'delete_messages', 'forward_messages'}

    def __init__(self, client, gate):
        self.client = client
        self.gate = gate
        self.entities = {}

    def __getattr__(self, name):
        method = getattr(self.client, name)
        if name not in self.METHODS:
            return method

        async def request(*args, **kwargs):
            purpose = kwargs.pop('_media_purpose', name)

            async def invoke(*call_args, target=None, purpose=purpose, **call_kwargs):
                if getattr(self.client, 'account_rpc_gate_enabled', False):
                    from account_request_gate import RPC_CONTEXT
                    context_target = target if target is not None else (
                        call_args[0] if call_args else call_kwargs.get('entity'))
                    token = RPC_CONTEXT.set(dict(purpose=purpose, target=context_target,
                                                 pending_count=self.gate.store.pending_count))
                    try:
                        return await method(*call_args, **call_kwargs)
                    finally:
                        RPC_CONTEXT.reset(token)
                metadata = dict(_media_purpose=purpose)
                if target is not None:
                    metadata['_media_target'] = target
                return await self.gate.call(method, *call_args, **metadata, **call_kwargs)

            if name == 'get_input_entity' and args and isinstance(args[0], str):
                key = args[0]
                if key in self.entities:
                    return self.entities[key]
                result = await invoke(*args, target=key, **kwargs)
                if len(self.entities) >= 512:
                    self.entities.pop(next(iter(self.entities)))
                self.entities[key] = result
                return result
            if name in {'send_file', 'send_message'} and args and isinstance(args[0], str):
                peer = await self.get_input_entity(args[0], _media_purpose=f'resolve:{purpose}')
                args = (peer, *args[1:])
            return await invoke(*args, **kwargs)
        return request

    async def __call__(self, request):
        if getattr(self.client, 'account_rpc_gate_enabled', False):
            return await self.client(request)
        return await self.gate.call(self.client, request)


class DurableMediaQueue:
    def __init__(self, store, handler, notifier=None, backup_interval=30):
        self.store = store
        self.handler = handler
        self.notifier = notifier
        self.backup_interval = max(1, float(backup_interval))
        self.tasks = []
        self.waiters = {}
        self.events = {kind: asyncio.Event() for kind in ('request', 'backup')}

    def start(self):
        if not self.tasks:
            self.tasks = [asyncio.create_task(self.worker(kind)) for kind in self.events]

    def enqueue(self, kind, payload):
        # Foreground dedupe includes the destination/reply. Different users still
        # get their own delivery; successful backups remain deduplicated on disk.
        key = kind + ':' + json.dumps(payload, sort_keys=True)
        if kind == 'backup' and payload.get('file_unique_id'):
            key = 'backup:' + json.dumps([payload['target'], payload['file_unique_id']])
        exists = self.store.db.execute("SELECT 1 FROM jobs WHERE job_key=?", (key,)).fetchone()
        if not exists and self.store.pending_count() >= 1000:
            raise RuntimeError('媒体队列已满，请稍后重试')
        self.store.put(key, kind, payload, time.time())
        self.events[kind].set()
        return key

    async def submit(self, payload):
        key = self.enqueue('request', payload)
        future = self.waiters.get(key)
        if future is None:
            future = asyncio.get_running_loop().create_future()
            # A cancelled caller doesn't discard the durable work or leave an
            # unobserved exception when the worker eventually finishes.
            future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            self.waiters[key] = future
        self.start()
        return await asyncio.shield(future)

    async def worker(self, kind):
        event = self.events[kind]
        while True:
            event.clear()
            row = self.store.next_job(kind)
            if row is None:
                await event.wait()
                continue
            key, raw, due, attempts = row
            if kind == 'backup':
                due = max(due, self.store.get_setting('next_backup'))
                # Foreground retrievals take priority over optional backups.
                if self.store.next_job('request') is not None:
                    await asyncio.sleep(1)
                    continue
            delay = due - time.time()
            if delay > 0:
                try:
                    await asyncio.wait_for(event.wait(), timeout=min(delay, 60))
                except asyncio.TimeoutError:
                    pass
                continue
            token = CURRENT_MEDIA_JOB.set(key)
            try:
                result = await self.handler(kind, json.loads(raw))
            except asyncio.CancelledError:
                raise  # Pending record survives shutdown/restart.
            except Exception as exc:
                attempts += 1
                self.store.fail(key, attempts, str(exc))
                print(f'[media-queue] kind={kind} attempts={attempts} error={exc}', flush=True)
                if attempts >= 3:
                    waiter = self.waiters.pop(key, None)
                    if waiter and not waiter.done():
                        waiter.set_exception(exc)
                    if self.notifier:
                        try:
                            await self.notifier('❌ 媒体任务重试失败，已保留记录\n'
                                                f'任务：{escape(key)}\n错误：{escape(str(exc))}')
                        except Exception as error:
                            print(f'[media-queue] 通知发送失败：{error}', flush=True)
            else:
                self.store.finish(key, retain=kind == 'backup')
                waiter = self.waiters.pop(key, None)
                if waiter and not waiter.done():
                    waiter.set_result(result)
            finally:
                CURRENT_MEDIA_JOB.reset(token)
                if kind == 'backup':
                    self.store.set_setting('next_backup', time.time() + self.backup_interval)

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        self.store.db.close()
