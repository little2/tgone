"""Bounded, one-way MySQL data mirroring. See docs/sync_table.md.

The master is only read. Each sweep compares rows by primary key and writes
only differences to the slave. Per-table time/ID watermarks limit reads unless
--full is specified. media_auto_send is schema-only, including in full mode.
This is eventual consistency, not a binlog replica or an atomic snapshot.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import logging
import os
import re
from pathlib import Path
import signal
import ssl
import threading
import time

from dotenv import load_dotenv
import pymysql
from pymysql.cursors import DictCursor
from pymysql.constants import CLIENT


TABLES = (
    "bot", "video", "photo", "animation", "document", "file_extension",
    "file_records", "media_auto_send", "sora_content", "sora_media",
)
SCHEMA_ONLY = {"media_auto_send"}
DATA_TABLES = tuple(table for table in TABLES if table not in SCHEMA_ONLY)
TIME_COLUMNS = {
    "bot": "check_timestamp", "video": "update_time", "photo": "update_time",
    "animation": "update_time", "document": "update_time",
    "file_extension": "create_time", "file_records": "updated_at",
}
ID_TABLES = {"sora_content", "sora_media"}
LOG = logging.getLogger("sync_table")
STOP = threading.Event()


def ident(name):
    return "`" + name.replace("`", "``") + "`"


class TLSConnection(pymysql.connections.Connection):
    def _request_authentication(self):
        # Do not let older PyMySQL versions fall back to plaintext authentication.
        if not self.server_capabilities & CLIENT.SSL:
            raise pymysql.OperationalError(2026, "TLS required: server does not advertise TLS support")
        return super()._request_authentication()


@dataclass(frozen=True)
class Server:
    host: str
    port: int
    user: str
    password: str
    database: str
    ssl_ca: str | None = None
    ssl_mode: str = "VERIFY_IDENTITY"

    @classmethod
    def from_env(cls, role):
        prefix = f"SYNC_{role}_"
        values = {key: os.getenv(prefix + key, "") for key in
                  ("HOST", "USER", "PASSWORD", "DATABASE")}
        for key in ("HOST", "USER", "DATABASE"):
            if not values[key]:
                raise ValueError(f"缺少配置 {prefix}{key}")
        ca = os.getenv(prefix + "SSL_CA") or None
        default_mode = "DISABLED" if role == "MASTER" and not ca else "VERIFY_IDENTITY"
        mode = os.getenv(prefix + "SSL_MODE", default_mode).strip().upper()
        if mode not in {"DISABLED", "VERIFY_IDENTITY"}:
            raise ValueError(f"{prefix}SSL_MODE 只能是 DISABLED 或 VERIFY_IDENTITY")
        if mode == "DISABLED" and ca:
            raise ValueError(f"{prefix}SSL_MODE=DISABLED 时不可同时配置 SSL_CA")
        return cls(values["HOST"], int(os.getenv(prefix + "PORT", "3306")),
                   values["USER"], values["PASSWORD"], values["DATABASE"],
                   ca, mode)

    def connect(self, timeout):
        options = dict(host=self.host, port=self.port, user=self.user,
                       password=self.password, database=self.database,
                       charset="utf8mb4", autocommit=True, cursorclass=DictCursor,
                       connect_timeout=timeout, read_timeout=timeout, write_timeout=timeout)
        if self.ssl_mode == "DISABLED":
            return pymysql.connect(**options, ssl_disabled=True)
        try:
            # Use system trust by default; a configured private CA replaces it.
            # Passing SSLContext also preserves hostname verification on old clients.
            options["ssl"] = ssl.create_default_context(cafile=self.ssl_ca)
        except (OSError, ssl.SSLError) as exc:
            raise pymysql.OperationalError(2026, f"TLS CA configuration failed: {exc}") from exc
        return TLSConnection(**options)


def attach_error_context(exc, conn, operation, sql=""):
    context = getattr(conn, "_sync_context", None)
    if not isinstance(context, dict):
        context = {}
    if not hasattr(exc, "sync_context"):
        table = re.search(r"\b(?:FROM|INTO|UPDATE|TABLE)\s+`?([a-zA-Z_]+)", sql, re.I)
        exc.sync_context = dict(context, operation=operation,
                                table=table.group(1) if table and table.group(1) in TABLES else "-")


def connect_endpoint(server, role, timeout):
    context = dict(role=role, host=server.host, port=server.port,
                   user=server.user, database=server.database)
    try:
        conn = server.connect(timeout)
    except pymysql.MySQLError as exc:
        exc.sync_context = dict(context, operation="连接/登录", table="-")
        raise
    conn._sync_context = context
    LOG.info("MySQL 连接成功 role=%s host=%s port=%s user=%s database=%s ssl_mode=%s",
             role, server.host, server.port, server.user, server.database, server.ssl_mode)
    return conn


def log_database_error(exc, servers, retry):
    context = getattr(exc, "sync_context", {})
    code = exc.args[0] if exc.args else "unknown"
    reasons = {
        1045: "登录认证被拒绝：检查用户名、密码及该账号允许连接的客户端来源",
        1044: "账号无权访问目标数据库：检查数据库名称及授权",
        1049: "数据库不存在：检查数据库名称",
        2003: "无法连接 MySQL：检查地址、端口、监听状态及网络",
        2005: "无法解析 MySQL 主机名",
        2006: "MySQL 连接已断开",
        2013: "MySQL 通信中断或查询超时",
        2026: "TLS 初始化或校验失败：检查 CA 证书、证书主机名及服务器 TLS 支持",
        3159: "服务器要求 TLS 安全连接；请启用 TLS，并按需配置 SYNC_MASTER_SSL_CA / SYNC_SLAVE_SSL_CA",
        1205: "锁等待超时：目标记录或表正被其他事务占用",
        1213: "发生死锁：当前事务已回滚",
        1146: "所需表不存在",
        1054: "字段不存在：检查两端表结构",
        1062: "唯一键冲突：检查索引及并发写入",
        1406: "字段容量不足：检查两端字段类型和长度",
        1064: "表结构 SQL 与目标 MySQL 版本不兼容",
        1845: "该结构变更不支持在线执行，已停止；请安排维护窗口处理",
        1846: "该结构变更不支持 ALGORITHM=INPLACE/LOCK=NONE，已停止；请安排维护窗口处理",
        1847: "在线结构变更失败，已停止；请检查目标服务器的在线 DDL 支持",
    }
    reason = reasons.get(code, "数据库操作失败；已隐藏可能包含表内数据的原始 SQL 错误")
    # Authentication/connection errors have no SQL row values. Keep the useful
    # server reason there, but never expose DML errors (e.g. duplicate bot tokens).
    detail = "-"
    if context.get("operation") == "连接/登录" and len(exc.args) > 1:
        detail = str(exc.args[1])
        if "CERTIFICATE_VERIFY_FAILED" in detail or "certificate verify failed" in detail.lower():
            role = context.get("role", "master/slave").upper()
            reason = f"TLS 证书校验失败：检查 SYNC_{role}_SSL_CA、证书有效期及主机名；私有 CA 需使用服务商提供的 CA 文件"
    values = {key: str(context.get(key, "unknown")) for key in
              ("role", "operation", "table", "host", "port", "user", "database")}
    # Credentials may accidentally appear in a library error or configured label.
    def clean(value):
        for server in servers:
            if server.password:
                value = value.replace(server.password, "[REDACTED]")
        return " ".join(value.split())[:1000]
    values = {key: clean(value) for key, value in values.items()}
    LOG.error("MySQL 同步失败 role=%s operation=%s table=%s host=%s port=%s user=%s database=%s "
              "code=%s reason=%s detail=%s；%s",
              *(values[key] for key in ("role", "operation", "table", "host", "port", "user", "database")),
              code, reason, clean(detail), "本轮停止，下轮重新比对" if retry else "已停止执行")


def query(conn, sql, params=()):
    try:
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()
    except pymysql.MySQLError as exc:
        attach_error_context(exc, conn, "查询", sql)
        raise


def execute(conn, sql, params=()):
    try:
        with conn.cursor() as cursor:
            return cursor.execute(sql, params)
    except pymysql.MySQLError as exc:
        attach_error_context(exc, conn, "执行", sql)
        raise


@contextmanager
def transaction(conn):
    try:
        conn.begin()
        try:
            yield
            conn.commit()
        except BaseException:
            try:
                conn.rollback()
            except pymysql.MySQLError:
                pass  # Preserve the original operation's error and endpoint.
            raise
    except pymysql.MySQLError as exc:
        attach_error_context(exc, conn, "事务提交/回滚")
        raise


def key_filter(columns, keys):
    """Use indexed equality lookups, including composite primary keys."""
    if len(columns) == 1:
        sql = f"{ident(columns[0])} IN ({','.join(['%s'] * len(keys))})"
    else:
        lhs = "(" + ",".join(map(ident, columns)) + ")"
        row = "(" + ",".join(["%s"] * len(columns)) + ")"
        sql = f"{lhs} IN ({','.join([row] * len(keys))})"
    return sql, tuple(value for key in keys for value in key)


def after_key(columns, last):
    # Expanded lexicographic comparison lets MySQL use composite PK ranges.
    clauses, params = [], []
    for index, column in enumerate(columns):
        terms = [f"{ident(previous)} = %s" for previous in columns[:index]]
        terms.append(f"{ident(column)} > %s")
        clauses.append("(" + " AND ".join(terms) + ")")
        params.extend(last[:index + 1])
    return " OR ".join(clauses), tuple(params)


@dataclass
class Schema:
    name: str
    columns: tuple[str, ...]
    primary: tuple[str, ...]
    # Each unique index consists of (column, optional prefix length) pairs.
    unique: tuple[tuple[tuple[str, int | None], ...], ...]
    signature: tuple

    def key(self, row):
        return tuple(row[column] for column in self.primary)


def canonical_sql(sql):
    """Compare equivalent MySQL/MariaDB syntax without altering quoted values."""
    raw = re.findall(r"`(?:``|[^`])*`|'(?:''|\\.|[^'\\])*'|\"(?:\"\"|\\.|[^\"\\])*\"|"
                     r"[A-Za-z_][A-Za-z_0-9]*|\d+(?:\.\d+)?|[^\s]", sql)
    tokens = [("quoted", token) if token[0] in "'\"`" else ("sql", token.lower()) for token in raw]
    result = []
    pos = 0
    # ZEROFILL uses display width for formatting, so retain it in that case.
    keep_width = ("sql", "zerofill") in tokens
    integers = {"tinyint", "smallint", "mediumint", "int", "integer", "bigint"}
    while pos < len(tokens):
        kind, value = tokens[pos]
        if kind == "sql" and value in integers:
            value = "int" if value == "integer" else value
            result.append((kind, value))
            if (not keep_width and pos + 3 < len(tokens) and tokens[pos + 1] == ("sql", "(")
                    and tokens[pos + 2][0] == "sql" and tokens[pos + 2][1].isdigit()
                    and tokens[pos + 3] == ("sql", ")")):
                pos += 4
                continue
        elif (kind == "sql" and value == "current_timestamp"
              and tokens[pos + 1:pos + 3] == [("sql", "("), ("sql", ")")]):
            result.append((kind, value))
            pos += 3
            continue
        elif (kind == "sql" and value == "default" and tokens[pos + 1:pos + 2] == [("sql", "null")]):
            # Explicit DEFAULT NULL and an implicit nullable default are equivalent.
            pos += 2
            continue
        else:
            result.append((kind, value))
        pos += 1
    return tuple(result)


def column_signature(row, generated):
    default = row.get("Default")
    if (isinstance(default, str) and re.match(r"^(timestamp|datetime)\b", row["Type"], re.I)
            and re.fullmatch(r"current_timestamp(?:\(\d*\))?", default, re.I)):
        default = canonical_sql(default)
    extra = re.sub(r"\bDEFAULT_GENERATED\b", "", row.get("Extra") or "", flags=re.I)
    return (row["Field"], canonical_sql(row["Type"]), row.get("Collation"), row.get("Null"),
            default, canonical_sql(extra), canonical_sql(generated or ""), row.get("Comment", ""))


def inspect_schema(conn, database, table):
    rows = query(conn, "SELECT ENGINE FROM information_schema.TABLES "
                 "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s", (database, table))
    if not rows:
        return None
    if rows[0]["ENGINE"] != "InnoDB":
        raise ValueError(f"{table} 必须使用 InnoDB，避免表锁")
    columns = query(conn, f"SHOW FULL COLUMNS FROM {ident(table)}")
    indexes = query(conn, f"SHOW INDEX FROM {ident(table)}")
    unique = {}
    for row in indexes:
        if not row["Non_unique"]:
            if not row["Column_name"]:
                raise ValueError(f"{table} 暂不支持表达式唯一索引")
            unique.setdefault(row["Key_name"], []).append(
                (row["Seq_in_index"], row["Column_name"], row["Sub_part"]))
    if "PRIMARY" not in unique:
        raise ValueError(f"{table} 缺少主键，无法安全分页同步")
    primary = tuple(value[1] for value in sorted(unique.pop("PRIMARY")))
    unique_indexes = tuple(sorted(
        (tuple((col, prefix) for _, col, prefix in sorted(parts)) for parts in unique.values()),
        key=lambda index: tuple((col, prefix or 0) for col, prefix in index)))
    # Generated columns are recomputed by MySQL; their definition is validated too.
    generated = {row["COLUMN_NAME"]: row["GENERATION_EXPRESSION"] for row in query(
        conn, "SELECT COLUMN_NAME, GENERATION_EXPRESSION FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s", (database, table))}
    if (any(generated.get(col) for index in unique_indexes for col, _ in index)
            or any(generated.get(col) for col in primary)):
        raise ValueError(f"{table} 暂不支持生成列唯一索引")
    signature = tuple(column_signature(row, generated.get(row["Field"], "")) for row in columns)
    writable = tuple(row["Field"] for row in columns if not generated.get(row["Field"]))
    return Schema(table, writable, primary, unique_indexes, signature)


def ddl_parts(text, separator=","):
    """Split SHOW CREATE definitions without splitting expressions or literals."""
    parts, start, depth, quote = [], 0, 0, None
    pos = 0
    while pos < len(text):
        char = text[pos]
        if quote:
            if char == "\\" and quote != "`":
                pos += 2
                continue
            if char == quote:
                if pos + 1 < len(text) and text[pos + 1] == quote:
                    pos += 2
                    continue
                quote = None
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == separator and depth == 0:
            parts.append(text[start:pos].strip())
            start = pos + 1
        pos += 1
    if quote or depth:
        raise ValueError("无法解析 SHOW CREATE TABLE：引号或括号不完整")
    parts.append(text[start:].strip())
    return parts


@dataclass
class TableDDL:
    columns: dict[str, str]
    keys: dict[str, str]
    options: str
    create: str
    column_metadata: dict | None = None

    @property
    def foreign_keys(self):
        return {name: sql for name, sql in self.keys.items() if " FOREIGN KEY " in sql}


def same_column(source, target, name):
    if source.column_metadata is not None and target.column_metadata is not None:
        return source.column_metadata.get(name) == target.column_metadata.get(name)
    return canonical_sql(source.columns[name]) == canonical_sql(target.columns[name])


def structure_differences(source, target):
    if target is None:
        return ["missing_table"]
    differences = []
    if list(source.columns) != list(target.columns):
        differences.append("column_names_or_order")
    for name in source.columns.keys() & target.columns.keys():
        if not same_column(source, target, name):
            differences.append("column:" + name)
    for name in source.keys.keys() | target.keys.keys():
        if canonical_sql(source.keys.get(name, "")) != canonical_sql(target.keys.get(name, "")):
            differences.append("key:" + name)
    if canonical_sql(source.options) != canonical_sql(target.options):
        differences.append("table_options")
    return sorted(differences)


class StructureMismatch(ValueError):
    """Retryable structure validation failure; data synchronization must wait."""


def read_ddl(conn, database, table, target_db=None):
    LOG.info("检查表结构 database=%s table=%s", database, table)
    exists = query(conn, "SELECT TABLE_TYPE FROM information_schema.TABLES "
                   "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s", (database, table))
    if not exists:
        return None
    if exists[0]["TABLE_TYPE"] != "BASE TABLE":
        raise ValueError(f"{table} 是视图而非数据表，无法自动对齐")
    text = query(conn, f"SHOW CREATE TABLE {ident(table)}")[0]["Create Table"]
    if target_db and target_db != database:
        # SHOW CREATE normally omits same-database qualifiers on REFERENCES.
        text = re.sub(r"(REFERENCES\s+)" + re.escape(ident(database)) + r"\s*\.",
                      lambda match: match.group(1) + ident(target_db) + ".", text, flags=re.I)
    # SHOW CREATE emits each top-level definition on its own line. The last
    # newline followed by ')' precedes the table options, not a generated expr.
    opening = text.index("(")
    closing = text.rfind("\n)")
    if closing < opening:
        raise ValueError(f"无法解析 {table} 的 SHOW CREATE TABLE")
    columns, keys = {}, {}
    for definition in ddl_parts(text[opening + 1:closing]):
        column = re.match(r"`((?:``|[^`])+)`\s", definition)
        if column:
            columns[column.group(1).replace("``", "`")] = definition
            continue
        if definition.startswith("PRIMARY KEY "):
            name = "PRIMARY"
        else:
            key = re.match(r"(?:(?:UNIQUE|FULLTEXT|SPATIAL) )?KEY `((?:``|[^`])+)`|"
                           r"CONSTRAINT `((?:``|[^`])+)`", definition)
            if not key:
                raise ValueError(f"{table} 存在暂不支持的表结构定义")
            name = (key.group(1) or key.group(2)).replace("``", "`")
            name = ("CONSTRAINT:" if definition.startswith("CONSTRAINT ") else "INDEX:") + name
        keys[name] = definition
    options = re.sub(r"\s+AUTO_INCREMENT=\d+", "", text[closing + 2:].strip())
    if "PARTITION BY" in options or "PERIOD FOR" in text:
        raise ValueError(f"{table} 的分区/时态表结构暂不支持自动对齐")
    # Effective metadata resolves inherited vs explicit COLLATE and quoted vs
    # unquoted numeric defaults, which SHOW CREATE renders differently by vendor.
    generated = {row["COLUMN_NAME"]: row["GENERATION_EXPRESSION"] for row in query(
        conn, "SELECT COLUMN_NAME, GENERATION_EXPRESSION FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s", (database, table))}
    metadata = {row["Field"]: column_signature(row, generated.get(row["Field"], ""))
                for row in query(conn, f"SHOW FULL COLUMNS FROM {ident(table)}")}
    return TableDDL(columns, keys, options, text, metadata)


def ddl_changes(source, target):
    changes = []
    for name, definition in target.keys.items():
        if name in target.foreign_keys:
            continue
        if canonical_sql(source.keys.get(name, "")) != canonical_sql(definition):
            if name == "PRIMARY":
                changes.append("DROP PRIMARY KEY")
            elif name.startswith("INDEX:"):
                changes.append("DROP INDEX " + ident(name.split(":", 1)[1]))
            else:
                changes.append("DROP CONSTRAINT " + ident(name.split(":", 1)[1]))
    for name in target.columns:
        if name not in source.columns:
            changes.append("DROP COLUMN " + ident(name))
    reorder = list(source.columns) != list(target.columns)
    previous = None
    for name, definition in source.columns.items():
        placement = " FIRST" if previous is None else " AFTER " + ident(previous)
        if name not in target.columns:
            changes.append("ADD COLUMN " + definition + placement)
        elif not same_column(source, target, name) or reorder:
            changes.append("MODIFY COLUMN " + definition + placement)
        previous = name
    for name, definition in source.keys.items():
        if name not in source.foreign_keys and canonical_sql(target.keys.get(name, "")) != canonical_sql(definition):
            changes.append("ADD " + definition)
    if canonical_sql(source.options) != canonical_sql(target.options):
        changes.append(source.options)
    return changes


def check_external_dependencies(conn, database):
    relations = query(conn, "SELECT TABLE_SCHEMA, TABLE_NAME, REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME "
                      "FROM information_schema.KEY_COLUMN_USAGE WHERE REFERENCED_TABLE_NAME IS NOT NULL "
                      "AND (TABLE_SCHEMA=%s OR REFERENCED_TABLE_SCHEMA=%s)", (database, database))
    selected = {(database, table) for table in TABLES}
    for row in relations:
        child = (row["TABLE_SCHEMA"], row["TABLE_NAME"])
        parent = (row["REFERENCED_TABLE_SCHEMA"], row["REFERENCED_TABLE_NAME"])
        if (child in selected) != (parent in selected):
            raise ValueError("存在连接同步清单与清单外表的外键，无法安全自动对齐结构")


def align_structures(master, slave, master_db, slave_db, check_only=False):
    source = {table: read_ddl(master, master_db, table, slave_db) for table in TABLES}
    for table, ddl in source.items():
        if ddl is None:
            raise ValueError(f"master 缺少表 {table}")
    check_external_dependencies(master, master_db)
    check_external_dependencies(slave, slave_db)
    target = {table: read_ddl(slave, slave_db, table) for table in TABLES}
    differences = {table: structure_differences(source[table], target[table]) for table in TABLES}
    different = [table for table in TABLES if differences[table]]
    if not different:
        LOG.info("结构检查通过：%d 张表与 master 一致", len(TABLES))
        return
    if check_only:
        for table in different:
            LOG.error("结构差异 table=%s items=%s", table, ",".join(differences[table]))
        raise StructureMismatch("slave 表缺失或结构不同：" + ", ".join(different))
    LOG.info("结构对齐开始 tables=%s", ",".join(different))
    execute(slave, "SET SESSION FOREIGN_KEY_CHECKS=0")
    # Drop managed foreign keys first, including unchanged child tables, so parent
    # indexes/column definitions can change. Rebuild them from master afterwards.
    for table in reversed(TABLES):
        if target[table]:
            for name in target[table].foreign_keys:
                LOG.info("结构变更 table=%s action=drop_foreign_key", table)
                execute(slave, f"ALTER TABLE {ident(table)} DROP FOREIGN KEY "
                        + ident(name.split(":", 1)[1]) + ", ALGORITHM=INPLACE, LOCK=NONE")
    for table in TABLES:
        if target[table] is None:
            LOG.info("结构变更 table=%s action=create_table", table)
            # Add foreign keys only after all parent tables have been aligned.
            ddl = source[table]
            definitions = list(ddl.columns.values()) + [definition for name, definition in ddl.keys.items()
                                                       if name not in ddl.foreign_keys]
            execute(slave, f"CREATE TABLE {ident(table)} (" + ",".join(definitions) + ") " + ddl.options)
        else:
            changes = ddl_changes(source[table], target[table])
            if changes:
                LOG.info("结构变更 table=%s action=alter_table changes=%d", table, len(changes))
                execute(slave, f"ALTER TABLE {ident(table)} " + ", ".join(changes)
                        + ", ALGORITHM=INPLACE, LOCK=NONE")
    for table in TABLES:
        for definition in source[table].foreign_keys.values():
            LOG.info("结构变更 table=%s action=add_foreign_key", table)
            execute(slave, f"ALTER TABLE {ident(table)} ADD {definition}, ALGORITHM=INPLACE, LOCK=NONE")
    # Verify the resulting canonical definitions, including normal indexes and options.
    align_structures(master, slave, master_db, slave_db, check_only=True)
    LOG.info("结构对齐完成")


def load_schemas(master, slave, master_db, slave_db, create_missing=False, check_only=False):
    # create_missing remains accepted for older callers; creation is now automatic.
    align_structures(master, slave, master_db, slave_db, check_only)
    schemas = []
    for table in TABLES:
        if table in SCHEMA_ONLY:
            # Structure is already aligned; local task rows remain untouched.
            schemas.append(Schema(table, (), (), (), ()))
            continue
        source = inspect_schema(master, master_db, table)
        if source is None:
            raise ValueError(f"master 缺少表 {table}")
        target = inspect_schema(slave, slave_db, table)
        if target is None:
            raise ValueError(f"slave 的表 {table} 在结构对齐后消失，请检查并发 DDL")
        if (source.signature, source.primary, source.unique) != (
                target.signature, target.primary, target.unique):
            raise StructureMismatch(f"{table} 的 master/slave 字段元数据或唯一索引仍不兼容")
        schemas.append(source)
    triggers = query(slave, "SELECT EVENT_OBJECT_TABLE FROM information_schema.TRIGGERS "
                     "WHERE TRIGGER_SCHEMA=%s", (slave_db,))
    if any(row["EVENT_OBJECT_TABLE"] in DATA_TABLES for row in triggers):
        raise ValueError("slave 同步表存在触发器，无法保证原样覆盖，请先移除触发器")
    # The slave session suppresses FK cascades during authoritative reconciliation.
    # Reject references crossing the boundary rather than orphan unrelated tables.
    foreign_keys = query(slave, "SELECT TABLE_SCHEMA, TABLE_NAME, REFERENCED_TABLE_SCHEMA, "
                         "REFERENCED_TABLE_NAME FROM information_schema.KEY_COLUMN_USAGE "
                         "WHERE REFERENCED_TABLE_NAME IS NOT NULL AND "
                         "(TABLE_SCHEMA=%s OR REFERENCED_TABLE_SCHEMA=%s)", (slave_db, slave_db))
    selected = {(slave_db, table) for table in DATA_TABLES}
    for row in foreign_keys:
        child = (row["TABLE_SCHEMA"], row["TABLE_NAME"])
        parent = (row["REFERENCED_TABLE_SCHEMA"], row["REFERENCED_TABLE_NAME"])
        if (child in selected) != (parent in selected):
            raise ValueError("slave 存在连接同步表与清单外表的外键，请先处理该依赖")
    return schemas


class Mirror:
    def __init__(self, master, slave, batch_size=300, pause=0.1, stop=STOP, full=False):
        self.master, self.slave = master, slave
        self.batch_size, self.pause, self.stop = batch_size, pause, stop
        self.full = full

    def pages(self, conn, schema, columns, filter_sql="", filter_params=()):
        last = None
        while not self.stop.is_set():
            where, params = ("", ()) if last is None else after_key(schema.primary, last)
            predicates = [f"({part})" for part in (filter_sql, where) if part]
            rows = query(conn, f"SELECT {','.join(map(ident, columns))} FROM {ident(schema.name)} "
                         + ("WHERE " + " AND ".join(predicates) + " " if predicates else "")
                         + f"ORDER BY {','.join(map(ident, schema.primary))} LIMIT %s",
                         (*filter_params, *params, self.batch_size))
            if not rows:
                return
            last = schema.key(rows[-1])
            yield rows
            if self.stop.wait(self.pause):
                return

    def remove_unique_conflicts(self, schema, row):
        # A slave may have assigned the master's unique value to another PK.
        # Remove that slave row before upsert; never change source identifiers.
        for index in schema.unique:
            if any(row[col] is None for col, _ in index):
                continue
            terms, params = [], []
            for col, prefix in index:
                if prefix:
                    terms.append(f"LEFT({ident(col)},{int(prefix)}) = LEFT(%s,{int(prefix)})")
                else:
                    terms.append(f"{ident(col)} = %s")
                params.append(row[col])
            same_pk = " AND ".join(f"{ident(col)} = %s" for col in schema.primary)
            execute(self.slave, f"DELETE FROM {ident(schema.name)} WHERE "
                    + " AND ".join(terms) + f" AND NOT ({same_pk})",
                    (*params, *schema.key(row)))

    def source_filter(self, schema):
        if self.full:
            return "", ()
        if schema.name in ID_TABLES:
            if "id" not in schema.columns:
                raise ValueError(f"{schema.name} 缺少 id，无法按 ID 增量同步")
            watermark = query(self.slave, f"SELECT MAX(`id`) AS watermark FROM {ident(schema.name)}")[0]["watermark"]
            if watermark is not None:
                LOG.info("table=%s id_max=%s", schema.name, watermark)
                return "`id` > %s", (watermark,)
        elif schema.name in TIME_COLUMNS:
            column = TIME_COLUMNS[schema.name]
            if column not in schema.columns:
                raise ValueError(f"{schema.name} 缺少 {column}，无法按时间增量同步")
            expr = "COALESCE(`check_timestamp`,0)" if schema.name == "bot" else ident(column)
            watermark = query(self.slave, f"SELECT MIN({expr}) AS watermark FROM {ident(schema.name)}")[0]["watermark"]
            if watermark is not None:
                # Include the boundary: multiple updates may share the same second.
                filter_sql = f"{ident(column)} >= %s"
                # Unknown datetime values must remain eligible, especially new media
                # whose update_time is NULL until the first edit.
                if schema.name != "bot" or watermark <= 0:
                    filter_sql += f" OR {ident(column)} IS NULL"
                LOG.info("table=%s %s_min=%s", schema.name, column, watermark)
                return filter_sql, (watermark,)
        return "", ()

    def copy_changes(self, schema):
        if schema.name in SCHEMA_ONLY:
            return 0, 0
        scanned = written = 0
        LOG.info("开始同步数据 table=%s mode=%s", schema.name, "full" if self.full else "incremental")
        filter_sql, filter_params = self.source_filter(schema)
        cols = ",".join(map(ident, schema.columns))
        # Explicitly write timestamp fields as well, suppressing ON UPDATE drift.
        upsert = (f"INSERT INTO {ident(schema.name)} ({cols}) VALUES "
                  f"({','.join(['%s'] * len(schema.columns))}) ON DUPLICATE KEY UPDATE "
                  + ",".join(f"{ident(col)}=VALUES({ident(col)})" for col in schema.columns))
        for batch, rows in enumerate(self.pages(self.master, schema, schema.columns, filter_sql, filter_params), 1):
            where, params = key_filter(schema.primary, [schema.key(row) for row in rows])
            existing = {schema.key(row): row for row in query(
                self.slave, f"SELECT {cols} FROM {ident(schema.name)} WHERE {where}", params)}
            changed = [row for row in rows if existing.get(schema.key(row)) != row]
            # One row per transaction keeps long captions and multiple unique-index
            # lookups from holding a batch's locks. A failed row is retried next sweep.
            for row in changed:
                if self.stop.is_set():
                    return scanned, written
                with transaction(self.slave):
                    self.remove_unique_conflicts(schema, row)
                    execute(self.slave, upsert, tuple(row[col] for col in schema.columns))
                written += 1
            scanned += len(rows)
            LOG.info("数据同步进度 table=%s batch=%d batch_rows=%d batch_written=%d scanned=%d written=%d",
                     schema.name, batch, len(rows), len(changed), scanned, written)
        return scanned, written

    def delete_extras(self, schema):
        if schema.name in SCHEMA_ONLY:
            return 0
        scanned = deleted = 0
        LOG.info("开始检查多余记录 table=%s", schema.name)
        for batch, rows in enumerate(self.pages(self.slave, schema, schema.primary), 1):
            keys = [schema.key(row) for row in rows]
            where, params = key_filter(schema.primary, keys)
            present = {schema.key(row) for row in query(
                self.master, f"SELECT {','.join(map(ident, schema.primary))} "
                f"FROM {ident(schema.name)} WHERE {where}", params)}
            missing = [key for key in keys if key not in present]
            if missing and not self.stop.is_set():
                where, params = key_filter(schema.primary, missing)
                with transaction(self.slave):
                    deleted += execute(self.slave, f"DELETE FROM {ident(schema.name)} WHERE {where}", params)
            scanned += len(rows)
            LOG.info("删除检查进度 table=%s batch=%d scanned=%d deleted=%d",
                     schema.name, batch, scanned, deleted)
        return deleted

    def sweep(self, schemas):
        # Children first for removals; parents first for inserts. FK checks are
        # session-local off so correcting an ID never cascades into unchanged rows.
        for schema in reversed(schemas):
            if self.stop.is_set():
                return
            if schema.name not in SCHEMA_ONLY:
                LOG.info("table=%s deleted=%d", schema.name, self.delete_extras(schema))
        for schema in schemas:
            if self.stop.is_set():
                return
            if schema.name in SCHEMA_ONLY:
                LOG.info("table=%s schema_only=true", schema.name)
                continue
            scanned, written = self.copy_changes(schema)
            LOG.info("table=%s scanned=%d written=%d", schema.name, scanned, written)


def configure_session(conn, lock_timeout):
    execute(conn, "SET SESSION innodb_lock_wait_timeout=%s", (lock_timeout,))
    execute(conn, "SET SESSION lock_wait_timeout=%s", (lock_timeout,))
    execute(conn, "SET SESSION time_zone='+00:00'")
    # Fixed SQL mode preserves explicit zero auto-increment IDs and rejects truncation.
    execute(conn, "SET SESSION sql_mode='STRICT_ALL_TABLES,NO_AUTO_VALUE_ON_ZERO'")


def check_distinct(master, slave):
    sql = "SELECT @@hostname AS host, @@port AS port, DATABASE() AS db"
    if query(master, sql)[0] == query(slave, sql)[0]:
        raise ValueError("master 和 slave 指向同一数据库，拒绝执行")


def parser():
    result = argparse.ArgumentParser(description="单向 MySQL 数据镜像：master 覆盖 slave",
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    result.add_argument("--env-file", default=str(Path(__file__).with_name(".env.sync")))
    result.add_argument("--batch-size", type=int, default=300, help="每批读取的行数")
    result.add_argument("--batch-pause", type=float, default=0.1, help="批次间暂停秒数")
    result.add_argument("--interval", type=float, default=60, help="完成一轮后的等待秒数")
    result.add_argument("--timeout", type=int, default=15, help="连接及网络读写超时秒数")
    result.add_argument("--lock-timeout", type=int, default=2)
    result.add_argument("--once", action="store_true", help="只执行一轮")
    result.add_argument("--full", action="store_true", help="所有数据同步表全量比对；media_auto_send 仍只同步表结构")
    result.add_argument("--check", action="store_true", help="只检查连接和结构，不修改表数据")
    result.add_argument("--create-missing", action="store_true", help="兼容旧命令；现在默认自动建立缺表并对齐结构")
    return result


def run(args):
    if not (1 <= args.batch_size <= 1000) or args.batch_pause < 0 or args.interval < 1:
        raise ValueError("batch-size 需为 1~1000，batch-pause 需 >=0，interval 需 >=1")
    if args.timeout < 1 or args.lock_timeout < 1:
        raise ValueError("timeout 和 lock-timeout 需 >=1")
    load_dotenv(args.env_file, override=False)
    source, target = Server.from_env("MASTER"), Server.from_env("SLAVE")
    LOG.info("同步程序启动 interval=%ss batch_size=%d batch_pause=%ss mode=%s",
             args.interval, args.batch_size, args.batch_pause, "full" if args.full else "incremental")
    round_number = 0
    schemas = None
    while not STOP.is_set():
        round_number += 1
        started = time.monotonic()
        LOG.info("开始同步轮次 round=%d", round_number)
        master = slave = None
        try:
            master = connect_endpoint(source, "master", args.timeout)
            slave = connect_endpoint(target, "slave", args.timeout)
            check_distinct(master, slave)
            configure_session(master, args.lock_timeout)
            configure_session(slave, args.lock_timeout)
            execute(master, "SET SESSION TRANSACTION READ ONLY")
            # Advisory lock prevents two copies of this program writing concurrently.
            if not args.check:
                locked = query(slave, "SELECT GET_LOCK('tgone_sync_table',0) AS acquired")[0]["acquired"]
                if locked != 1:
                    raise ValueError("slave 已有同步程序运行，拒绝重复启动")
            if schemas is None:
                schemas = load_schemas(master, slave, source.database, target.database,
                                       args.create_missing, check_only=args.check)
                LOG.info("启动结构检查完成：后续轮次复用结构，仅同步数据")
            if args.check:
                LOG.info("检查通过：%d 张表，结构兼容；未修改表数据", len(schemas))
                return 0
            execute(slave, "SET SESSION FOREIGN_KEY_CHECKS=0")
            Mirror(master, slave, args.batch_size, args.batch_pause, full=args.full).sweep(schemas)
            LOG.info("本轮结束 round=%d elapsed=%.2fs interrupted=%s",
                     round_number, time.monotonic() - started, STOP.is_set())
            if args.once:
                return 0 if not STOP.is_set() else 130
        except StructureMismatch as exc:
            LOG.error("%s；结构复核未通过，尚未开始数据同步", exc)
            if args.once or args.check:
                return 1
        except ValueError as exc:
            LOG.error("%s", exc)
            return 1
        except pymysql.MySQLError as exc:
            log_database_error(exc, (source, target), retry=not (args.once or args.check))
            if args.once or args.check:
                return 1
        finally:
            for conn in (slave, master):
                if conn is not None:
                    conn.close()
        if not STOP.is_set():
            LOG.info("等待下一轮 seconds=%s；按 Ctrl+C 停止", args.interval)
            STOP.wait(args.interval)
    return 0


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for event in (signal.SIGINT, signal.SIGTERM):
        signal.signal(event, lambda *_: STOP.set())
    try:
        return run(parser().parse_args())
    except (ValueError, OSError) as exc:
        LOG.error("启动失败：%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
