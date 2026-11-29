import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch


class MySQLSchemaTests(unittest.IsolatedAsyncioTestCase):
    def load_initializer(self, execute, existing_tables=None):
        # Load only the schema method without importing configured Telegram clients.
        tree = ast.parse((Path(__file__).resolve().parents[1] / "utils.py").read_text())
        media_utils = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                           and node.name == "MediaUtils")
        method = next(node for node in media_utils.body if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "ensure_database_tables")
        namespace = {"MySQLPool": SimpleNamespace(
            execute=execute, fetchall=AsyncMock(return_value=existing_tables or []),
        )}
        exec(compile(ast.Module(body=[method], type_ignores=[]), "<mysql schema>", "exec"), namespace)
        return namespace["ensure_database_tables"]

    async def test_schema_contains_all_supplied_tables_indexes_and_auto_increment(self):
        execute = AsyncMock(return_value=True)
        await self.load_initializer(execute)()
        statements = {}
        for call in execute.await_args_list:
            sql = call.args[0]
            self.assertTrue(sql.strip().startswith("CREATE TABLE IF NOT EXISTS"))
            self.assertNotIn("ALTER TABLE", sql)
            self.assertNotIn("DROP TABLE", sql)
            self.assertEqual(call.kwargs, {"raise_on_error": True})
            statements[sql.split("`")[1]] = sql
        self.assertEqual(set(statements), {
            "animation", "bot", "document", "file_extension", "file_records",
            "photo", "sora_content", "video", "media_auto_send", "sora_media",
        })
        for table in ("file_extension", "file_records", "sora_content", "sora_media"):
            self.assertIn("`id` bigint(20) UNSIGNED NOT NULL AUTO_INCREMENT", statements[table])
            self.assertIn("PRIMARY KEY (`id`)", statements[table])
        for column in ("phone", "api_id", "api_hash", "topic_id", "api_url", "check_status"):
            self.assertIn(f"`{column}`", statements["bot"])
        self.assertIn("`bot_title` varchar(120)", statements["bot"])
        self.assertIn("FULLTEXT KEY `content_seg` (`content_seg`)", statements["sora_content"])
        self.assertIn("`entity_id` varchar(50)", statements["sora_content"])
        self.assertIn("UNIQUE KEY `uniq_file_uid` (`file_unique_id`,`bot_id`)", statements["file_records"])
        self.assertIn("`media_auto_send_id` int(14) UNSIGNED NOT NULL AUTO_INCREMENT", statements["media_auto_send"])
        self.assertIn("UNIQUE KEY `chat_id` (`chat_id`,`file_id`)", statements["media_auto_send"])
        self.assertIn("UNIQUE KEY `uniq_content_bot` (`content_id`,`source_bot_name`)", statements["sora_media"])
        self.assertIn("REFERENCES `sora_content` (`id`) ON DELETE CASCADE", statements["sora_media"])
        self.assertLess(list(statements).index("sora_content"), list(statements).index("sora_media"))

    async def test_failed_statement_stops_initialization(self):
        for failure in (RuntimeError("create denied"), False):
            with self.subTest(failure=failure):
                execute = AsyncMock(side_effect=failure) if isinstance(failure, Exception) else AsyncMock(return_value=False)
                with self.assertRaises(RuntimeError):
                    await self.load_initializer(execute)()
                self.assertEqual(execute.await_count, 1)

    async def test_existing_tables_are_silent_and_only_missing_tables_are_created(self):
        names = {"animation", "bot", "document", "file_extension", "file_records", "photo", "sora_content", "video", "media_auto_send", "sora_media"}
        execute = AsyncMock(return_value=True)
        with patch("builtins.print") as output:
            await self.load_initializer(execute, [{"table_name": name} for name in names])()
        execute.assert_not_awaited()
        output.assert_not_called()
        await self.load_initializer(execute, [{"table_name": name} for name in names - {"bot"}])()
        execute.assert_awaited_once()
        self.assertIn("CREATE TABLE IF NOT EXISTS `bot`", execute.await_args.args[0])

    def test_startup_initializes_tables_inside_mysql_error_handler(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text())
        main = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "main")
        check = next(node for node in main.body if isinstance(node, ast.Try))
        self.assertIn("await MediaUtils.ensure_database_tables()", ast.unparse(check))
        self.assertIn("await notify_mysql_error()", ast.unparse(check.handlers[0]))
