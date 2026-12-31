import aiomysql
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from app_timezone import MYSQL_TIMEZONE
import time
from typing import Optional, Dict, Any, List
from lz_memory_cache import MemoryCache
import asyncio
import ssl
from functools import wraps
from inspect import stack

DBError = aiomysql.Error
DBIntegrityError = aiomysql.IntegrityError
DBOperationalError = aiomysql.OperationalError
_reporting_operation = ContextVar("mysql_reporting_operation", default=None)


class PoolConnectionError(DBOperationalError):
    """The driver could not create a usable pool."""


def is_mysql_connection_error(exc: Exception) -> bool:
    return isinstance(exc, (PoolConnectionError, aiomysql.InterfaceError)) or (
        isinstance(exc, aiomysql.OperationalError) and bool(exc.args)
        and exc.args[0] in (1040, 1044, 1045, 1049, 1129, 1130, 1203,
                            2002, 2003, 2005, 2006, 2013, 2026, 2055)
    )


def _report_connection_failure(func):
    """Report a public operation's final connection error, after retries and cleanup."""
    @wraps(func)
    async def wrapper(cls, *args, **kwargs):
        report = cls._on_connection_error
        owner = (cls, asyncio.current_task())
        # A query can call ensure_pool repeatedly while reconnecting. Only its outer call reports.
        if report is None or _reporting_operation.get() == owner:
            return await func(cls, *args, **kwargs)
        token = _reporting_operation.set(owner)
        try:
            return await func(cls, *args, **kwargs)
        except (DBOperationalError, aiomysql.InterfaceError) as exc:
            if is_mysql_connection_error(exc):
                code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else type(exc).__name__
                try:
                    await report(f"❌ [MySQLPool] 数据库连接失败（{func.__name__}，{code}）")
                except Exception as notify_error:
                    print(f"❌ [MySQLPool] 连接错误通知失败：{type(notify_error).__name__}", flush=True)
            raise
        finally:
            _reporting_operation.reset(token)
    return wrapper


def _caller_info():
    frames = stack()
    if len(frames) > 2:
        frame = frames[2]
        return f"{frame.filename.split('/')[-1]}:{frame.function}:{frame.lineno}"
    return "unknown"


def reconnecting(func):
    """
    通用断线重连装饰器：
    - 只针对 aiomysql.OperationalError
    - 错误码 2006 / 2013 时重建连接池，最多重试 10 次（总计 11 次尝试）
    - 每次重试前分别等待 1、2、…、10 秒
    - 重建时无法连接（2003）也继续重试；次数耗尽或其它错误则抛出
    """
    @wraps(func)
    async def wrapper(*args, **kwargs):
        cls = args[0] if args else None
        max_retries = 10
        for attempt in range(max_retries + 1):
            rebuilding = False
            try:
                if attempt:
                    rebuilding = True
                    await cls._rebuild_pool()
                    rebuilding = False
                return await func(*args, **kwargs)
            except aiomysql.OperationalError as e:
                code = e.args[0] if e.args else None
                msg = e.args[1] if len(e.args) > 1 else ""

                retryable = code in (2006, 2013) or (rebuilding and code == 2003)
                if not cls or not retryable or attempt == max_retries:
                    print(f"❌ [MySQLPool] OperationalError {code}: {msg}", flush=True)
                    raise

                retry_number = attempt + 1
                print(
                    f"⚠️ [MySQLPool] 连接错误 {code}: {msg} → "
                    f"等待 {retry_number} 秒后重建连接池，重试 {retry_number}/{max_retries}",
                    flush=True,
                )

                await asyncio.sleep(retry_number)
    return wrapper

# tgone_mysql.py

class MySQLPool:
    _pool = None
    _config: Optional[Dict[str, Any]] = None
    _lock = asyncio.Lock()
    _cache_ready = False
    cache = None
    _closing = False  # ✅ 新增：标记正在 close/rebuild，避免 acquire 竞态
    _debug_mode = False
    _on_connection_error: Optional[Callable[[str], Awaitable[None]]] = None

    @classmethod
    def configure(
        cls,
        *,
        host: str,
        user: str,
        password: str,
        database: str,
        port: int = 3306,
        ssl_context: Optional[ssl.SSLContext] = None,
        on_connection_error: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> None:
        """注入 MySQL 設定；必須在建立連線池之前呼叫。"""
        if cls._pool is not None:
            raise RuntimeError("MySQL pool 建立後不可重新設定")
        if not host or not user or not database:
            raise ValueError("MySQL host、user、database 不可為空")

        cls._config = {
            "host": host,
            "user": user,
            "password": password,
            "db": database,
            "port": int(port),
        }
        if ssl_context is not None:
            cls._config["ssl"] = ssl_context
        cls._on_connection_error = on_connection_error

    @classmethod
    def show_debug(cls,text):
        if cls._debug_mode:
            print(f"{text}", flush=True)

    @classmethod
    @_report_connection_failure
    async def init_pool(cls):
        # 锁外快路径
        if cls._pool_usable():
            return cls._pool

        async with cls._lock:
            # 锁内二次检查
            if cls._pool_usable():
                return cls._pool
            return await cls._init_pool_locked()

    @classmethod
    async def _init_pool_locked(cls):
        # 注意：这里不再加锁（调用方必须持锁）
        # 若 pool 对象存在但不可用，强制置空重建
        if cls._pool is not None and not cls._pool_usable():
            cls._pool = None

        if cls._pool is None:
            if cls._config is None:
                raise RuntimeError(
                    "MySQLPool 尚未設定，請先呼叫 MySQLPool.configure()"
                )
            try:
                cls._pool = await aiomysql.create_pool(
                    **cls._config,
                    charset="utf8mb4",
                    autocommit=True,
                    minsize=2,
                    maxsize=32,
                    pool_recycle=1800,
                    connect_timeout=10,
                    init_command=f"SET time_zone = '{MYSQL_TIMEZONE}'",
                )
            except Exception as exc:
                if is_mysql_connection_error(exc):
                    raise
                raise PoolConnectionError(*exc.args) from exc
            cls.show_debug("🔄 MySQL 连接池已创建")
            

        if not cls._cache_ready:
            cls.cache = MemoryCache()
            cls._cache_ready = True

        return cls._pool

    @classmethod
    @_report_connection_failure
    async def ensure_pool(cls):
        if cls._pool_usable():
            cls.show_debug("【MySQLPool】连接池可用，直接返回。")
            return cls._pool

        cls.show_debug("【MySQLPool】连接池不可用，准备加锁重建...")
        async with cls._lock:
            cls.show_debug("【MySQLPool】锁内检查连接池状态...")
            if cls._pool_usable():
                cls.show_debug("【MySQLPool】连接池可用（锁内检查），直接返回。")
                return cls._pool

            cls._closing = False
            cls.show_debug("【MySQLPool】连接池不可用，正在初始化...")
            return await cls._init_pool_locked()
        
    @classmethod
    @_report_connection_failure
    async def get_conn_cursor(cls):
        """
        ✅ 关键：acquire 前确保 pool 可用。
        这里不直接长时间持锁（避免吞吐下降），但要避免 acquire 与 close 交错。
        """
        cls.show_debug("【MySQLPool】获取连接池连接...")
        await cls.ensure_pool()
        cls.show_debug("【MySQLPool】连接池可用，正在 acquire 连接...")
        # acquire 仍可能在 close 刚发生时抛错 → 捕获并重建一次
        try:
            
            conn = await cls._pool.acquire()
            cls.show_debug("【MySQLPool】连接 acquire 成功。")
        except Exception as e:
            msg = str(e).lower()
            if "after closing pool" in msg or "closing pool" in msg:
                # 说明刚好撞上 close，重建并重试一次
                await cls._rebuild_pool()
                conn = await cls._pool.acquire()
            else:
                raise

        cursor = await conn.cursor(aiomysql.DictCursor)
        return conn, cursor

    @classmethod
    async def release(cls, conn, cursor):
        try:
            if cursor:
                await cursor.close()
        finally:
            if conn and cls._pool:
                cls._pool.release(conn)

    @classmethod
    async def close(cls):
        async with cls._lock:
            if cls._pool:
                cls._closing = True
                try:
                    cls._pool.close()
                    await cls._pool.wait_closed()
                finally:
                    cls._pool = None
                    cls._closing = False
                cls.show_debug("🛑 MySQL 连接池已关闭")

    @classmethod
    async def _rebuild_pool(cls):
        async with cls._lock:
            cls._closing = True
            if cls._pool:
                try:
                    cls._pool.close()
                    await cls._pool.wait_closed()
                except Exception as e:
                    print(f"⚠️ [MySQLPool] 关闭旧连接池出错: {e}", flush=True)

            cls._pool = None
            cls.show_debug("🔄 [MySQLPool] 正在重建 MySQL 连接池…")
            cls._closing = False
            await cls._init_pool_locked()

    @classmethod
    def _pool_usable(cls) -> bool:
        """
        判断连接池是否可用：
        - _pool 为空不可用
        - 正在 closing 不可用
        - aiomysql pool 处于 closed/closing 不可用（兼容不同版本属性）
        """
        p = cls._pool
        if p is None:
            return False
        if cls._closing:
            return False

        # aiomysql pool 通常有 closed/closing 或 _closed/_closing
        if getattr(p, "closed", False):
            return False
        if getattr(p, "closing", False):
            return False
        if getattr(p, "_closed", False):
            return False
        if getattr(p, "_closing", False):
            return False

        return True

    # ==================================================
    #   ✨ 统一 SQL helper：execute / fetchone / fetchall
    # ==================================================

    @classmethod
    @_report_connection_failure
    @reconnecting
    async def execute(cls, sql: str, params=None, error_tag: str = "", raise_on_error: bool = False) -> bool:
        conn, cur = await cls.get_conn_cursor()
        try:
            await cur.execute(sql, params or ())
            return True
        except aiomysql.OperationalError as e:
            if is_mysql_connection_error(e):
                raise
            if error_tag:
                tag = error_tag
            else:
                tag = _caller_info()
            print(
                f"⚠️ [{tag}] SQL 执行出错 execute: {e} | \nsql={sql} | \nparams={params}",
                flush=True,
            )
            if raise_on_error:
                raise
            return False
        except aiomysql.InterfaceError:
            raise
        except Exception as e:
            if error_tag:
                tag = error_tag
            else:
                tag = _caller_info()
            print(
                f"⚠️ [{tag}] SQL 执行出错 execute: {e} | \nsql={sql} | \nparams={params}",
                flush=True,
            )
            if raise_on_error:
                raise
            return False
        finally:
            await cls.release(conn, cur)

    @classmethod
    @_report_connection_failure
    @reconnecting
    async def fetchone(cls, sql: str, params=None, error_tag: str = "") -> Optional[Dict[str, Any]]:
        conn, cur = await cls.get_conn_cursor()
        try:
            await cur.execute(sql, params or ())
            return await cur.fetchone()
        except aiomysql.OperationalError as e:
            if is_mysql_connection_error(e):
                raise
            if error_tag:
                tag = error_tag
            else:
                tag = _caller_info()
            print(
                f"⚠️ [{tag}] SQL 执行出错 fetchone: {e} | sql={sql} | params={params}",
                flush=True,
            )
            return None
        except aiomysql.InterfaceError:
            raise
        except Exception as e:
            if error_tag:
                tag = error_tag
            else:
                tag = _caller_info()
            print(
                f"⚠️ [{tag}] SQL 执行出错 fetchone: {e} | sql={sql} | params={params}",
                flush=True,
            )
            return None
        finally:
            await cls.release(conn, cur)

    @classmethod
    @_report_connection_failure
    @reconnecting
    async def fetchall(cls, sql: str, params=None, error_tag: str = "") -> List[Dict[str, Any]]:
        conn, cur = await cls.get_conn_cursor()
        try:
            await cur.execute(sql, params or ())
            return await cur.fetchall()
        except aiomysql.OperationalError as e:
            if is_mysql_connection_error(e):
                raise
            if error_tag:
                tag = error_tag
            else:
                tag = _caller_info()
            print(
                f"⚠️ [{tag}] SQL 执行出错 fetchall: {e} | sql={sql} | params={params}",
                flush=True,
            )
            return []
        except aiomysql.InterfaceError:
            raise
        except Exception as e:
            if error_tag:
                tag = error_tag
            else:
                tag = _caller_info()
            print(
                f"⚠️ [{tag}] SQL 执行出错 fetchall: {e} | sql={sql} | params={params}",
                flush=True,
            )
            return []
        finally:
            await cls.release(conn, cur)

    @classmethod
    @_report_connection_failure
    async def transaction(cls, fn):
        """执行原子事务；仅在事务开始前断线时重试，避免重复提交。"""
        for attempt in range(3):
            await cls.ensure_pool()
            pool = cls._pool
            conn = None
            cur = None
            started = False
            try:
                conn = await pool.acquire()
                # 事务尚未开始，可以安全地重连失效的空闲连接。
                await conn.ping(reconnect=True)
                cur = await conn.cursor(aiomysql.DictCursor)
                await conn.begin()
                started = True
                result = await fn(cur)
                await conn.commit()
                return result
            except BaseException as exc:
                disconnected = (
                    isinstance(exc, aiomysql.OperationalError)
                    and exc.args and exc.args[0] in (2006, 2013)
                ) or isinstance(exc, aiomysql.InterfaceError)
                if conn is not None:
                    if disconnected or isinstance(exc, asyncio.CancelledError):
                        conn.close()
                    elif started and not conn.closed:
                        try:
                            await conn.rollback()
                        except Exception as rollback_error:
                            conn.close()
                            cls.show_debug(f"[MySQLPool] 回滚失败，保留原始异常：{rollback_error}")
                if not (disconnected and not started and attempt < 2):
                    raise
                cls.show_debug(f"[MySQLPool] 事务开始前断线，重试 {attempt + 2}/3")
            finally:
                # 释放到取得连接时的池，避免并发重建后释放到另一个池。
                try:
                    if cur is not None:
                        try:
                            await cur.close()
                        except Exception as cleanup_error:
                            if conn is not None:
                                conn.close()
                            cls.show_debug(f"[MySQLPool] 游标关闭失败：{cleanup_error}")
                finally:
                    if conn is not None:
                        pool.release(conn)



''''''
