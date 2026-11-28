from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from telethon.errors import FloodWaitError
from telethon.tl.functions.channels import CreateChannelRequest
from telethon.tl.functions.messages import ExportChatInviteRequest

from user_account_manager import UserAccountManager


class FakeGroupClient:
    def __init__(self):
        self.requests = []
        self.send_message = AsyncMock()

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, CreateChannelRequest):
            return SimpleNamespace(
                chats=[SimpleNamespace(id=12345, title=request.title)]
            )
        if isinstance(request, ExportChatInviteRequest):
            return SimpleNamespace(link="https://t.me/+test")
        raise AssertionError(f"unexpected request: {request!r}")


class CreateGroupTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_broadcast_channel(self):
        client = FakeGroupClient()

        result = await UserAccountManager().create_group(
            client,
            broadcast=True,
        )

        create_request = client.requests[0]
        self.assertIsInstance(create_request, CreateChannelRequest)
        self.assertTrue(create_request.broadcast)
        self.assertFalse(create_request.megagroup)
        self.assertEqual(create_request.title, "Channel (broadcast)")
        self.assertIn("id: -10012345", result)
        self.assertIn("invite: https://t.me/+test", result)
        self.assertEqual(client.send_message.await_count, 2)

    async def test_create_group_reports_flood_wait(self):
        client = AsyncMock(
            side_effect=FloodWaitError(request=None, capture=125)
        )

        result = await UserAccountManager().create_group(
            client,
            megagroup=True,
        )

        self.assertIn("retry after 125 seconds (2 minutes)", result)

    async def test_rejects_conflicting_group_types(self):
        with self.assertRaises(ValueError):
            await UserAccountManager().create_group(
                AsyncMock(),
                megagroup=True,
                broadcast=True,
            )


if __name__ == "__main__":
    unittest.main()
