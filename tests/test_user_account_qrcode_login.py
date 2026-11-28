from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from telethon.errors import SessionPasswordNeededError

from user_account_manager import UserAccountManager


class QrCodeLoginTests(unittest.IsolatedAsyncioTestCase):
    def make_client(self, qr, user):
        return SimpleNamespace(
            is_user_authorized=AsyncMock(side_effect=[False, True]),
            qr_login=AsyncMock(return_value=qr),
            get_me=AsyncMock(return_value=user),
            sign_in=AsyncMock(return_value=user),
        )

    @patch("user_account_manager.qrcode.QRCode")
    async def test_qr_login_returns_current_user(self, qr_code_class):
        qr_code_class.return_value = Mock()
        qr = SimpleNamespace(
            url="tg://login?token=test",
            wait=AsyncMock(return_value=None),
            recreate=AsyncMock(),
        )
        user = SimpleNamespace(id=123)
        client = self.make_client(qr, user)

        result = await UserAccountManager().tg_qrcode_login(client, "secret")

        self.assertIs(result, user)
        client.get_me.assert_awaited_once()

    @patch("user_account_manager.qrcode.QRCode")
    async def test_qr_login_with_2fa_returns_current_user(self, qr_code_class):
        qr_code_class.return_value = Mock()
        qr = SimpleNamespace(
            url="tg://login?token=test",
            wait=AsyncMock(side_effect=SessionPasswordNeededError(request=None)),
            recreate=AsyncMock(),
        )
        user = SimpleNamespace(id=456)
        client = self.make_client(qr, user)

        result = await UserAccountManager().tg_qrcode_login(client, "secret")

        self.assertIs(result, user)
        client.sign_in.assert_awaited_once_with(password="secret")
        client.get_me.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
