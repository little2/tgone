import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock


class UserbotLoginTests(unittest.IsolatedAsyncioTestCase):
    def load_initializer(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text())
        function = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                        and n.name == "initialize_userbot")
        client = SimpleNamespace(
            start=AsyncMock(), is_user_authorized=AsyncMock(return_value=True),
            get_me=AsyncMock(return_value=SimpleNamespace(id=123, bot=False, username="test_user")),
            send_message=AsyncMock(), disconnect=AsyncMock(),
        )
        namespace = {
            "TARGET_GROUP_ID": 456, "TARGET_GROUP_ID_FROM_BOT": 0,
            "bot_client": object(), "lz_var_start_time": 0, "config": {},
            "send_control_message": AsyncMock(),
            "user_client": client, "PHONE_NUMBER": "test",
            "media_utils": SimpleNamespace(
                start_media_forward_worker=Mock(), set_bot_info=AsyncMock(),
                man_id=123, man_username="test_user", bot_id=456, bot_username="test_bot",
            ),
            "say_hello": AsyncMock(), "asyncio": SimpleNamespace(create_task=Mock()),
            "hourly_time_check_task": Mock(),
        }
        namespace["MediaUtils"] = Mock(return_value=namespace["media_utils"])
        exec(compile(ast.Module(body=[function], type_ignores=[]), "<userbot login>", "exec"), namespace)
        return namespace, client

    async def test_valid_user_login_completes_initialization(self):
        namespace, client = self.load_initializer()
        await namespace["initialize_userbot"]()
        client.is_user_authorized.assert_awaited_once()
        client.get_me.assert_awaited_once()
        namespace["media_utils"].set_bot_info.assert_awaited_once()
        self.assertEqual(namespace["TARGET_GROUP_ID_FROM_BOT"], 123)
        self.assertEqual(namespace["MediaUtils"].call_args.kwargs["target_group_id"], 456)
        self.assertEqual(namespace["MediaUtils"].call_args.kwargs["target_group_id_from_bot"], 123)
        client.disconnect.assert_not_awaited()

    async def test_failed_unauthorized_or_bot_login_stops_initialization(self):
        for scenario in ("start_failed", "unauthorized", "missing_user", "bot_account"):
            with self.subTest(scenario=scenario):
                namespace, client = self.load_initializer()
                if scenario == "start_failed":
                    client.start.side_effect = RuntimeError("invalid session")
                elif scenario == "unauthorized":
                    client.is_user_authorized.return_value = False
                elif scenario == "missing_user":
                    client.get_me.return_value = None
                else:
                    client.get_me.return_value = SimpleNamespace(bot=True)
                with self.assertRaises(RuntimeError):
                    await namespace["initialize_userbot"]()
                namespace["media_utils"].start_media_forward_worker.assert_not_called()
                namespace["say_hello"].assert_not_awaited()
                namespace["MediaUtils"].assert_not_called()
                client.disconnect.assert_awaited_once()

    def test_main_awaits_userbot_before_starting_listeners(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text())
        main = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "main")
        source = ast.unparse(main)
        self.assertLess(source.index("await initialize_userbot()"), source.index("if BOT_MODE =="))

    def test_targets_are_taken_from_live_accounts_and_filters_read_updated_bot_id(self):
        from aiogram import F
        tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text())
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module == "tgone_config":
                self.assertTrue({"TARGET_GROUP_ID", "TARGET_GROUP_ID_FROM_BOT"}.isdisjoint(
                    alias.name for alias in node.names))
        main = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "main")
        self.assertIn("TARGET_GROUP_ID = int(bot_info.id)", ast.unparse(main))
        namespace = {"TARGET_GROUP_ID": 0, "F": F}
        user_handler = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                            and n.name == "handle_user_group_media")
        event_constructor = user_handler.decorator_list[0].args[0]
        predicate = next(kw.value for kw in event_constructor.keywords if kw.arg == "func")
        user_filter = eval(compile(ast.Expression(predicate), "<user filter>", "eval"), namespace)
        bot_handler = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                           and n.name == "aiogram_handle_group_media")
        bot_filter = eval(compile(ast.Expression(bot_handler.decorator_list[0].args[0]),
                                 "<bot filter>", "eval"), namespace)
        self.assertFalse(user_filter(SimpleNamespace(chat_id=456)))
        namespace["TARGET_GROUP_ID"] = 456
        self.assertTrue(user_filter(SimpleNamespace(chat_id=456)))
        self.assertTrue(bot_filter.resolve(SimpleNamespace(chat=SimpleNamespace(id=456))))
        self.assertFalse(bot_filter.resolve(SimpleNamespace(chat=SimpleNamespace(id=999))))
