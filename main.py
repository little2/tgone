

import os
import ssl
from device_lists import WHITELIST, BLACKLIST
from aiogram.exceptions import TelegramUnauthorizedError
import aiohttp
import asyncio
import time
from dotenv import load_dotenv
from telethon.sessions import StringSession
from telethon import events
from account_request_gate import AccountTelegramClient as TelegramClient
from datetime import datetime
from html import escape
from app_timezone import APP_TIMEZONE
# Aiogram 相关
from aiogram import F, Bot, Dispatcher, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ContentType
from aiogram.filters import Command
from aiohttp import web
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
# Load environment configuration explicitly before application components.
from tgone_config import SWITCHBOT_TOKEN,CONTROL_CHAT_ID, CONTROL_TOPIC_ID,API_ID, API_HASH, BOT_TOKEN, SWITCHBOT_USERNAME, PHONE_NUMBER, BOT_NAME, BOT_MODE, WEBHOOK_HOST, WEBHOOK_PATH, SESSION_STRING, KEY_USER_PHONE, KEY_USER_ID, MYSQL_HOST, MYSQL_USER, MYSQL_PASSWORD, MYSQL_DB, MYSQL_DB_PORT, config
from utils import MediaUtils
from notification_service import NotificationService
from tgone_mysql import MySQLPool, is_mysql_connection_error
from human_bot_operator import HumanBotOperator
from telethon.tl.functions.contacts import AddContactRequest, ImportContactsRequest
from telethon.tl.types import InputPhoneContact
from telethon.tl.functions.account import GetAuthorizationsRequest, ResetAuthorizationRequest
from telethon.tl.types import Message

from telethon.errors.common import TypeNotFoundError
from telethon.errors import FloodWaitError, UsernameNotOccupiedError, UsernameInvalidError
import traceback




TGSOURCE_CHAT_ID = 777000               # Telegram 服务讯息

lz_var_start_time = time.time()
_client_reconnect_lock = asyncio.Lock()
LAST_TIME_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"last_run_time_{BOT_TOKEN[:10]}.txt")
MIN_EXEC_INTERVAL_SECONDS = 12 * 60 * 60
HOURLY_CHECK_INTERVAL_SECONDS = 60 * 60
DATABASE_KEEPALIVE_INTERVAL_SECONDS = 60 * 1

TARGET_GROUP_ID = 0  # Assigned from bot_client.get_me() during startup.
TARGET_GROUP_ID_FROM_BOT = 0  # Assigned after userbot login.
   



async def _fetch_and_consume(session: aiohttp.ClientSession, url: str):
    """
    并发读取网页内容：
    - 加一个时间戳参数，避免缓存
    - 真正把内容 read() 回来，让对方服务器感觉有人在看页面
    """
    try:
        params = {"t": int(datetime.now(APP_TIMEZONE).timestamp())}
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            content = await resp.read()  # 真实读取内容
            length = len(content)
            # print(f"🌐 keep-alive fetch => {url} status={resp.status} bytes={length}", flush=True)
    except asyncio.TimeoutError:
        print(f"⚠️ keep-alive fetch timeout => {url} (10s)", flush=True)
    except Exception as e:
        print(f"⚠️ keep-alive fetch failed => {url}: {type(e).__name__}: {e}", flush=True)



async def ping_keepalive_task():
    """
    每 4 分钟并发访问一轮 URL，读取完整内容。
    """
    ping_urls = [
        "https://tgone-da0b.onrender.com",
        "https://tgone-ah13.onrender.com",
        "https://tgone-qruy.onrender.com",
        "https://twork-vdoh.onrender.com",
        "https://lz-9bfp.onrender.com",
        "https://encbot-peach.onrender.com",
        "https://encbot-guider.onrender.com",
        "https://lz-pbtb.onrender.com",
        "https://encbot-1hha.onrender.com"
    ]

    timeout = aiohttp.ClientTimeout(total=10)
    headers = {
        # 用正常浏览器 UA，更像「真人访问」
        "User-Agent": "Mozilla/5.0 (keep-alive-bot) Chrome/120.0"
    }

    while True:
        try:
            async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                tasks = [
                    _fetch_and_consume(session, url)
                    for url in ping_urls
                ]
                # 并发执行所有请求
                results = await asyncio.gather(*tasks, return_exceptions=True)

                # 只在需要时检查异常（这里仅打印，有需求可加统计）
                for url, r in zip(ping_urls, results):
                    if isinstance(r, Exception):
                        print(f"⚠️ task error for {url}: {r}", flush=True)

        except Exception as outer:
            print(f"🔥 keep-alive loop outer error: {outer}", flush=True)

        # 间隔 50 秒
        try:
            if user_client.is_connected():
                await user_client.catch_up()
            else:
                print("⚠️ keepalive: user_client 当前未连接，跳过 catch_up", flush=True)
        except Exception as e:
            print(f"⚠️ keepalive catch_up 失败: {e}", flush=True)
        await asyncio.sleep(50)



async def keep_alive_ping():
    url = f"{WEBHOOK_HOST}{WEBHOOK_PATH}" if BOT_MODE == "webhook" else f"{WEBHOOK_HOST}/"
    while True:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    print(f"🌐 Keep-alive ping {url} status {resp.status}")
                    if user_client.is_connected():
                        await user_client.catch_up()
        except Exception as e:
            print(f"⚠️ Keep-alive ping failed: {e}")

        try:
            if user_client.is_connected():
                # print(f"[CATCH] 触发 catch_up()", flush=True)
                await user_client.catch_up()
                # print("[CATCH] catch_up() 执行完成。", flush=True)
            else:
                print("[CATCH] user_client 未连接，跳过 catch_up()", flush=True)
        except Exception as e:
            err = f"[CATCH] 执行 catch_up() 失败: {e!r}"
            print(err, flush=True)

        await asyncio.sleep(120)  # 每 5 分鐘 ping 一次


async def notify_mysql_error():
    """Report database failures even before the regular Telethon startup."""
    try:
        await notification_service.send_switchbot_message("❌ MySQL 错误")
    except Exception as exc:
        print(f"❌ MySQL 错误通知发送失败：{exc}", flush=True)


async def database_keepalive_task():
    """Run a lightweight query every hour to prevent idle database sleep."""
    while True:
        try:
            result = await MySQLPool.fetchone(
                "SELECT 1 AS keepalive",
                error_tag="database_keepalive",
            )
            if result is None:
                print("[WARN] database keep-alive returned no result", flush=True)
                await notify_mysql_error()
            else:
                print("[INFO] database keep-alive completed", flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            # MySQLPool handles reconnect attempts. Keep this task alive for the next interval.
            print(f"[WARN] database keep-alive failed: {type(e).__name__}: {e}", flush=True)
            if not is_mysql_connection_error(e):
                await notify_mysql_error()

        await asyncio.sleep(DATABASE_KEEPALIVE_INTERVAL_SECONDS)


async def _inspect_userbot_devices():
    target = await user_client.get_entity(KEY_USER_ID)
    auths = await user_client(GetAuthorizationsRequest())
    removed = failed = 0
    device_lines = []
    for session in auths.authorizations:
        detail = (f"id={session.hash}  device={session.device_model}  platform={session.platform}  "
                  f"ip={session.ip}  date={session.date_created.astimezone(APP_TIMEZONE)}")
        if session.hash == 0 or session.device_model in WHITELIST:
            status = "保留"
        else:
            try:
                await user_client.send_message(target, f"[TGONE] ❌ 新登入的可疑ID  {escape(detail)}", parse_mode="html")
                if not await user_client(ResetAuthorizationRequest(hash=session.hash)):
                    raise RuntimeError("Telegram 未确认终止会话")
                removed += 1
                status = "已终止"
            except Exception as exc:
                failed += 1
                status = "处理失败"
                print(f"⚠️ {session.hash}：{exc}", flush=True)
        print(f"[TIME-JOB] {status} {detail}", flush=True)
        if len(device_lines) < 10:
            model = (session.device_model or "未知设备")[:50]
            device_lines.append(f"• {escape(model)}（{status}）")

    total = len(auths.authorizations)
    if total > len(device_lines):
        device_lines.append(f"…另有 {total - len(device_lines)} 个会话")
    icon = "⚠️" if failed else "✅"
    summary = f"{icon} userbot 登录设备：共 {total} 个会话，已终止 {removed} 个，处理失败 {failed} 个"
    return "\n".join([summary, *device_lines])


async def run_time_print_job_if_due():
    now = datetime.now(APP_TIMEZONE)
    last_run_at = None

    if os.path.exists(LAST_TIME_FILE):
        try:
            with open(LAST_TIME_FILE, "r", encoding="utf-8") as f:
                raw = f.read().strip()
                if raw:
                    last_run_at = datetime.fromisoformat(raw)
                    if last_run_at.tzinfo is None:
                        # 兼容旧文件：未标注时区的时间按 UTC+08:00 解释。
                        last_run_at = last_run_at.replace(tzinfo=APP_TIMEZONE)
                    else:
                        last_run_at = last_run_at.astimezone(APP_TIMEZONE)
        except Exception:
            # 时间文件损坏时，视为未执行过，让任务继续执行。
            last_run_at = None

    if last_run_at is not None:
        if (now - last_run_at).total_seconds() < MIN_EXEC_INTERVAL_SECONDS:
            print(f"⏳ 每小时任务未到执行时间，已跳过。上次执行时间：{last_run_at.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)
            return

    # Telethon 尚未连线时直接跳过，避免出现 disconnected 异常。
    if not user_client.is_connected():
        print("⚠️ Telethon client 未连接，跳过每小时任务执行", flush=True)
        return

    print(f"[TIME-JOB] current time: {now.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    devices, bot_info = await asyncio.gather(
        _inspect_userbot_devices(), bot_client.get_me(), return_exceptions=True,
    )
    for result in (devices, bot_info):
        if isinstance(result, asyncio.CancelledError):
            raise result

    if isinstance(devices, Exception):
        print(f"⚠️ 登录设备检查失败：{devices}", flush=True)
        device_status = f"❌ userbot 登录设备检查失败（{type(devices).__name__}）"
    else:
        device_status = devices
        try:
            with open(LAST_TIME_FILE, "w", encoding="utf-8") as f:
                f.write(now.isoformat())
        except OSError as exc:
            print(f"⚠️ 写入时间文件失败: {exc}", flush=True)

    if isinstance(bot_info, TelegramUnauthorizedError):
        token_status = "❌ 本机 Bot token 错误或已失效"
    elif isinstance(bot_info, Exception):
        token_status = f"⚠️ 本机 Bot token 验证未完成（{type(bot_info).__name__}）"
    else:
        identity = f"@{escape(bot_info.username)}" if bot_info.username else f"ID {bot_info.id}"
        token_status = f"✅ 本机 Bot token 正常：{identity}"

    send_message_text = (
        f"[TGONE] {escape(BOT_NAME)} 定期检查（{now:%Y-%m-%d %H:%M %z}）\n"
        f"{device_status}\n{token_status}"
    )
    await notification_service.send_switchbot_message(send_message_text)


async def hourly_time_check_task():
    while True:
        try:
            await run_time_print_job_if_due()
        except Exception as e:
            print(f"⚠️ 每小时任务执行失败: {e}", flush=True)
        await asyncio.sleep(HOURLY_CHECK_INTERVAL_SECONDS)


async def ensure_client_connected(client: TelegramClient):
    """确保 Telethon 客户端已连接（并发安全）。"""
    async with _client_reconnect_lock:
        if client.is_connected():
            return
        print("[INFO] telethon disconnected, reconnecting...", flush=True)
        await client.connect()
        print("[INFO] telethon reconnected", flush=True)

async def on_startup():
    webhook_url = f"{WEBHOOK_HOST}{WEBHOOK_PATH}"
    print(f"🔗 設定 Telegram webhook 為：{webhook_url}")
    await bot_client.delete_webhook(drop_pending_updates=True)
    await bot_client.set_webhook(webhook_url)
    cold_start = False  # 启动完成

async def on_startup_poll():
   
    print(f"🔗 設定 Telegram webhook 為空")
    await bot_client.delete_webhook(drop_pending_updates=True)
    # await bot_client.set_webhook(None)
   

# ================= 7. 初始化 Telethon 客户端 =================

if SESSION_STRING:
    user_client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH, account_gate_config=config)
    print("【Telethon】使用 StringSession 登录。",flush=True)
else:
    exit("❌ 请在环境变量中设置 USER_SESSION_STRING 以使用 StringSession 登录。")


notification_service = NotificationService(
    user_client=user_client,
    ensure_client_connected=ensure_client_connected,
    switchbot_token=SWITCHBOT_TOKEN,
    control_chat_id=CONTROL_CHAT_ID,
    control_topic_id=CONTROL_TOPIC_ID,
    switchbot_username=SWITCHBOT_USERNAME,
    key_user_phone=KEY_USER_PHONE,
    key_user_id=KEY_USER_ID,
)

bot_client = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher()

media_utils = None  # Created after both account IDs are known.



async def join(invite_hash):
    from telethon.tl.functions.messages import ImportChatInviteRequest
    try:
        await user_client(ImportChatInviteRequest(invite_hash))
        print("已成功加入群组",flush=True)
    except Exception as e:
        if 'InviteRequestSentError' in str(e):
            print("加入请求已发送，等待审批",flush=True)
        else:
            print(f"失败-加入群组: {invite_hash} {e}", flush=True)



from telethon import events
from telethon.tl.types import InputPhoneContact
from telethon.tl.functions.contacts import ImportContactsRequest

from telethon.tl.types import InputPhoneContact, MessageMediaContact
from telethon.tl.functions.contacts import ImportContactsRequest

@user_client.on(
    events.NewMessage(
        incoming=True,
        func=lambda e: e.is_private and (
            getattr(e.message, "contact", None) is not None
            or isinstance(getattr(e.message, "media", None), MessageMediaContact)
        )
    )
)
async def on_contact_card(event):
    # 1) 兼容两种结构：message.contact / message.media(MessageMediaContact)
    c = getattr(event.message, "contact", None)
    if c is None and isinstance(getattr(event.message, "media", None), MessageMediaContact):
        c = event.message.media

    if c is None:
        # 理论上不该发生，但兜底避免崩溃
        return

    phone = getattr(c, "phone_number", None)
    if not phone:
        await event.reply("❌ 名片没有手机号，无法加入联系人")
        return

    first_name = getattr(c, "first_name", "") or "Unknown"
    last_name  = getattr(c, "last_name", "") or ""
    card_uid   = getattr(c, "user_id", None)  # 可能为 None

    contact = InputPhoneContact(
        client_id=card_uid or 0,
        phone=phone,
        first_name=first_name,
        last_name=last_name,
    )

    try:
        result = await user_client(ImportContactsRequest([contact]))
    except Exception as e:
        await event.reply(f"❌ 导入联系人失败：{type(e).__name__}: {e}")
        return

    imported_uid = result.imported[0].user_id if getattr(result, "imported", None) else None
    users = getattr(result, "users", None) or []

    if imported_uid:
        await event.reply(f"✅ 已加入联系人：user_id={imported_uid}")
    elif users:
        await event.reply(f"✅ 已处理名片（可能已存在联系人）：user_id={users[0].id}")
    else:
        await event.reply("⚠️ 已请求导入，但没有返回用户信息（可能隐私限制或已存在）")



# ================= H1. 私聊 Message 文字处理：人类账号 =================
# @user_client.on(events.NewMessage(incoming=True))
@user_client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private and not e.message.media))
async def handle_user_private_text(event):
    if media_utils is None:
        return
    text = event.raw_text.strip()
    parts = text.split(maxsplit=1)
    if text.startswith("/join"):
        invite_hash = parts[1]
        # 执行加入群组
        await join(invite_hash)
    elif text.startswith("/hello"):
        hello_param = parts[1]
        # 执行加入群组
        await event.reply(f"已处理 hello 指令：{hello_param}")

    elif text.startswith("/sync_bot"):
        await user_client.send_message(event.chat_id, "🔄 开始同步机器人状态，请稍候...")

        await sync_bot()
        await user_client.send_message(event.chat_id, "✅ 同步完成，请查看日志输出。")

            
    else:    
        await media_utils.handle_user_private_text(event)
    return


async def sync_bot():

    """
    先从 tgone 输入 /sync_bot 同步和 tg bot 的状态, 再到 lz 去同步 mysql / pg 的 bot 状态
    1.读取未标记 ban 的用户账号，以及有 token 的机器人。
    2.bot_id = user_id 时添加联系人；否则验证机器人并发送 /start。
    3.成功更新 work_status = 'used'，失败更新为 'ban'。
    """

    rows = await media_utils.fetch_bot_info_list()
    print(f"🔍 从数据库获取到 {len(rows)} 条机器人信息。", flush=True)
    for row in rows:
        bot_id = row['bot_id']
        bot_name = row['bot_name']
        print(f"验证机器人 {bot_name} (ID: {bot_id})...", flush=True)
        try:
            entity = await user_client.get_entity(bot_name)

            if int(bot_id) == int(row['user_id']):
                await user_client(AddContactRequest(
                    id=entity,
                    first_name=getattr(entity, "first_name", None) or bot_name,
                    last_name=getattr(entity, "last_name", None) or "",
                    phone="",
                ))
                print(f"✅ 已添加联系人：{bot_name} (ID: {bot_id})", flush=True)
                await media_utils.update_bot_status(bot_id, 'used')
                continue

            # 额外校验：解析成功不代表可用（可能被 Telegram ToS 封禁/限制）
            if not getattr(entity, "bot", False):
                raise RuntimeError("not_a_bot_entity")
            if getattr(entity, "deleted", False):
                raise RuntimeError("bot_deleted")
            if getattr(entity, "scam", False) or getattr(entity, "fake", False):
                raise RuntimeError("bot_flagged_scam_or_fake")
            if getattr(entity, "restriction_reason", None):
                raise RuntimeError(f"bot_restricted:{entity.restriction_reason}")

            # 主动探测一次可交互性，识别「This bot can't be displayed...」场景
            try:
                await user_client.send_message(bot_name, "/start")
            except FloodWaitError as fw:
                # FloodWait 不是封禁，保持 used，避免误杀
                wait_s = int(getattr(fw, "seconds", 0) or 0)
                print(f"⚠️ {bot_name} 探测触发 FloodWait({wait_s}s)，暂不判定为 ban", flush=True)
            except Exception as probe_err:
                probe_msg = str(probe_err)
                probe_low = probe_msg.lower()
                if (
                    "violated telegram's terms of service" in probe_low
                    or "can’t be displayed" in probe_low
                    or "can't be displayed" in probe_low
                ):
                    raise RuntimeError(f"tos_violation:{probe_msg}")
                raise RuntimeError(f"probe_failed:{probe_msg}")

            print(f"✅ 验证成功：{bot_name} 存在。", flush=True)
            await media_utils.update_bot_status(bot_id, 'used')
            
           
        except (UsernameNotOccupiedError, UsernameInvalidError) as e:
            print(f"🚫 {bot_name} 用户名不存在或格式无效，标记为 ban: {e}", flush=True)
            await media_utils.update_bot_status(bot_id, 'ban')
        except Exception as e:
            err_low = str(e).lower()
            if "nobody is using this username" in err_low or "username" in err_low and "unacceptable" in err_low:
                print(f"🚫 {bot_name} 用户名无效（解析失败），标记为 ban: {e}", flush=True)
            else:
                print(f"❌ 验证失败：{bot_name} 无效，错误: {e}", flush=True)
            await media_utils.update_bot_status(bot_id, 'ban')
        finally:
            await asyncio.sleep(1)  # 避免请求过快

    # sync_ret = await media_utils.sync_bot_mysql_to_pg()
    print(
       f"🔄 同步完成。请前往 LZ 面板检查机器人状态。{len(rows)} 个机器人已验证，详情请查看日志输出。"
    )
    


   


# async def handle_user_private_text(event):
#     await media_utils.handle_user_private_text(event)
#     return


# ——监听 777000 的新消息并即时复制——
import re
@user_client.on(events.NewMessage(chats=TGSOURCE_CHAT_ID, incoming=True))
async def handler(event: events.NewMessage.Event):
    msg: Message = event.message
    target = await user_client.get_entity(KEY_USER_ID)
    safe_text = escape(msg.text or "")
    print(f"捕获到 777000 新消息（id={msg.id}）{safe_text}",flush=True)
    
    match = re.search(r"\*{0,2}Login code:\*{0,2}\s*(\d+)", safe_text, re.IGNORECASE)

    if match:
        code = match.group(1)  # 86367
        print(f"捕获到 login code: {code}",flush=True)
        

        # 半角数字转全角数字
        fullwidth_code = code.translate(str.maketrans(
            "0123456789",
            "０１２３４５６７８９"
        ))
        await user_client.send_message(target, f"捕获到 code:（id={msg.id}）{fullwidth_code}",parse_mode='html') 
    else:
        await user_client.send_message(target, f"捕获到 777000 新消息（id={msg.id}）{safe_text}",parse_mode='html') 

        print("未找到 login code")

   

# ================= H2-1. 私聊 Media 媒体处理：人类账号 =================

@user_client.on(
    events.NewMessage(
        incoming=True,
        func=lambda e: e.is_private
        and e.message.media is not None
        and not getattr(e.message, "contact", None)
        and not isinstance(getattr(e.message, "media", None), MessageMediaContact)
    )
)
async def handle_user_private_media(event):
    if media_utils is None:
        return
    await media_utils.handle_user_private_media(event)
    return

# ================= H3-1. 群组媒体处理：人类账号 =================
@user_client.on(events.NewMessage(incoming=True, func=lambda e: TARGET_GROUP_ID != 0 and e.chat_id == TARGET_GROUP_ID))
async def handle_user_group_media(event):
    if media_utils is None:
        return
    await media_utils.handle_user_group_media(event)
    return

# ================= B1P. 私聊 Message 文字处理：Aiogram：BOT账号 =================
@dp.message(F.chat.type == "private", F.content_type.in_({ContentType.TEXT}))
async def aiogram_handle_private_text(message: types.Message):
    await media_utils.aiogram_handle_private_text(message)
    return

# ================= B2P. 私聊 Message 媒体处理：Aiogram：BOT账号 =================
@dp.message(F.chat.type == "private", F.content_type.in_({ContentType.PHOTO, ContentType.DOCUMENT, ContentType.VIDEO, ContentType.ANIMATION}))
async def aiogram_handle_private_media(message: types.Message):
    await media_utils.aiogram_handle_private_media(message)
    return

# ================= B3G. 群聊 Message 图片/文档/视频处理：Aiogram：BOT账号 =================
@dp.message(F.chat.id.func(lambda chat_id: TARGET_GROUP_ID != 0 and chat_id == TARGET_GROUP_ID), F.content_type.in_({ContentType.PHOTO, ContentType.DOCUMENT, ContentType.VIDEO, ContentType.ANIMATION}))
async def aiogram_handle_group_media(message: types.Message):
    await media_utils.aiogram_handle_group_media(message)
    return

@dp.callback_query(F.data.startswith("ca:"))
async def aiogram_handle_captcha_callback(callback_query: types.CallbackQuery):
    await HumanBotOperator.handle_captcha_callback(callback_query)
    return
   
async def initialize_userbot():
    global TARGET_GROUP_ID_FROM_BOT, media_utils
    try:
        await user_client.start(PHONE_NUMBER)
        if not await user_client.is_user_authorized():
            raise RuntimeError("userbot 尚未完成登录授权")
        me = await user_client.get_me()
        if me is None or me.bot:
            raise RuntimeError("userbot 必须登录有效的用户账号")
        TARGET_GROUP_ID_FROM_BOT = int(me.id)
        print(f"✅ userbot 登录成功：id={me.id}，username=@{me.username or ''}", flush=True)
    except Exception as exc:
        print(f"❌ userbot 登录失败，停止启动：{exc}", flush=True)
        await user_client.disconnect()
        raise
    media_utils = MediaUtils(
        bot_client, user_client, lz_var_start_time, config,
        target_group_id=TARGET_GROUP_ID,
        target_group_id_from_bot=TARGET_GROUP_ID_FROM_BOT,
        control_notifier=notification_service.send_switchbot_message,
    )
   
    asyncio.create_task(hourly_time_check_task())
    await notification_service.say_hello()

    await media_utils.set_bot_info()
    media_utils.start_media_forward_worker()
    print("\n", flush=True)
    print(f'🆔 你的用户名: {media_utils.man_username} / {media_utils.bot_username}', flush=True)
    print(f'🆔 你的ID (target_group_id_from_bot): {media_utils.man_id} / (target_group_id) {media_utils.bot_id}', flush=True)
    await user_client.send_message(media_utils.bot_username, '/start')
    print("\n\n ----------------\n🚀 TGONE 启动完成！\n----------------\n", flush=True)


async def run_telethon():
    await run_client_forever(user_client)

async def run_client_forever(client):
    while True:
        try:
            await ensure_client_connected(client)
            print("[INFO] starting telethon client", flush=True)
            await client.run_until_disconnected()
            print("[WARN] telethon disconnected, will retry", flush=True)
            await asyncio.sleep(2)
        except ConnectionError as e:
            print(f"[ERROR] telethon connection error: {e}", flush=True)
            traceback.print_exc()
            await asyncio.sleep(3)
        except TypeNotFoundError as e:
            print(f"[ERROR] Telethon TypeNotFoundError: {e}", flush=True)
            traceback.print_exc()
            await asyncio.sleep(3)
        except Exception as e:
            print(f"[ERROR] unexpected telethon crash: {e}", flush=True)
            traceback.print_exc()
            if "disconnected" in str(e).lower():
                try:
                    await ensure_client_connected(client)
                except Exception as reconnect_e:
                    print(f"[ERROR] reconnect failed: {reconnect_e}", flush=True)
            await asyncio.sleep(5)

async def run_aiogram_polling():
    print("【Aiogram】Bot（纯 Bot-API） 已启动，监听私聊＋群组媒体。", flush=True)
    await dp.start_polling(bot_client)   

# ================= 14. 启动两个客户端 =================
async def main():
    global TARGET_GROUP_ID
    mysql_ssl_enabled = os.getenv("MYSQL_SSL", "true").strip().lower()
    if mysql_ssl_enabled not in ("true", "false", "1", "0"):
        raise ValueError("MYSQL_SSL must be true, false, 1, or 0")
    mysql_ssl_context = None
    if mysql_ssl_enabled in ("true", "1"):
        mysql_ssl_context = ssl.create_default_context(cafile=os.getenv("MYSQL_SSL_CA") or None)
    MySQLPool.configure(
        host=MYSQL_HOST,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DB,
        port=MYSQL_DB_PORT,
        ssl_context=mysql_ssl_context,
        on_connection_error=notification_service.send_switchbot_message,
    )
    print("\n\n----------------\n🚀 TGONE 正在启动...\n----------------\n", flush=True)

    control_text = ""

    try:
        result = await MySQLPool.fetchone(
            "SELECT 1 AS connected, DATABASE() AS db_name",
            error_tag="startup_mysql_check",
        )
        if not result or result.get("connected") != 1:
            raise RuntimeError("MySQL 连接检查失败，停止启动")
        await MediaUtils.ensure_database_tables()
    except Exception as exc:
        if not is_mysql_connection_error(exc):
            await notify_mysql_error()
        raise
    print(f"✅ MySQL 连接成功，数据库：{result['db_name']}", flush=True)
    control_text += f"✅ MySQL 连接成功，数据库：{result['db_name']}\n"



    try:
        bot_info = await bot_client.get_me()
        TARGET_GROUP_ID = int(bot_info.id)
        print(f"Bot token 正常：@{bot_info.username}")

        control_text += f"✅ Bot token 正常：@{bot_info.username}\n"
    except TelegramUnauthorizedError:
        send_message_text = f"‼️ BOT_NAME={BOT_NAME} : Bot token 錯誤或已失效"
        print(send_message_text, flush=True)
        await notification_service.send_switchbot_message(send_message_text)
        await asyncio.sleep(3000)
        exit(1)
        
        
    except Exception as e:
        send_message_text = f"‼️ [line:707]BOT_NAME={BOT_NAME} : {e} "
        print(f"{send_message_text}", flush=True)
        await notification_service.send_switchbot_message(send_message_text)
        await asyncio.sleep(3000)
        exit(1)
        
    # 10.1 Telethon “人类账号” 登录
    await initialize_userbot()
    asyncio.create_task(media_utils.heartbeat())
    asyncio.create_task(ping_keepalive_task())
    asyncio.create_task(database_keepalive_task())

    
    
    if BOT_MODE == "webhook":
        asyncio.create_task(run_telethon())
        dp.startup.register(on_startup)
        print("🚀 啟動 Webhook 模式")


        control_text += f"✅ 啟動 Webhook 模式\n"
        await notification_service.send_switchbot_message(control_text)

        app = web.Application()
        app.router.add_get("/", media_utils.health)  # ✅ 健康检查路由

        SimpleRequestHandler(dispatcher=dp, bot=bot_client).register(app, path=WEBHOOK_PATH)
        setup_application(app, dp, bot=bot_client)

        asyncio.create_task(keep_alive_ping())
        
        # ✅ Render 环境用 PORT，否则本地用 8080
        port = int(os.environ.get("PORT", 8080))
        await web._run_app(app, host="0.0.0.0", port=port)
        
  

    else:
        dp.startup.register(on_startup_poll)
        print("🚀 啟動 Polling 模式")

        control_text += f"✅ 啟動 Polling 模式\n"
        t = asyncio.create_task(run_telethon())
        await notification_service.send_switchbot_message(control_text)
       
        await run_aiogram_polling()
        t.cancel()

if __name__ == "__main__":
    asyncio.run(main())
