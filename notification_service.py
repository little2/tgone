"""Shared startup greetings and Telegram control notifications.

Dependencies are supplied by the caller; importing this module does not start clients.
"""

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from telethon.tl.functions.contacts import ImportContactsRequest
from telethon.tl.types import InputPhoneContact


class NotificationService:
    """发送启动问候、用户账号控制消息和独立 SwitchBot 通知。"""

    def __init__(
        self, *, user_client, ensure_client_connected, switchbot_token: str,
        control_chat_id: int, control_topic_id: int, switchbot_username: str,
        key_user_phone: str, key_user_id: int,
    ):
        self.user_client = user_client
        self.ensure_client_connected = ensure_client_connected
        self.switchbot_token = switchbot_token
        self.control_chat_id = control_chat_id
        self.control_topic_id = control_topic_id
        self.switchbot_username = switchbot_username
        self.key_user_phone = key_user_phone
        self.key_user_id = key_user_id

    @classmethod
    def for_switchbot(cls):
        from tgone_config import (
            CONTROL_CHAT_ID, CONTROL_TOPIC_ID, KEY_USER_ID, KEY_USER_PHONE,
            SWITCHBOT_TOKEN, SWITCHBOT_USERNAME,
        )
        return cls(
            user_client=None, ensure_client_connected=None,
            switchbot_token=SWITCHBOT_TOKEN, control_chat_id=CONTROL_CHAT_ID,
            control_topic_id=CONTROL_TOPIC_ID, switchbot_username=SWITCHBOT_USERNAME,
            key_user_phone=KEY_USER_PHONE, key_user_id=KEY_USER_ID,
        )

    async def send_switchbot_message(
        self,
        message_text: str,
        chat_id: int | str | None = None,
        message_thread_id: int | None = None,
    ):
        if self.switchbot_token:
            switchbot = Bot(
                token=self.switchbot_token,
                default=DefaultBotProperties(parse_mode=ParseMode.HTML)
            )
            try:
                await switchbot.send_message(
                    chat_id=self.control_chat_id if chat_id is None else chat_id,
                    message_thread_id=self.control_topic_id if message_thread_id is None else message_thread_id,
                    text=message_text,
                    parse_mode="html"
                )
            except Exception as exc:
                print(f"❌ Failed to send message: {exc}", flush=True)
            finally:
                await switchbot.session.close()
        else:
            print("❌ No SWITCHBOT_TOKEN found, skipping hello to X-Man bot.", flush=True)

    async def send_control_message(self, message_text: str):
        """Send a message to the configured control topic using the user account."""
        await self.ensure_client_connected(self.user_client)
        return await self.user_client.send_message(
            self.control_chat_id,
            message_text,
            reply_to=self.control_topic_id,
            parse_mode="html",
        )

    async def say_hello(self):
        """导入联系人并向联系人、控制话题和 SwitchBot 发送启动消息。"""
        contact = InputPhoneContact(
            client_id=0,
            phone=self.key_user_phone,
            first_name="KeyMan",
            last_name="",
        )
        await self.user_client(ImportContactsRequest([contact]))
        target = await self.user_client.get_entity(self.key_user_id)

        me = await self.user_client.get_me()
        send_message_text = f"✅ [TGONE] <code>{me.id}</code> - {me.first_name} {me.last_name or ''} {me.phone or ''}。我在执行TGONE任务！"

        await self.user_client.send_message(target, send_message_text, parse_mode="html")
        await self.send_control_message(send_message_text)

        try:
            await self.user_client.send_message(self.switchbot_username, "/start", parse_mode="html")
            print(f"✅ 已向 @{self.switchbot_username} 发送启动消息。", flush=True)
        except Exception as e:
            print(f"⚠️ 向 @{self.switchbot_username} 发送消息失败（可能未关联或未启动）：{e}", flush=True)


async def send_configured_switchbot_message(send_message_text: str):
    notification_service = NotificationService.for_switchbot()
    await notification_service.send_switchbot_message(send_message_text)
