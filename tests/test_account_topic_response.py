import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from user_account_manager import UserAccountManager


class AccountTopicResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_response_is_not_sent(self):
        client = SimpleNamespace(send_message=AsyncMock())

        sent = await UserAccountManager().send_account_topic_response(
            client,
            topic_id=123,
            response_state=None,
        )

        self.assertFalse(sent)
        client.send_message.assert_not_awaited()

    async def test_non_empty_response_is_sent_to_topic(self):
        client = SimpleNamespace(send_message=AsyncMock())

        sent = await UserAccountManager().send_account_topic_response(
            client,
            topic_id=123,
            response_state="  status text\n",
        )

        self.assertTrue(sent)
        client.send_message.assert_awaited_once_with(
            UserAccountManager.ACCOUNT_TOPIC_CHAT_ID,
            "status text",
            reply_to=123,
            parse_mode="html",
        )


if __name__ == "__main__":
    unittest.main()
