import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import aiomysql
import pytest

from tgone_mysql import MySQLPool, reconnecting


@pytest.mark.parametrize("code", [2006, 2013])
def test_disconnect_retries_ten_times_with_increasing_delays(monkeypatch, code):
    sleep = AsyncMock()
    monkeypatch.setattr("tgone_mysql.asyncio.sleep", sleep)
    pool = SimpleNamespace(_rebuild_pool=AsyncMock())
    query = AsyncMock(side_effect=aiomysql.OperationalError(code, "disconnected"))

    with pytest.raises(aiomysql.OperationalError):
        asyncio.run(reconnecting(query)(pool, "SELECT 1"))

    assert query.await_count == 11
    assert pool._rebuild_pool.await_count == 10
    assert sleep.await_args_list == [call(i) for i in range(1, 11)]


def test_retry_returns_result_after_recovery(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("tgone_mysql.asyncio.sleep", sleep)
    pool = SimpleNamespace(_rebuild_pool=AsyncMock())
    query = AsyncMock(side_effect=[aiomysql.OperationalError(2013, "lost"), {"id": 1}])

    assert asyncio.run(reconnecting(query)(pool)) == {"id": 1}
    assert query.await_count == 2
    sleep.assert_awaited_once_with(1)


def test_failed_rebuild_remains_in_retry_budget(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("tgone_mysql.asyncio.sleep", sleep)
    pool = SimpleNamespace(_rebuild_pool=AsyncMock(
        side_effect=aiomysql.OperationalError(2003, "cannot connect")
    ))
    query = AsyncMock(side_effect=aiomysql.OperationalError(2013, "lost"))

    with pytest.raises(aiomysql.OperationalError) as exc:
        asyncio.run(reconnecting(query)(pool))

    assert exc.value.args[0] == 2003
    assert query.await_count == 1
    assert pool._rebuild_pool.await_count == 10
    assert sleep.await_args_list == [call(i) for i in range(1, 11)]


def test_other_sql_errors_are_not_retried(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("tgone_mysql.asyncio.sleep", sleep)
    pool = SimpleNamespace(_rebuild_pool=AsyncMock())
    query = AsyncMock(side_effect=aiomysql.OperationalError(1054, "unknown column"))

    with pytest.raises(aiomysql.OperationalError):
        asyncio.run(reconnecting(query)(pool))

    query.assert_awaited_once()
    pool._rebuild_pool.assert_not_awaited()
    sleep.assert_not_awaited()


def test_rebuild_initializes_without_acquiring_lock_again(monkeypatch):
    class Pool(MySQLPool):
        _pool = None
        _lock = asyncio.Lock()

    async def initialize():
        assert Pool._lock.locked()

    initialize_mock = AsyncMock(side_effect=initialize)
    monkeypatch.setattr(Pool, "_init_pool_locked", initialize_mock)

    async def run():
        await asyncio.wait_for(Pool._rebuild_pool(), timeout=1)

    asyncio.run(run())
    initialize_mock.assert_awaited_once()
    assert not Pool._lock.locked()


def transaction_pool(monkeypatch, connections):
    from unittest.mock import Mock
    pool = SimpleNamespace(acquire=AsyncMock(side_effect=connections), release=Mock())
    monkeypatch.setattr(MySQLPool, '_pool', pool)
    monkeypatch.setattr(MySQLPool, 'ensure_pool', AsyncMock())
    return pool


def transaction_connection():
    from unittest.mock import Mock
    cursor = SimpleNamespace(close=AsyncMock())
    conn = SimpleNamespace(
        ping=AsyncMock(), cursor=AsyncMock(return_value=cursor),
        begin=AsyncMock(), commit=AsyncMock(), rollback=AsyncMock(),
        close=Mock(), closed=False,
    )
    return conn


def test_transaction_retries_disconnect_before_begin(monkeypatch):
    first, second = transaction_connection(), transaction_connection()
    first.begin.side_effect = aiomysql.OperationalError(2013, 'lost')
    pool = transaction_pool(monkeypatch, [first, second])
    body = AsyncMock(return_value=24)
    assert asyncio.run(MySQLPool.transaction(body)) == 24
    first.ping.assert_awaited_once_with(reconnect=True)
    first.close.assert_called_once()
    first.rollback.assert_not_awaited()
    body.assert_awaited_once()
    second.commit.assert_awaited_once()
    assert pool.release.call_count == 2


@pytest.mark.parametrize('stage', ['body', 'commit'])
def test_transaction_does_not_replay_after_start(monkeypatch, stage):
    conn = transaction_connection()
    pool = transaction_pool(monkeypatch, [conn])
    error = aiomysql.OperationalError(2013, 'lost')
    body = AsyncMock(return_value=24)
    if stage == 'body':
        body.side_effect = error
    else:
        conn.commit.side_effect = error
    with pytest.raises(aiomysql.OperationalError) as caught:
        asyncio.run(MySQLPool.transaction(body))
    assert caught.value is error
    body.assert_awaited_once()
    pool.acquire.assert_awaited_once()
    conn.rollback.assert_not_awaited()
    conn.close.assert_called_once()


def test_transaction_rollback_failure_preserves_original_error(monkeypatch):
    conn = transaction_connection()
    pool = transaction_pool(monkeypatch, [conn])
    error = ValueError('invalid script')
    conn.rollback.side_effect = aiomysql.InterfaceError('Not connected')
    with pytest.raises(ValueError) as caught:
        asyncio.run(MySQLPool.transaction(AsyncMock(side_effect=error)))
    assert caught.value is error
    conn.close.assert_called_once()
    pool.release.assert_called_once_with(conn)


def test_transaction_bounds_retries(monkeypatch):
    connections = [transaction_connection() for _ in range(3)]
    for conn in connections:
        conn.ping.side_effect = aiomysql.OperationalError(2013, 'lost')
    pool = transaction_pool(monkeypatch, connections)
    body = AsyncMock()
    with pytest.raises(aiomysql.OperationalError):
        asyncio.run(MySQLPool.transaction(body))
    assert pool.acquire.await_count == 3
    body.assert_not_awaited()
    assert pool.release.call_count == 3


@pytest.mark.parametrize("operation,args", [
    ("init_pool", ()), ("ensure_pool", ()), ("get_conn_cursor", ()),
    ("fetchone", ("SELECT 1",)), ("fetchall", ("SELECT 1",)),
    ("execute", ("SELECT 1",)), ("transaction", (AsyncMock(),)),
])
def test_connection_refused_reports_once_and_propagates(monkeypatch, operation, args):
    class Pool(MySQLPool):
        _lock = asyncio.Lock()
        _pool = None

    error = aiomysql.OperationalError(2003, "cannot connect")
    notify = AsyncMock(side_effect=RuntimeError("notification unavailable"))
    Pool.configure(host="localhost", database="test", user="test", password="", on_connection_error=notify)
    monkeypatch.setattr(aiomysql, "create_pool", AsyncMock(side_effect=error))

    with pytest.raises(aiomysql.OperationalError) as caught:
        asyncio.run(getattr(Pool, operation)(*args))
    assert caught.value is error
    notify.assert_awaited_once()
    assert "2003" in notify.await_args.args[0]


@pytest.mark.parametrize("recovers", [True, False])
def test_switchbot_only_receives_terminal_reconnect_failures(monkeypatch, recovers):
    class Pool(MySQLPool):
        _pool = None

    notify = AsyncMock()
    Pool.configure(host="localhost", database="test", user="test", password="", on_connection_error=notify)
    lost = aiomysql.OperationalError(2013, "lost")
    offline = aiomysql.OperationalError(2003, "offline")
    cur = SimpleNamespace(execute=AsyncMock(), fetchone=AsyncMock(return_value={"ok": 1}))
    monkeypatch.setattr(Pool, "get_conn_cursor", AsyncMock(side_effect=[lost, (None, cur)]))
    monkeypatch.setattr(Pool, "_rebuild_pool", AsyncMock(side_effect=None if recovers else offline))
    monkeypatch.setattr(Pool, "release", AsyncMock())
    monkeypatch.setattr("tgone_mysql.asyncio.sleep", AsyncMock())
    if recovers:
        assert asyncio.run(Pool.fetchone("SELECT 1")) == {"ok": 1}
        notify.assert_not_awaited()
    else:
        with pytest.raises(aiomysql.OperationalError) as caught:
            asyncio.run(Pool.fetchone("SELECT 1"))
        assert caught.value is offline
        assert Pool._rebuild_pool.await_count == 10
        notify.assert_awaited_once()
        assert "2003" in notify.await_args.args[0]


def test_sql_error_is_not_reported_as_connection_failure(monkeypatch):
    notify = AsyncMock()
    monkeypatch.setattr(MySQLPool, "_on_connection_error", notify)
    error = aiomysql.OperationalError(1054, "unknown column")
    cur = SimpleNamespace(execute=AsyncMock(side_effect=error))
    monkeypatch.setattr(MySQLPool, "get_conn_cursor", AsyncMock(return_value=(None, cur)))
    monkeypatch.setattr(MySQLPool, "release", AsyncMock())
    with pytest.raises(aiomysql.OperationalError) as caught:
        asyncio.run(MySQLPool.execute("SELECT missing", raise_on_error=True))
    assert caught.value is error
    notify.assert_not_awaited()
