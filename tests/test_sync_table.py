import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sync_table as sync


class SyncUnitTests(unittest.TestCase):
    def schema(self):
        return sync.Schema("example", ("id", "value"), ("id",), (), ())

    def test_server_enables_verified_tls_with_system_or_custom_ca(self):
        for ca in (None, "/test/private-ca.pem"):
            with self.subTest(ca=ca), patch.object(sync.ssl, "create_default_context") as context, \
                    patch.object(sync, "TLSConnection") as connect:
                server = sync.Server("db.example", 3306, "reader", "secret", "db", ca)
                server.connect(15)
                context.assert_called_once_with(cafile=ca)
                self.assertIs(connect.call_args.kwargs["ssl"], context.return_value)

    def test_master_keeps_original_transport_and_slave_defaults_to_tls(self):
        environment = {f"SYNC_{role}_{key}": value for role in ("MASTER", "SLAVE")
                       for key, value in (("HOST", "db.example"), ("USER", "reader"), ("DATABASE", "db"))}
        with patch.dict(os.environ, environment, clear=True):
            master = sync.Server.from_env("MASTER")
            slave = sync.Server.from_env("SLAVE")
            self.assertEqual(master.ssl_mode, "DISABLED")
            self.assertEqual(slave.ssl_mode, "VERIFY_IDENTITY")
            with patch.object(sync.pymysql, "connect") as connect, patch.object(sync, "TLSConnection") as tls:
                master.connect(15)
                self.assertTrue(connect.call_args.kwargs["ssl_disabled"])
                tls.assert_not_called()
            os.environ["SYNC_MASTER_SSL_MODE"] = "VERIFY_IDENTITY"
            self.assertEqual(sync.Server.from_env("MASTER").ssl_mode, "VERIFY_IDENTITY")
            del os.environ["SYNC_MASTER_SSL_MODE"]
            os.environ["SYNC_MASTER_SSL_CA"] = "/private/ca.pem"
            self.assertEqual(sync.Server.from_env("MASTER").ssl_mode, "VERIFY_IDENTITY")

    def test_tls_rejects_plaintext_server_before_authentication(self):
        conn = sync.TLSConnection(defer_connect=True)
        conn.server_capabilities = 0
        with patch.object(sync.pymysql.connections.Connection, "_request_authentication") as authenticate:
            with self.assertRaises(sync.pymysql.OperationalError) as caught:
                conn._request_authentication()
            self.assertEqual(caught.exception.args[0], 2026)
            authenticate.assert_not_called()

    def test_invalid_ca_reports_tls_error(self):
        server = sync.Server("db.example", 3306, "reader", "secret", "db", "/missing/ca.pem")
        with patch.object(sync.ssl, "create_default_context", side_effect=FileNotFoundError("missing CA")):
            with self.assertRaises(sync.pymysql.OperationalError) as caught:
                sync.connect_endpoint(server, "slave", 15)
        self.assertEqual(caught.exception.args[0], 2026)
        self.assertEqual(caught.exception.sync_context["role"], "slave")

    def test_wrapped_certificate_error_has_role_specific_ca_hint(self):
        error = sync.pymysql.OperationalError(2003, "CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain")
        error.sync_context = dict(role="master", operation="连接/登录")
        with self.assertLogs(sync.LOG, level="ERROR") as logs:
            sync.log_database_error(error, (), retry=False)
        self.assertIn("TLS 证书校验失败", logs.output[0])
        self.assertIn("SYNC_MASTER_SSL_CA", logs.output[0])

    def test_run_reuses_schema_after_success_and_data_reconnect(self):
        from contextlib import ExitStack
        for failure in ("none", "data", "startup", "structure"):
            with self.subTest(failure=failure), ExitStack() as stack:
                stop = threading.Event()
                waits = 0

                def wait(_seconds):
                    nonlocal waits
                    waits += 1
                    if waits == 2:
                        stop.set()

                stack.enter_context(patch.object(sync, "STOP", stop))
                stack.enter_context(patch.object(stop, "wait", side_effect=wait))
                stack.enter_context(patch.object(sync, "load_dotenv"))
                server = sync.Server("test-host", 3306, "test-user", "", "test-db")
                stack.enter_context(patch.object(sync.Server, "from_env", return_value=server))
                connections = [Mock() for _ in range(4)]
                connect = stack.enter_context(patch.object(sync, "connect_endpoint", side_effect=connections))
                stack.enter_context(patch.object(sync, "check_distinct"))
                stack.enter_context(patch.object(sync, "configure_session"))
                stack.enter_context(patch.object(sync, "execute"))
                stack.enter_context(patch.object(sync, "query", return_value=[dict(acquired=1)]))
                schemas = [self.schema()]
                error = sync.pymysql.OperationalError(2013, "connection lost")
                load = stack.enter_context(patch.object(sync, "load_schemas", return_value=schemas))
                mirror = stack.enter_context(patch.object(sync, "Mirror"))
                stack.enter_context(patch.object(sync, "log_database_error"))
                if failure == "startup":
                    load.side_effect = [error, schemas]
                if failure == "structure":
                    load.side_effect = [sync.StructureMismatch("test structure mismatch"), schemas]
                if failure == "data":
                    mirror.return_value.sweep.side_effect = [error, None]
                self.assertEqual(sync.run(sync.parser().parse_args([])), 0)
                self.assertEqual(load.call_count, 2 if failure in {"startup", "structure"} else 1)
                self.assertEqual(mirror.return_value.sweep.call_count, 1 if failure in {"startup", "structure"} else 2)
                self.assertEqual(connect.call_count, 4)
                for call in mirror.return_value.sweep.call_args_list:
                    self.assertIs(call.args[0], schemas)
                for conn in connections:
                    conn.close.assert_called_once()

    def test_mysql_mariadb_equivalent_definitions_do_not_generate_alters(self):
        source = sync.TableDDL({"id": "`id` bigint unsigned NOT NULL",
                                "value": "`value` mediumtext",
                                "created": "`created` timestamp NULL DEFAULT CURRENT_TIMESTAMP"},
                               {"PRIMARY": "PRIMARY KEY (`id`)"}, "ENGINE=InnoDB", "")
        target = sync.TableDDL({"id": "`id` bigint(20) unsigned NOT NULL",
                                "value": "`value` mediumtext DEFAULT NULL",
                                "created": "`created` timestamp NULL DEFAULT current_timestamp()"},
                               {"PRIMARY": "PRIMARY KEY (`id`)"}, "ENGINE=InnoDB", "")
        self.assertEqual(sync.structure_differences(source, target), [])
        self.assertEqual(sync.ddl_changes(source, target), [])

    def test_equivalent_metadata_ignores_display_width_and_default_generated(self):
        mysql = dict(Field="created", Type="timestamp", Collation=None, Null="YES",
                     Default="CURRENT_TIMESTAMP", Extra="DEFAULT_GENERATED on update CURRENT_TIMESTAMP")
        mariadb = {**mysql, "Default": "current_timestamp()", "Extra": "on update current_timestamp()"}
        self.assertEqual(sync.column_signature(mysql, ""), sync.column_signature(mariadb, ""))
        mysql = dict(Field="id", Type="bigint unsigned", Collation=None, Null="NO", Default=None, Extra="")
        self.assertEqual(sync.column_signature(mysql, ""), sync.column_signature({**mysql, "Type": "bigint(20) unsigned"}, ""))

    def test_effective_metadata_handles_inherited_collation_and_default_rendering(self):
        row = dict(Field="value", Type="varchar(20)", Collation="utf8mb4_bin", Null="YES", Default="1", Extra="")
        metadata = {"value": sync.column_signature(row, "")}
        source = sync.TableDDL({"value": "`value` varchar(20) COLLATE utf8mb4_bin DEFAULT '1'"},
                               {}, "ENGINE=InnoDB", "", metadata)
        target = sync.TableDDL({"value": "`value` varchar(20) DEFAULT 1"},
                               {}, "ENGINE=InnoDB", "", dict(metadata))
        self.assertEqual(sync.structure_differences(source, target), [])
        self.assertEqual(sync.ddl_changes(source, target), [])
        target.column_metadata["value"] = sync.column_signature({**row, "Collation": "utf8mb4_general_ci"}, "")
        self.assertEqual(sync.structure_differences(source, target), ["column:value"])
        self.assertTrue(sync.ddl_changes(source, target))

    def test_canonical_comparison_preserves_real_type_and_literal_differences(self):
        for left, right in (("int", "bigint"), ("int unsigned", "int"), ("varchar(10)", "varchar(20)"),
                            ("decimal(10,2)", "decimal(10,3)"), ("int(5) zerofill", "int(10) zerofill"),
                            ("DEFAULT 'CURRENT_TIMESTAMP'", "DEFAULT 'current_timestamp'"),
                            ("enum('int(5)','b')", "enum('int','b')"),
                            ("COMMENT 'DEFAULT NULL'", "COMMENT ''")):
            with self.subTest(left=left, right=right):
                self.assertNotEqual(sync.canonical_sql(left), sync.canonical_sql(right))

    def test_ddl_split_preserves_quoted_commas_and_nested_expressions(self):
        parts = ["`kind` enum('a,b','c') DEFAULT 'a,b'", "`value` varchar(20) COMMENT 'x, ) y'",
                 "KEY `idx` (`kind`,`value`)"]
        self.assertEqual(sync.ddl_parts(",\n".join(parts)), parts)
        with self.assertRaises(ValueError):
            sync.ddl_parts("`value` varchar(20) COMMENT 'unfinished")

    def test_ddl_diff_tracks_columns_indexes_and_order(self):
        source = sync.TableDDL(dict(id="`id` bigint NOT NULL", value="`value` text", added="`added` int DEFAULT 7"),
                               {"PRIMARY": "PRIMARY KEY (`id`)", "INDEX:new": "KEY `new` (`added`)"}, "ENGINE=InnoDB", "")
        target = sync.TableDDL(dict(value="`value` text COMMENT 'old'", id="`id` int NOT NULL", extra="`extra` int"),
                               {"PRIMARY": "PRIMARY KEY (`id`)", "INDEX:old": "KEY `old` (`extra`)"}, "ENGINE=InnoDB", "")
        changes = sync.ddl_changes(source, target)
        self.assertIn("DROP INDEX `old`", changes)
        self.assertIn("DROP COLUMN `extra`", changes)
        self.assertIn("MODIFY COLUMN `id` bigint NOT NULL FIRST", changes)
        self.assertIn("ADD COLUMN `added` int DEFAULT 7 AFTER `value`", changes)
        self.assertIn("ADD KEY `new` (`added`)", changes)

    def test_ddl_reader_ignores_runtime_auto_increment_counter(self):
        ddl = "CREATE TABLE `bot` (\n  `id` bigint NOT NULL AUTO_INCREMENT,\n  PRIMARY KEY (`id`)\n) ENGINE=InnoDB AUTO_INCREMENT=999 DEFAULT CHARSET=utf8mb4"
        with patch.object(sync, "query", side_effect=[[dict(TABLE_TYPE="BASE TABLE")], [{"Create Table": ddl}],
                         [], [dict(Field="id", Type="bigint", Null="NO", Default=None, Extra="auto_increment")]]):
            parsed = sync.read_ddl(object(), "master", "bot")
        self.assertNotIn("AUTO_INCREMENT=999", parsed.options)
        self.assertIn("AUTO_INCREMENT", parsed.columns["id"])

    def test_composite_cursor_is_indexed_lexicographic_predicate(self):
        sql, params = sync.after_key(("a", "b", "c"), (1, 2, 3))
        self.assertEqual(sql, "(`a` > %s) OR (`a` = %s AND `b` > %s) OR (`a` = %s AND `b` = %s AND `c` > %s)")
        self.assertEqual(params, (1, 1, 2, 1, 2, 3))

    def test_composite_lookup_and_identifier_escaping(self):
        sql, params = sync.key_filter(("a", "b"), [(1, 2), (3, 4)])
        self.assertEqual(sql, "(`a`,`b`) IN ((%s,%s),(%s,%s))")
        self.assertEqual(params, (1, 2, 3, 4))
        self.assertEqual(sync.ident("a`b"), "`a``b`")

    def test_only_changed_rows_are_written(self):
        master, slave = object(), Mock()
        mirror = sync.Mirror(master, slave, stop=threading.Event())
        rows = [dict(id=1, value="same"), dict(id=2, value="master"), dict(id=3, value="new")]
        mirror.pages = Mock(return_value=iter([rows]))
        with patch.object(sync, "query", return_value=[rows[0], dict(id=2, value="slave")]), \
                patch.object(sync, "execute") as execute:
            self.assertEqual(mirror.copy_changes(self.schema()), (3, 2))
        self.assertEqual([call.args[2] for call in execute.call_args_list], [(2, "master"), (3, "new")])
        slave.commit.assert_called_with()
        self.assertEqual(slave.commit.call_count, 2)

    def test_deletes_only_keys_absent_from_master(self):
        mirror = sync.Mirror(object(), Mock(), stop=threading.Event())
        mirror.pages = Mock(return_value=iter([[dict(id=1), dict(id=2)]]))
        with patch.object(sync, "query", return_value=[dict(id=2)]), \
                patch.object(sync, "execute", return_value=1) as execute:
            self.assertEqual(mirror.delete_extras(self.schema()), 1)
        self.assertEqual(execute.call_args.args[2], (1,))

    def test_failed_write_rolls_back(self):
        conn = Mock()
        with self.assertRaises(RuntimeError):
            with sync.transaction(conn):
                raise RuntimeError("failed")
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    def test_bot_uses_inclusive_slave_minimum_and_full_can_bypass_it(self):
        schema = sync.Schema("bot", ("id", "check_timestamp"), ("id",), (), ())
        for watermark, expected in ((100, ("`check_timestamp` >= %s", (100,))),
                                    (0, ("`check_timestamp` >= %s OR `check_timestamp` IS NULL", (0,))),
                                    (None, ("", ()))):
            with self.subTest(watermark=watermark):
                mirror = sync.Mirror(object(), object())
                mirror.pages = Mock(return_value=iter([]))
                with patch.object(sync, "query", return_value=[dict(watermark=watermark)]):
                    mirror.copy_changes(schema)
                self.assertEqual(mirror.pages.call_args.args[3:], expected)
        mirror = sync.Mirror(object(), object(), full=True)
        mirror.pages = Mock(return_value=iter([]))
        with patch.object(sync, "query") as query:
            mirror.copy_changes(schema)
            query.assert_not_called()
        self.assertEqual(mirror.pages.call_args.args[3:], ("", ()))

    def test_pagination_keeps_time_filter_on_every_page(self):
        schema = sync.Schema("bot", ("id", "check_timestamp"), ("id",), (), ())
        mirror = sync.Mirror(object(), object(), pause=0, stop=threading.Event())
        with patch.object(sync, "query", side_effect=[[dict(id=3, check_timestamp=100)], []]) as query:
            list(mirror.pages(mirror.master, schema, schema.columns, "`check_timestamp` >= %s", (100,)))
        sql, params = query.call_args.args[1:]
        self.assertIn("WHERE (`check_timestamp` >= %s) AND ((`id` > %s))", sql)
        self.assertEqual(params, (100, 3, 100))

    def test_per_table_time_and_id_filters(self):
        from datetime import datetime
        moment = datetime(2026, 12, 19, 10, 0)
        mirror = sync.Mirror(object(), object())
        for table, column in sync.TIME_COLUMNS.items():
            if table == "bot":
                continue
            with self.subTest(table=table):
                schema = sync.Schema(table, ("id", column), ("id",), (), ())
                with patch.object(sync, "query", return_value=[dict(watermark=moment)]) as query:
                    self.assertEqual(mirror.source_filter(schema),
                                     (f"`{column}` >= %s OR `{column}` IS NULL", (moment,)))
                self.assertIn(f"MIN(`{column}`)", query.call_args.args[1])
                with patch.object(sync, "query", return_value=[dict(watermark=None)]):
                    self.assertEqual(mirror.source_filter(schema), ("", ()))
        for table in sync.ID_TABLES:
            schema = sync.Schema(table, ("id",), ("id",), (), ())
            with patch.object(sync, "query", return_value=[dict(watermark=100)]) as query:
                self.assertEqual(mirror.source_filter(schema), ("`id` > %s", (100,)))
            self.assertIn("MAX(`id`)", query.call_args.args[1])
            with patch.object(sync, "query", return_value=[dict(watermark=None)]):
                self.assertEqual(mirror.source_filter(schema), ("", ()))

    def test_schema_only_table_never_reads_or_writes_rows_even_with_full(self):
        schema = sync.Schema("media_auto_send", ("id",), ("id",), (), ())
        mirror = sync.Mirror(object(), object(), full=True)
        with patch.object(sync, "query") as query, patch.object(sync, "execute") as execute:
            self.assertEqual(mirror.copy_changes(schema), (0, 0))
            self.assertEqual(mirror.delete_extras(schema), 0)
            mirror.sweep([schema])
            query.assert_not_called()
            execute.assert_not_called()

    def test_same_database_is_rejected(self):
        with patch.object(sync, "query", return_value=[dict(host="same", port=3306, db="db")]):
            with self.assertRaisesRegex(ValueError, "同一数据库"):
                sync.check_distinct(object(), object())

    def test_missing_credentials_are_reported_without_password(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "SYNC_MASTER_HOST"):
                sync.Server.from_env("MASTER")

    def test_login_error_identifies_endpoint_and_redacts_password(self):
        server = sync.Server("db.example", 3306, "writer", "private-password", "replica")
        error = sync.pymysql.OperationalError(1045, "Access denied for user 'writer'@'client' (using password: YES) private-password\nextra")
        with patch.object(sync.Server, "connect", side_effect=error):
            with self.assertRaises(sync.pymysql.MySQLError):
                sync.connect_endpoint(server, "slave", 15)
        with self.assertLogs(sync.LOG, level="ERROR") as logs:
            sync.log_database_error(error, (server,), retry=False)
        text = logs.output[0]
        for expected in ("role=slave", "operation=连接/登录", "host=db.example", "user=writer",
                         "database=replica", "code=1045", "Access denied", "已停止执行"):
            self.assertIn(expected, text)
        self.assertNotIn(server.password, text)
        self.assertNotIn("\n", text)

    def test_query_errors_keep_endpoint_and_table_without_leaking_row_values(self):
        conn = Mock()
        conn._sync_context = dict(role="slave", host="db.example", port=3306,
                                  user="writer", database="replica")
        error = sync.pymysql.IntegrityError(1062, "Duplicate entry 'secret-bot-token' for key unique")
        conn.cursor.return_value.__enter__ = Mock(side_effect=error)
        conn.cursor.return_value.__exit__ = Mock()
        with self.assertRaises(sync.pymysql.MySQLError):
            sync.execute(conn, "INSERT INTO `bot` (`bot_token`) VALUES (%s)", ("secret-bot-token",))
        self.assertEqual(error.sync_context["table"], "bot")
        with self.assertLogs(sync.LOG, level="ERROR") as logs:
            sync.log_database_error(error, (), retry=True)
        self.assertIn("role=slave", logs.output[0])
        self.assertIn("table=bot", logs.output[0])
        self.assertIn("唯一键冲突", logs.output[0])
        self.assertNotIn("secret-bot-token", logs.output[0])

    def test_read_error_and_commit_error_have_endpoint_context(self):
        conn = Mock()
        conn._sync_context = dict(role="master")
        error = sync.pymysql.OperationalError(2013, "connection lost")
        conn.cursor.return_value.__enter__ = Mock(side_effect=error)
        conn.cursor.return_value.__exit__ = Mock()
        with self.assertRaises(sync.pymysql.MySQLError):
            sync.query(conn, "SELECT * FROM `video`")
        self.assertEqual(error.sync_context["role"], "master")
        self.assertEqual(error.sync_context["table"], "video")
        conn.commit.side_effect = sync.pymysql.OperationalError(2006, "server gone")
        conn.rollback.side_effect = sync.pymysql.OperationalError(2006, "rollback failed")
        with self.assertRaises(sync.pymysql.MySQLError) as caught:
            with sync.transaction(conn):
                pass
        self.assertEqual(caught.exception.sync_context["operation"], "事务提交/回滚")
        self.assertEqual(caught.exception.args[1], "server gone")

    def test_unique_conflict_cleanup_ignores_nullable_unique_keys(self):
        schema = sync.Schema("t", ("id", "name"), ("id",), ((("name", None),),), ())
        mirror = sync.Mirror(object(), object())
        with patch.object(sync, "execute") as execute:
            mirror.remove_unique_conflicts(schema, dict(id=1, name=None))
            execute.assert_not_called()
            mirror.remove_unique_conflicts(schema, dict(id=1, name="master"))
            self.assertIn("AND NOT (`id` = %s)", execute.call_args.args[1])
            self.assertEqual(execute.call_args.args[2], ("master", 1))


@unittest.skipUnless(os.getenv("SYNC_TEST_SOCKET"), "requires an isolated MySQL/MariaDB socket")
class SyncDatabaseTests(unittest.TestCase):
    """Only use a disposable server: SYNC_TEST_SOCKET explicitly selects it."""

    def setUp(self):
        self.master_db = "sync_test_master_" + uuid.uuid4().hex[:12]
        self.slave_db = "sync_test_slave_" + uuid.uuid4().hex[:12]
        self.admin = sync.pymysql.connect(unix_socket=os.environ["SYNC_TEST_SOCKET"],
                                          user="root", autocommit=True, cursorclass=sync.DictCursor)
        self.addCleanup(self.admin.close)
        for db in (self.master_db, self.slave_db):
            sync.execute(self.admin, f"CREATE DATABASE {sync.ident(db)} CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
            self.addCleanup(sync.execute, self.admin, f"DROP DATABASE {sync.ident(db)}")
        self.master, self.slave = [sync.pymysql.connect(
            unix_socket=os.environ["SYNC_TEST_SOCKET"], user="root", database=db,
            autocommit=True, cursorclass=sync.DictCursor, charset="utf8mb4"
        ) for db in (self.master_db, self.slave_db)]
        self.addCleanup(self.master.close)
        self.addCleanup(self.slave.close)
        for conn in (self.master, self.slave):
            sync.configure_session(conn, 1)
        for table in sync.TABLES:
            if table == "sora_content":
                columns = ("id BIGINT NOT NULL PRIMARY KEY, source_id VARCHAR(50) UNIQUE, "
                           "value TEXT, updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP")
            elif table == "sora_media":
                columns = ("id BIGINT NOT NULL PRIMARY KEY, content_id BIGINT, value TEXT, "
                           "FOREIGN KEY(content_id) REFERENCES sora_content(id) ON DELETE CASCADE")
            elif table == "file_extension":
                columns = "id BIGINT, bot VARCHAR(30), value TEXT, create_time DATETIME, PRIMARY KEY(id,bot)"
            elif table == "bot":
                columns = "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, value TEXT, check_timestamp BIGINT DEFAULT 0"
            else:
                columns = "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, value TEXT"
                if table in sync.TIME_COLUMNS:
                    columns += f", {sync.ident(sync.TIME_COLUMNS[table])} DATETIME"
            sync.execute(self.master, f"CREATE TABLE {sync.ident(table)} ({columns}) ENGINE=InnoDB")
        self.schemas = sync.load_schemas(self.master, self.slave, self.master_db, self.slave_db, True)
        sync.execute(self.master, "SET SESSION TRANSACTION READ ONLY")
        sync.execute(self.slave, "SET SESSION FOREIGN_KEY_CHECKS=0")
        self.mirror = sync.Mirror(self.master, self.slave, batch_size=2, pause=0, stop=threading.Event())

    def source_write(self, sql, params=()):
        # A separate business connection changes master; the sync connection stays read only.
        self.admin.select_db(self.master_db)
        sync.configure_session(self.admin, 1)
        return sync.execute(self.admin, sql, params)

    def assert_equal(self):
        for schema in self.schemas:
            if schema.name in sync.SCHEMA_ONLY:
                continue
            sql = f"SELECT * FROM {sync.ident(schema.name)} ORDER BY " + ",".join(map(sync.ident, schema.primary))
            self.assertEqual(sync.query(self.master, sql), sync.query(self.slave, sql), schema.name)

    def test_full_copy_updates_deletes_and_noop_second_sweep(self):
        for table in sync.TABLES:
            if table == "sora_content":
                self.source_write("INSERT INTO sora_content(id,source_id,value,updated) VALUES "
                                  "(1,'one','content','2020-01-01'),(2,'two','parent','2020-02-01')")
            elif table == "sora_media":
                self.source_write("INSERT INTO sora_media VALUES (1,1,'child'),(2,2,'child two')")
            elif table == "file_extension":
                self.source_write("INSERT INTO file_extension(id,bot,value) VALUES (1,'a','one'),(1,'b','two'),(2,'a','three')")
            else:
                self.source_write(f"INSERT INTO {sync.ident(table)} (id,value) VALUES "
                                  "(0,'zero'),(1,'one'),(2,'two'),(3,'three')")
        self.mirror.sweep(self.schemas)
        self.assert_equal()
        for schema in self.schemas:
            self.assertEqual(self.mirror.copy_changes(schema)[1], 0)
            self.assertEqual(self.mirror.delete_extras(schema), 0)
        sync.execute(self.slave, "UPDATE bot SET value='slave changed' WHERE id=1")
        sync.execute(self.slave, "INSERT INTO video (id,value) VALUES (99,'slave extra')")
        self.source_write("DELETE FROM photo WHERE id=2")
        self.source_write("UPDATE animation SET value='master changed' WHERE id=1")
        self.mirror.sweep(self.schemas)
        self.assert_equal()

    def test_unique_key_swaps_and_parent_conflicts_do_not_cascade(self):
        self.source_write("INSERT INTO sora_content VALUES (1,'one','master one','2020-01-01'),"
                          "(2,'two','master two','2020-01-01')")
        self.source_write("INSERT INTO sora_media VALUES (1,1,'child one'),(2,2,'child two')")
        self.mirror.sweep(self.schemas)
        sync.execute(self.slave, "UPDATE sora_content SET source_id='tmp' WHERE id=1")
        sync.execute(self.slave, "UPDATE sora_content SET source_id='one' WHERE id=2")
        sync.execute(self.slave, "UPDATE sora_content SET source_id='two' WHERE id=1")
        self.mirror.full = True
        self.mirror.sweep(self.schemas)
        self.assert_equal()

    def test_datetime_increments_include_boundary_and_null(self):
        self.source_write("INSERT INTO video(id,value,update_time) VALUES "
                          "(1,'old','2020-01-01'),(2,'boundary','2021-01-01'),"
                          "(3,'new','2022-01-01'),(4,'unknown',NULL)")
        sync.execute(self.slave, "INSERT INTO video(id,value,update_time) VALUES "
                     "(2,'stale boundary','2021-01-01')")
        schema = next(schema for schema in self.schemas if schema.name == "video")
        self.assertEqual(self.mirror.copy_changes(schema), (3, 3))
        self.assertEqual([row["id"] for row in sync.query(self.slave, "SELECT id FROM video ORDER BY id")], [2, 3, 4])
        self.mirror.full = True
        self.assertEqual(self.mirror.copy_changes(schema), (4, 1))
        self.assert_equal()

    def test_id_increment_and_schema_only_tasks(self):
        self.source_write("INSERT INTO sora_content VALUES "
                          "(1,'one','old','2020-01-01'),(2,'two','new','2020-01-01')")
        sync.execute(self.slave, "INSERT INTO sora_content VALUES (1,'one','slave old','2020-01-01')")
        self.source_write("INSERT INTO media_auto_send(id,value) VALUES (1,'master task')")
        sync.execute(self.slave, "INSERT INTO media_auto_send(id,value) VALUES (99,'local task')")
        self.mirror.sweep(self.schemas)
        self.assertEqual(sync.query(self.slave, "SELECT id,value FROM sora_content ORDER BY id"),
                         [dict(id=1, value="slave old"), dict(id=2, value="new")])
        self.mirror.full = True
        self.mirror.sweep(self.schemas)
        self.assert_equal()
        self.assertEqual(sync.query(self.slave, "SELECT id,value FROM media_auto_send"),
                         [dict(id=99, value="local task")])

    def test_task_table_is_created_without_create_missing_flag(self):
        sync.execute(self.slave, "DROP TABLE media_auto_send")
        with self.assertRaisesRegex(ValueError, "表缺失"):
            sync.load_schemas(self.master, self.slave, self.master_db, self.slave_db, check_only=True)
        sync.load_schemas(self.master, self.slave, self.master_db, self.slave_db)
        self.assertIsNotNone(sync.inspect_schema(self.slave, self.slave_db, "media_auto_send"))
        self.assertFalse(sync.query(self.slave, "SELECT * FROM media_auto_send"))
        # Task data stays local, but its structure now follows master too.
        sync.execute(self.slave, "ALTER TABLE media_auto_send ADD COLUMN local_flag INT")
        sync.load_schemas(self.master, self.slave, self.master_db, self.slave_db)
        self.assertNotIn("local_flag", sync.inspect_schema(self.slave, self.slave_db, "media_auto_send").columns)

    def test_structure_mismatch_is_rejected(self):
        sync.execute(self.slave, "ALTER TABLE bot ADD COLUMN unexpected INT")
        with self.assertRaisesRegex(ValueError, "结构"):
            sync.load_schemas(self.master, self.slave, self.master_db, self.slave_db, check_only=True)
        sync.load_schemas(self.master, self.slave, self.master_db, self.slave_db)
        self.assertNotIn("unexpected", sync.inspect_schema(self.slave, self.slave_db, "bot").columns)

    def test_startup_creates_missing_tables_without_flag(self):
        sync.execute(self.slave, "DROP TABLE photo")
        sync.load_schemas(self.master, self.slave, self.master_db, self.slave_db)
        self.assertIsNotNone(sync.inspect_schema(self.slave, self.slave_db, "photo"))

    def test_structure_sync_columns_indexes_defaults_order_and_foreign_keys(self):
        self.source_write("INSERT INTO sora_content VALUES (1,'one','content','2020-01-01')")
        self.source_write("INSERT INTO sora_media VALUES (1,1,'child')")
        self.mirror.sweep(self.schemas)
        sync.execute(self.slave, "ALTER TABLE sora_media DROP FOREIGN KEY sora_media_ibfk_1")
        sync.execute(self.slave, "ALTER TABLE sora_media ADD CONSTRAINT different_fk "
                     "FOREIGN KEY(content_id) REFERENCES sora_content(id)")
        sync.execute(self.slave, "ALTER TABLE video ADD COLUMN obsolete INT, "
                     "MODIFY COLUMN value TEXT COMMENT 'slave comment' FIRST, "
                     "ADD INDEX extra_idx (update_time)")
        self.source_write("ALTER TABLE video ADD COLUMN required_new INT DEFAULT 7 AFTER id, "
                          "ADD INDEX master_idx (update_time)")
        self.schemas = sync.load_schemas(self.master, self.slave, self.master_db, self.slave_db)
        source = sync.read_ddl(self.master, self.master_db, "video")
        target = sync.read_ddl(self.slave, self.slave_db, "video")
        self.assertEqual(list(source.columns.items()), list(target.columns.items()))
        self.assertEqual(source.keys, target.keys)
        self.assertEqual(sync.query(self.slave, "SELECT id,content_id,value FROM sora_media"),
                         [dict(id=1, content_id=1, value="child")])
        self.assertEqual(sync.read_ddl(self.master, self.master_db, "sora_media").keys,
                         sync.read_ddl(self.slave, self.slave_db, "sora_media").keys)

    def test_schema_alignment_is_noop_on_second_pass(self):
        with patch.object(sync, "execute", wraps=sync.execute) as execute:
            sync.align_structures(self.master, self.slave, self.master_db, self.slave_db)
        execute.assert_not_called()

    def test_bot_timestamp_boundary_older_rows_and_full_repair(self):
        self.source_write("INSERT INTO bot(id,value,check_timestamp) VALUES "
                          "(1,'old master',50),(2,'boundary master',100),"
                          "(3,'new master',200),(4,'missing historical',60)")
        sync.execute(self.slave, "INSERT INTO bot(id,value,check_timestamp) VALUES "
                     "(1,'old slave',100),(2,'boundary slave',100),(99,'extra',999)")
        schema = next(schema for schema in self.schemas if schema.name == "bot")
        self.assertEqual(self.mirror.copy_changes(schema), (2, 2))
        rows = sync.query(self.slave, "SELECT id,value FROM bot ORDER BY id")
        self.assertEqual(rows, [dict(id=1, value="old slave"), dict(id=2, value="boundary master"),
                                dict(id=3, value="new master"), dict(id=99, value="extra")])
        # Deletion checks are not restricted by timestamps.
        self.assertEqual(self.mirror.delete_extras(schema), 1)
        self.mirror.full = True
        self.assertEqual(self.mirror.copy_changes(schema), (4, 2))
        self.assert_equal()

    def test_master_connection_cannot_write(self):
        with self.assertRaises(sync.pymysql.MySQLError):
            sync.execute(self.master, "INSERT INTO bot(value) VALUES ('forbidden')")

    def test_check_mode_does_not_write_and_duplicate_worker_is_rejected(self):
        sync.check_distinct(self.master, self.slave)
        with self.assertRaises(ValueError):
            sync.check_distinct(self.master, self.master)
        acquired = sync.query(self.slave, "SELECT GET_LOCK('tgone_sync_table',0) AS acquired")[0]["acquired"]
        self.assertEqual(acquired, 1)
        acquired = sync.query(self.admin, "SELECT GET_LOCK('tgone_sync_table',0) AS acquired")[0]["acquired"]
        self.assertEqual(acquired, 0)


if __name__ == "__main__":
    unittest.main()
