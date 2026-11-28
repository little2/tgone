from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from user_account_manager import UserAccountManager


class ForwardLatestGroupMessagesTests(unittest.IsolatedAsyncioTestCase):
    async def test_message_without_login_code_does_not_abort_processing(self):
        message = SimpleNamespace(id=1, text="ordinary message", date=None)
        client = SimpleNamespace(
            get_entity=AsyncMock(side_effect=["group", "target"]),
            get_messages=AsyncMock(return_value=[message]),
            send_message=AsyncMock(),
        )

        await UserAccountManager().forward_latest_group_messages(
            client,
            target_user_id=123,
            group_id=777000,
        )

        self.assertEqual(client.get_entity.await_count, 2)
        client.get_messages.assert_awaited_once_with("group", limit=5)
        client.send_message.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
