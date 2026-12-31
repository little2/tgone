from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from notification_service import NotificationService, send_configured_switchbot_message


class NotificationServiceTests(unittest.IsolatedAsyncioTestCase):
    def make_service(self, token="test-token"):
        client = AsyncMock()
        client.get_entity.return_value = "key-user"
        client.get_me.return_value = SimpleNamespace(
            id=123, first_name="Test", last_name=None, phone=None,
        )
        return NotificationService(
            user_client=client, ensure_client_connected=AsyncMock(),
            switchbot_token=token, control_chat_id=-1001, control_topic_id=42,
            switchbot_username="switch_bot", key_user_phone="123", key_user_id=7,
        )

    async def test_switchbot_routes_to_topic_and_closes_session_even_on_failure(self):
        for fails in (False, True):
            with self.subTest(fails=fails):
                bot = SimpleNamespace(
                    send_message=AsyncMock(side_effect=RuntimeError("offline") if fails else None),
                    session=SimpleNamespace(close=AsyncMock()),
                )
                with patch("notification_service.Bot", return_value=bot) as factory:
                    await self.make_service().send_switchbot_message("hello")
                self.assertEqual(factory.call_args.kwargs["token"], "test-token")
                bot.send_message.assert_awaited_once_with(
                    chat_id=-1001, message_thread_id=42, text="hello", parse_mode="html",
                )
                bot.session.close.assert_awaited_once()

    async def test_missing_token_skips_switchbot(self):
        with patch("notification_service.Bot") as factory:
            await self.make_service(token="").send_switchbot_message("hello")
        factory.assert_not_called()

    async def test_configured_database_failure_reaches_switchbot(self):
        from tgone_mysql import DBOperationalError, MySQLPool

        class Pool(MySQLPool):
            _pool = None

        bot = AsyncMock()
        error = DBOperationalError(2003, "cannot connect")
        Pool.configure(host="localhost", database="test", user="test", password="",
                       on_connection_error=send_configured_switchbot_message)
        with (
            patch("tgone_mysql.aiomysql.create_pool", new=AsyncMock(side_effect=error)),
            patch.object(NotificationService, "for_switchbot", return_value=self.make_service()),
            patch("notification_service.Bot", return_value=bot),
            self.assertRaises(DBOperationalError) as caught,
        ):
            await Pool.fetchone("SELECT 1")
        self.assertIs(caught.exception, error)
        bot.send_message.assert_awaited_once()
        sent = bot.send_message.await_args.kwargs
        self.assertEqual((sent["chat_id"], sent["message_thread_id"]), (-1001, 42))
        self.assertIn("2003", sent["text"])

    async def test_switchbot_accepts_independent_destination_overrides(self):
        for overrides, expected_chat_id, expected_thread_id in (
            ({"chat_id": -1002}, -1002, 42),
            ({"message_thread_id": 99}, -1001, 99),
            ({"chat_id": -1002, "message_thread_id": 99}, -1002, 99),
        ):
            with self.subTest(overrides=overrides):
                bot = SimpleNamespace(
                    send_message=AsyncMock(),
                    session=SimpleNamespace(close=AsyncMock()),
                )
                with patch("notification_service.Bot", return_value=bot):
                    await self.make_service().send_switchbot_message("hello", **overrides)
                bot.send_message.assert_awaited_once_with(
                    chat_id=expected_chat_id, message_thread_id=expected_thread_id,
                    text="hello", parse_mode="html",
                )

    async def test_greeting_imports_contact_and_notifies_all_targets(self):
        service = self.make_service()
        await service.say_hello()
        client = service.user_client
        request = client.await_args.args[0]
        self.assertEqual(request.contacts[0].phone, "123")
        client.get_entity.assert_awaited_once_with(7)
        greeting = client.send_message.await_args_list[0].args[1]
        self.assertIn("<code>123</code>", greeting)
        self.assertEqual(client.send_message.await_count, 3)
        client.send_message.assert_any_await("key-user", greeting, parse_mode="html")
        client.send_message.assert_any_await(-1001, greeting, reply_to=42, parse_mode="html")
        client.send_message.assert_any_await("switch_bot", "/start", parse_mode="html")
        service.ensure_client_connected.assert_awaited_once_with(client)
