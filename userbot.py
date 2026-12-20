"""Telegram 使用者帳號管理程式入口。"""

import asyncio
from datetime import datetime, time, timedelta, timezone
from collections.abc import Awaitable, Callable

import errno
import os
from pathlib import Path
import random
from aiohttp import web
from dotenv import load_dotenv
from telethon.errors import PeerFloodError

from aiogram_bot_operator import AiogramBotOperator
from tgone_mysql import MySQLPool
from user_account_manager import UserAccountManager
from human_bot_operator import HumanBotOperator
from ai_bot import AIBot

from shared_config import SharedConfig  # noqa: E402
SharedConfig.load(True)

env_path = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=env_path)

API_ID = int(os.getenv("API_ID", 0))
API_HASH = os.getenv("API_HASH", "")
FETCH_MODE = os.getenv("FETCH_MODE", "")

BBT_GROUP_ID = int(os.getenv("BBT_GROUP_ID", 0))
BBT_THREAD_ID = int(os.getenv("BBT_THREAD_ID", 0))
BBT_TOKEN = os.getenv("BBT_TOKEN", "")


# ACTIVE_CHAT_ID = -1004430901330
ACTIVE_CHAT_ID = -1004335920222 #布吉岛

ACTIVE_CHAT_INVITATION = ""

async def catch_miwen():
    # Implement the catch functionality here
    pass


async def main_check_user() -> None:
    account_manager = UserAccountManager()
    config = account_manager.load_config()
    MySQLPool.configure(
        host=config.get("db_host", os.getenv("MYSQL_DB_HOST", "localhost")),
        user=config.get("db_user", os.getenv("MYSQL_DB_USER", "")),
        password=config.get("db_password", os.getenv("MYSQL_DB_PASSWORD", "")),
        database=config.get("db_name", os.getenv("MYSQL_DB_NAME", "")),
        port=int(config.get("db_port", os.getenv("MYSQL_DB_PORT", 3306))),
    )

    try:
        # await account_manager.check_all_userbot(config)

# +15482496405----https://jiema.didiapi.uk/getcode?id=95f9af85-0a39-4125-81a5-520af42b8827

        # await account_manager.rec_new_account(phone_number="+917348181085",pw2fa="488664",)
        # await account_manager.rec_new_account(phone_number="+19022637369",pw2fa="Qqqw1234")       
        # await account_manager.rec_new_account(phone_number="+12496307967",pw2fa="Qqqw1234",login_method="qrcode")
        # await account_manager.rec_new_account(phone_number="+12496307967",pw2fa="qq123456",)
        # await account_manager.rec_new_account(phone_number="+573112974752",pw2fa="aa1122",)
        await account_manager.rec_new_account(phone_number="+13434678822",pw2fa="didi",)
        # await account_manager.rec_new_account(phone_number="+573160959595",pw2fa="z4422404",)
        # await account_manager.check_phone("+254794902726")
        # await account_manager.check_phone("+254784812293")
        # await account_manager.check_phone("+6289512636260") 

    finally:
        await MySQLPool.close()





async def main_move(
    config: dict | None = None,
    *,
    configure_mysql: bool = True,
) -> None:
    print("正在启动 Telethon 用户账号流程...", flush=True)
    if config is None:
        account_manager = UserAccountManager()
        config = account_manager.load_config()
    if configure_mysql:
        configure_mysql_pool(config)
    try:
        session_rows = await MySQLPool.fetchall(
            "SELECT `bot_token` FROM `bot` "
            "WHERE check_group IN (1) ",
        
            error_tag="userbot.random_session_tokens",
        )
        
        if not session_rows:
            raise RuntimeError(
                "从数据库中获取到的 session_rows 为空"
            )
        if len(session_rows) < 1:
            raise RuntimeError(
                f"数据库中的 bot_token 数量不足：需要 1 个，实际只有 {len(session_rows)} 个"
            )
       

        session_set = {
            index: str(row["bot_token"]).strip()
            for index, row in enumerate(session_rows)
        }

        operator = {}
        operator_title = {}

        # 随机从 session_set 中选择，形成另外的子集合
        selected_sessions = random.sample(list(session_set.values()), len(session_set))

        for i, session in enumerate(selected_sessions):
            try:
                operator_length = len(operator)

                op = await HumanBotOperator.login_with_session(
                    session_string=session,
                    api_id=API_ID,
                    api_hash=API_HASH,
                    taobao_bot_username=config.get("taobao_bot_username"),
                )
                operator[(operator_length)] = op

                rank_chat_id = -1004403756652

                me = await op.client.get_me()
                display_name = (
                    getattr(me, "first_name", None)
                    or getattr(me, "username", None)
                    or f"ID:{getattr(me, 'id', i)}"
                )
                operator_title[(operator_length)] = display_name

                
            except Exception as e:
                print(f"Session {i} 处理失败: {e}", flush=True)

        
        t=0
        while True:  # Infinite loop, adjust the condition as needed
            t += 1
            for i, session in enumerate(operator):
                op = operator[i] 
              
                await op.simulate_ctrl_press()


                try:                  
                    op = operator[i]
                    await op.moving_message_range(chat=-1003940723216)  #大运河频道
                    
                    
                    
                except Exception as exc:
                    print(
                        f"第 {t} 轮、账号 {i} 获取列表发生错误，"
                        f"跳过本次并继续：{exc!r}",
                        flush=True,
                    )
                    continue


                sleep_time = random.randint(3, 7)
                print(f"==>Sleeping for {sleep_time} seconds before next operation.", flush=True)
                await asyncio.sleep(sleep_time)
        
        
     
    finally:
        print(f"✅ Completed", flush=True)
        for i, session in enumerate(operator):
            op = operator[i] 
            await op.disconnect()        
        print("所有操作已完成，正在断开连接...", flush=True)            
        await MySQLPool.close()
        return



async def main_operator(
    config: dict | None = None,
    *,
    configure_mysql: bool = True,
) -> None:
    print("正在启动 Telethon 用户账号流程...", flush=True)
    if config is None:
        account_manager = UserAccountManager()
        config = account_manager.load_config()
    if configure_mysql:
        configure_mysql_pool(config)
    try:
        session_row = await MySQLPool.fetchone(
            "SELECT `bot_token` FROM `bot` WHERE bot_id = 6479153616",
            error_tag="userbot.remove_members_session",
        )
        if not session_row or not session_row["bot_token"]:
            raise RuntimeError("找不到移除群成员所用账号的 StringSession")

        op = await HumanBotOperator.login_with_session(
            session_string=session_row["bot_token"],
            api_id=API_ID,
            api_hash=API_HASH,
            taobao_bot_username=config.get("taobao_bot_username"),
        )
        try:
            await op.remove_all_members(chat=-1004305146183)
        finally:
            await op.disconnect()
    finally:
        await MySQLPool.close()


async def main_auto_talk() -> None:
    if not Path(__file__).resolve().with_name("talk.py").is_file():
        return

    from talk import script

    account_manager = UserAccountManager()
    config = account_manager.load_config()
    MySQLPool.configure(
        host=config.get("db_host", os.getenv("MYSQL_DB_HOST", "localhost")),
        user=config.get("db_user", os.getenv("MYSQL_DB_USER", "")),
        password=config.get("db_password", os.getenv("MYSQL_DB_PASSWORD", "")),
        database=config.get("db_name", os.getenv("MYSQL_DB_NAME", "")),
        port=int(config.get("db_port", os.getenv("MYSQL_DB_PORT", 3306))),
    )

    # 此段内容来自 JSON；保留 JSON 的 null 写法并在 Python 中对应为 None。
    
    


    # script = {"version":"1.0","script":{"script_id":"first_love_chat_5","title":"初恋","start_at":"2026-09-15T02:20:00+08:00"},"participants":[{"actor_id":"a01","name":"林远","sender_type":"user","sender_id":"a01","language":"zh-CN"},{"actor_id":"a02","name":"周野","sender_type":"user","sender_id":"a02","language":"zh-CN"},{"actor_id":"a03","name":"陈默","sender_type":"user","sender_id":"a03","language":"zh-CN"},{"actor_id":"a04","name":"许嘉","sender_type":"user","sender_id":"a04","language":"zh-CN"},{"actor_id":"a05","name":"沈屿","sender_type":"user","sender_id":"a05","language":"zh-TW"}],"messages":[{"message_id":"m001","after_start":12,"actor_id":"a01","reply_to":null,"typing_duration":2,"content":{"text":"所以你们觉得初恋一定要算正式在一起吗","parse_mode":null}},{"message_id":"m002","after_start":78,"actor_id":"a03","reply_to":null,"typing_duration":2,"content":{"text":"不一定吧","parse_mode":null}},{"message_id":"m003","after_start":145,"actor_id":"a02","reply_to":"m001","typing_duration":4,"content":{"text":"我反而觉得暗恋很久但没在一起，也挺像初恋的","parse_mode":null}},{"message_id":"m004","after_start":213,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"嗯……这个定义有点难","parse_mode":null}},{"message_id":"m005","after_start":281,"actor_id":"a05","reply_to":null,"typing_duration":3,"content":{"text":"我以前一直以為初戀就是第一次真的很喜歡一個人","parse_mode":null}},{"message_id":"m006","after_start":350,"actor_id":"a01","reply_to":"m005","typing_duration":3,"content":{"text":"这个我同意","parse_mode":null}},{"message_id":"m007","after_start":420,"actor_id":"a02","reply_to":null,"typing_duration":2,"content":{"text":"而且第一次喜欢人的时候，自己通常特别傻","parse_mode":null}},{"message_id":"m008","after_start":488,"actor_id":"a04","reply_to":"m007","typing_duration":2,"content":{"text":"哈哈哈，确实","parse_mode":null}},{"message_id":"m009","after_start":557,"actor_id":"a03","reply_to":null,"typing_duration":4,"content":{"text":"我那时候连对方多回一个表情都能想半天","parse_mode":null}},{"message_id":"m010","after_start":625,"actor_id":"a05","reply_to":"m009","typing_duration":2,"content":{"text":"這種我懂 😂","parse_mode":null}},{"message_id":"m011","after_start":694,"actor_id":"a01","reply_to":null,"typing_duration":5,"content":{"text":"我第一次喜欢一个人的时候，最明显的感觉是突然很在意自己的形象","parse_mode":null}},{"message_id":"m012","after_start":763,"actor_id":"a04","reply_to":"m011","typing_duration":3,"content":{"text":"这个好真实","parse_mode":null}},{"message_id":"m013","after_start":832,"actor_id":"a02","reply_to":null,"typing_duration":3,"content":{"text":"以前上课前还会照一下镜子","parse_mode":null}},{"message_id":"m014","after_start":900,"actor_id":"a03","reply_to":"m013","typing_duration":2,"content":{"text":"你居然说出来了","parse_mode":null}},{"message_id":"m015","after_start":969,"actor_id":"a05","reply_to":null,"typing_duration":3,"content":{"text":"男生喜歡上別人的時候，好像真的會突然變得很注意細節","parse_mode":null}},{"message_id":"m016","after_start":1038,"actor_id":"a01","reply_to":"m015","typing_duration":3,"content":{"text":"比如？","parse_mode":null}},{"message_id":"m017","after_start":1107,"actor_id":"a05","reply_to":"m016","typing_duration":4,"content":{"text":"比如頭髮、衣服，還有講話的方式","parse_mode":null}},{"message_id":"m018","after_start":1176,"actor_id":"a02","reply_to":null,"typing_duration":2,"content":{"text":"突然开始会装酷","parse_mode":null}},{"message_id":"m019","after_start":1245,"actor_id":"a04","reply_to":"m018","typing_duration":3,"content":{"text":"然后其实心里慌得要死","parse_mode":null}},{"message_id":"m020","after_start":1314,"actor_id":"a03","reply_to":null,"typing_duration":2,"content":{"text":"哈哈","parse_mode":null}},{"message_id":"m021","after_start":1383,"actor_id":"a01","reply_to":null,"typing_duration":4,"content":{"text":"你们第一次心动的时候，会主动吗","parse_mode":null}},{"message_id":"m022","after_start":1452,"actor_id":"a02","reply_to":"m021","typing_duration":2,"content":{"text":"我不会","parse_mode":null}},{"message_id":"m023","after_start":1521,"actor_id":"a03","reply_to":"m021","typing_duration":3,"content":{"text":"看情况","parse_mode":null}},{"message_id":"m024","after_start":1590,"actor_id":"a04","reply_to":"m021","typing_duration":3,"content":{"text":"我应该会先观察很久","parse_mode":null}},{"message_id":"m025","after_start":1659,"actor_id":"a05","reply_to":"m021","typing_duration":4,"content":{"text":"我以前是那種很不敢主動的人","parse_mode":null}},{"message_id":"m026","after_start":1728,"actor_id":"a01","reply_to":"m025","typing_duration":2,"content":{"text":"以前？现在就敢了？","parse_mode":null}},{"message_id":"m027","after_start":1797,"actor_id":"a05","reply_to":"m026","typing_duration":3,"content":{"text":"現在也沒有多厲害啦","parse_mode":null}},{"message_id":"m028","after_start":1866,"actor_id":"a02","reply_to":null,"typing_duration":3,"content":{"text":"我觉得第一次喜欢人的时候，最怕的是被发现","parse_mode":null}},{"message_id":"m029","after_start":1935,"actor_id":"a03","reply_to":"m028","typing_duration":3,"content":{"text":"尤其怕朋友发现","parse_mode":null}},{"message_id":"m030","after_start":2004,"actor_id":"a04","reply_to":null,"typing_duration":2,"content":{"text":"对，自己都还没想明白呢","parse_mode":null}},{"message_id":"m031","after_start":2073,"actor_id":"a01","reply_to":null,"typing_duration":4,"content":{"text":"我当时甚至会故意绕路，就为了多走一会儿","parse_mode":null}},{"message_id":"m032","after_start":2142,"actor_id":"a02","reply_to":"m031","typing_duration":2,"content":{"text":"你这已经很明显了吧","parse_mode":null}},{"message_id":"m033","after_start":2211,"actor_id":"a03","reply_to":null,"typing_duration":2,"content":{"text":"哈哈哈哈","parse_mode":null}},{"message_id":"m034","after_start":2280,"actor_id":"a05","reply_to":"m031","typing_duration":4,"content":{"text":"這種偷偷找機會靠近的感覺，我覺得就是初戀最可愛的地方","parse_mode":null}},{"message_id":"m035","after_start":2349,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"可爱归可爱，真的很累","parse_mode":null}},{"message_id":"m036","after_start":2418,"actor_id":"a01","reply_to":"m035","typing_duration":3,"content":{"text":"每天都在猜对方到底什么意思","parse_mode":null}},{"message_id":"m037","after_start":2487,"actor_id":"a02","reply_to":null,"typing_duration":3,"content":{"text":"一个“晚安”都能脑补一整晚","parse_mode":null}},{"message_id":"m038","after_start":2556,"actor_id":"a03","reply_to":"m037","typing_duration":2,"content":{"text":"太真实了","parse_mode":null}},{"message_id":"m039","after_start":2625,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"我觉得初恋最容易记住的反而不是结果","parse_mode":null}},{"message_id":"m040","after_start":2694,"actor_id":"a05","reply_to":"m039","typing_duration":4,"content":{"text":"而是一些很小的事情，像是對方第一次叫你的名字","parse_mode":null}},{"message_id":"m041","after_start":2763,"actor_id":"a01","reply_to":"m040","typing_duration":3,"content":{"text":"对","parse_mode":null}},{"message_id":"m042","after_start":2832,"actor_id":"a02","reply_to":null,"typing_duration":3,"content":{"text":"还有第一次一起走回家的路","parse_mode":null}},{"message_id":"m043","after_start":2901,"actor_id":"a03","reply_to":"m042","typing_duration":2,"content":{"text":"这个我有点共鸣","parse_mode":null}},{"message_id":"m044","after_start":2970,"actor_id":"a04","reply_to":null,"typing_duration":4,"content":{"text":"那种路其实也没多特别，但就是会记得","parse_mode":null}},{"message_id":"m045","after_start":3039,"actor_id":"a05","reply_to":null,"typing_duration":3,"content":{"text":"沒錯","parse_mode":null}},{"message_id":"m046","after_start":3108,"actor_id":"a01","reply_to":null,"typing_duration":3,"content":{"text":"你们还记得初恋喜欢的人是什么类型吗","parse_mode":null}},{"message_id":"m047","after_start":3177,"actor_id":"a02","reply_to":"m046","typing_duration":3,"content":{"text":"记得，安静一点的","parse_mode":null}},{"message_id":"m048","after_start":3246,"actor_id":"a03","reply_to":"m046","typing_duration":3,"content":{"text":"我喜欢过一个特别爱笑的","parse_mode":null}},{"message_id":"m049","after_start":3315,"actor_id":"a04","reply_to":"m046","typing_duration":4,"content":{"text":"我以前喜欢的那个人很会照顾别人","parse_mode":null}},{"message_id":"m050","after_start":3384,"actor_id":"a05","reply_to":"m046","typing_duration":4,"content":{"text":"我比較容易被溫柔的人吸引","parse_mode":null}},{"message_id":"m051","after_start":3453,"actor_id":"a01","reply_to":"m050","typing_duration":2,"content":{"text":"温柔这个很难挡","parse_mode":null}},{"message_id":"m052","after_start":3522,"actor_id":"a03","reply_to":null,"typing_duration":3,"content":{"text":"但有时候就是喜欢上了，也说不清为什么","parse_mode":null}},{"message_id":"m053","after_start":3591,"actor_id":"a02","reply_to":"m052","typing_duration":2,"content":{"text":"对","parse_mode":null}},{"message_id":"m054","after_start":3660,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"可能就是某一天突然觉得，他跟别人不一样","parse_mode":null}},{"message_id":"m055","after_start":3729,"actor_id":"a05","reply_to":"m054","typing_duration":3,"content":{"text":"然後就完了","parse_mode":null}},{"message_id":"m056","after_start":3798,"actor_id":"a01","reply_to":"m055","typing_duration":2,"content":{"text":"哈哈，完了","parse_mode":null}},{"message_id":"m057","after_start":3867,"actor_id":"a02","reply_to":null,"typing_duration":3,"content":{"text":"我比较想知道，你们有人真的告白成功过吗","parse_mode":null}},{"message_id":"m058","after_start":3936,"actor_id":"a03","reply_to":"m057","typing_duration":2,"content":{"text":"有","parse_mode":null}},{"message_id":"m059","after_start":4005,"actor_id":"a04","reply_to":"m057","typing_duration":3,"content":{"text":"没有","parse_mode":null}},{"message_id":"m060","after_start":4074,"actor_id":"a05","reply_to":"m057","typing_duration":3,"content":{"text":"沒有成功過","parse_mode":null}},{"message_id":"m061","after_start":4143,"actor_id":"a01","reply_to":"m057","typing_duration":3,"content":{"text":"我也没有","parse_mode":null}},{"message_id":"m062","after_start":4212,"actor_id":"a02","reply_to":null,"typing_duration":3,"content":{"text":"那陈默你怎么成功的","parse_mode":null}},{"message_id":"m063","after_start":4281,"actor_id":"a03","reply_to":"m062","typing_duration":4,"content":{"text":"其实也没什么，就是有一天觉得再不说就会一直憋着","parse_mode":null}},{"message_id":"m064","after_start":4350,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"结果呢","parse_mode":null}},{"message_id":"m065","after_start":4419,"actor_id":"a03","reply_to":"m064","typing_duration":3,"content":{"text":"在一起了一阵子，后来还是分开了","parse_mode":null}},{"message_id":"m066","after_start":4488,"actor_id":"a05","reply_to":null,"typing_duration":4,"content":{"text":"那你現在還會想起他嗎","parse_mode":null}},{"message_id":"m067","after_start":4557,"actor_id":"a03","reply_to":"m066","typing_duration":3,"content":{"text":"偶尔吧，不难受，就是会想起","parse_mode":null}},{"message_id":"m068","after_start":4626,"actor_id":"a01","reply_to":"m067","typing_duration":2,"content":{"text":"感觉这才是放下了","parse_mode":null}},{"message_id":"m069","after_start":4695,"actor_id":"a02","reply_to":null,"typing_duration":3,"content":{"text":"不是完全忘掉才叫放下","parse_mode":null}},{"message_id":"m070","after_start":4764,"actor_id":"a04","reply_to":"m069","typing_duration":2,"content":{"text":"嗯","parse_mode":null}},{"message_id":"m071","after_start":4833,"actor_id":"a05","reply_to":null,"typing_duration":4,"content":{"text":"我覺得初戀比較像是一個很早出現的記號","parse_mode":null}},{"message_id":"m072","after_start":4902,"actor_id":"a01","reply_to":"m071","typing_duration":3,"content":{"text":"这个说法挺好","parse_mode":null}},{"message_id":"m073","after_start":4971,"actor_id":"a02","reply_to":null,"typing_duration":4,"content":{"text":"不过我现在回头看，会觉得以前的自己真的很容易紧张","parse_mode":null}},{"message_id":"m074","after_start":5040,"actor_id":"a03","reply_to":"m073","typing_duration":2,"content":{"text":"现在也一样吧","parse_mode":null}},{"message_id":"m075","after_start":5109,"actor_id":"a02","reply_to":"m074","typing_duration":2,"content":{"text":"……你别拆穿","parse_mode":null}},{"message_id":"m076","after_start":5178,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"哈哈哈哈","parse_mode":null}},{"message_id":"m077","after_start":5247,"actor_id":"a01","reply_to":null,"typing_duration":4,"content":{"text":"其实喜欢一个人的时候紧张也挺正常的","parse_mode":null}},{"message_id":"m078","after_start":5316,"actor_id":"a05","reply_to":"m077","typing_duration":3,"content":{"text":"而且越在意越容易裝得不在意","parse_mode":null}},{"message_id":"m079","after_start":5385,"actor_id":"a03","reply_to":"m078","typing_duration":3,"content":{"text":"这句话有点扎心","parse_mode":null}},{"message_id":"m080","after_start":5454,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"有时候还故意晚回消息","parse_mode":null}},{"message_id":"m081","after_start":5523,"actor_id":"a01","reply_to":"m080","typing_duration":3,"content":{"text":"然后盯着手机等对方回","parse_mode":null}},{"message_id":"m082","after_start":5592,"actor_id":"a02","reply_to":"m081","typing_duration":2,"content":{"text":"你们怎么都知道","parse_mode":null}},{"message_id":"m083","after_start":5661,"actor_id":"a05","reply_to":null,"typing_duration":3,"content":{"text":"因為大家都差不多啦","parse_mode":null}},{"message_id":"m084","after_start":5730,"actor_id":"a03","reply_to":null,"typing_duration":4,"content":{"text":"初恋这种东西，估计谁都逃不过一点笨拙","parse_mode":null}},{"message_id":"m085","after_start":5799,"actor_id":"a04","reply_to":"m084","typing_duration":2,"content":{"text":"同意","parse_mode":null}},{"message_id":"m086","after_start":5868,"actor_id":"a01","reply_to":null,"typing_duration":3,"content":{"text":"如果再来一次，你们会勇敢一点吗","parse_mode":null}},{"message_id":"m087","after_start":5937,"actor_id":"a02","reply_to":"m086","typing_duration":2,"content":{"text":"会","parse_mode":null}},{"message_id":"m088","after_start":6006,"actor_id":"a03","reply_to":"m086","typing_duration":3,"content":{"text":"会早点说吧","parse_mode":null}},{"message_id":"m089","after_start":6075,"actor_id":"a04","reply_to":"m086","typing_duration":3,"content":{"text":"我可能还是会犹豫","parse_mode":null}},{"message_id":"m090","after_start":6144,"actor_id":"a05","reply_to":"m086","typing_duration":4,"content":{"text":"我應該會多勇敢一點點","parse_mode":null}},{"message_id":"m091","after_start":6213,"actor_id":"a01","reply_to":"m090","typing_duration":3,"content":{"text":"一点点也很好","parse_mode":null}},{"message_id":"m092","after_start":6282,"actor_id":"a02","reply_to":null,"typing_duration":3,"content":{"text":"至少不会一直猜","parse_mode":null}},{"message_id":"m093","after_start":6351,"actor_id":"a03","reply_to":"m092","typing_duration":2,"content":{"text":"对","parse_mode":null}},{"message_id":"m094","after_start":6420,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"不过现在想想，那种小心翼翼也挺珍贵的","parse_mode":null}},{"message_id":"m095","after_start":6489,"actor_id":"a05","reply_to":"m094","typing_duration":3,"content":{"text":"嗯，因為那時候什麼都是第一次","parse_mode":null}},{"message_id":"m096","after_start":6558,"actor_id":"a01","reply_to":null,"typing_duration":4,"content":{"text":"第一次等消息，第一次因为一句话开心半天","parse_mode":null}},{"message_id":"m097","after_start":6627,"actor_id":"a02","reply_to":"m096","typing_duration":2,"content":{"text":"第一次失眠","parse_mode":null}},{"message_id":"m098","after_start":6696,"actor_id":"a03","reply_to":"m097","typing_duration":2,"content":{"text":"第一次发现自己原来这么在乎一个人","parse_mode":null}},{"message_id":"m099","after_start":6765,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"你们突然说得好认真","parse_mode":null}},{"message_id":"m100","after_start":6834,"actor_id":"a05","reply_to":"m099","typing_duration":2,"content":{"text":"剛好聊到這裡嘛","parse_mode":null}},{"message_id":"m101","after_start":6903,"actor_id":"a01","reply_to":null,"typing_duration":3,"content":{"text":"哈哈，差点以为在上情感课","parse_mode":null}},{"message_id":"m102","after_start":6972,"actor_id":"a02","reply_to":"m101","typing_duration":2,"content":{"text":"那我先下课","parse_mode":null}},{"message_id":"m103","after_start":7041,"actor_id":"a03","reply_to":"m102","typing_duration":2,"content":{"text":"老师不同意","parse_mode":null}},{"message_id":"m104","after_start":7110,"actor_id":"a04","reply_to":null,"typing_duration":2,"content":{"text":"哈哈哈","parse_mode":null}},{"message_id":"m105","after_start":7179,"actor_id":"a05","reply_to":null,"typing_duration":3,"content":{"text":"我覺得這群才剛認識，居然已經聊到初戀了","parse_mode":null}},{"message_id":"m106","after_start":7248,"actor_id":"a01","reply_to":"m105","typing_duration":3,"content":{"text":"陌生人反而比较好聊吧","parse_mode":null}},{"message_id":"m107","after_start":7317,"actor_id":"a02","reply_to":"m106","typing_duration":3,"content":{"text":"不用怕被熟人笑","parse_mode":null}},{"message_id":"m108","after_start":7386,"actor_id":"a03","reply_to":null,"typing_duration":3,"content":{"text":"确实","parse_mode":null}},{"message_id":"m109","after_start":7455,"actor_id":"a04","reply_to":null,"typing_duration":3,"content":{"text":"而且有些事说出来以后，好像也没那么不好意思了","parse_mode":null}},{"message_id":"m110","after_start":7524,"actor_id":"a05","reply_to":"m109","typing_duration":3,"content":{"text":"對","parse_mode":null}},{"message_id":"m111","after_start":7593,"actor_id":"a01","reply_to":null,"typing_duration":4,"content":{"text":"那最后一个问题，你们还会期待下一次初恋吗","parse_mode":null}},{"message_id":"m112","after_start":7662,"actor_id":"a02","reply_to":"m111","typing_duration":2,"content":{"text":"初恋不能有下一次吧","parse_mode":null}},{"message_id":"m113","after_start":7731,"actor_id":"a03","reply_to":"m112","typing_duration":3,"content":{"text":"他说的是下一次喜欢人啦","parse_mode":null}},{"message_id":"m114","after_start":7800,"actor_id":"a02","reply_to":"m113","typing_duration":2,"content":{"text":"哦哦","parse_mode":null}},{"message_id":"m115","after_start":7869,"actor_id":"a04","reply_to":"m111","typing_duration":3,"content":{"text":"会期待啊，不然呢","parse_mode":null}},{"message_id":"m116","after_start":7938,"actor_id":"a05","reply_to":"m111","typing_duration":3,"content":{"text":"會吧，還是希望遇到一個讓自己很想靠近的人","parse_mode":null}},{"message_id":"m117","after_start":8007,"actor_id":"a01","reply_to":"m116","typing_duration":3,"content":{"text":"这个答案不错","parse_mode":null}},{"message_id":"m118","after_start":8076,"actor_id":"a03","reply_to":null,"typing_duration":3,"content":{"text":"我觉得不用急","parse_mode":null}},{"message_id":"m119","after_start":8145,"actor_id":"a04","reply_to":"m118","typing_duration":2,"content":{"text":"对，慢慢来","parse_mode":null}},{"message_id":"m120","after_start":8214,"actor_id":"a05","reply_to":null,"typing_duration":3,"content":{"text":"慢慢來也很好","parse_mode":null}},{"message_id":"m121","after_start":8283,"actor_id":"a01","reply_to":null,"typing_duration":3,"content":{"text":"行，那今天这堂课真的下课了","parse_mode":null}},{"message_id":"m122","after_start":8352,"actor_id":"a02","reply_to":"m121","typing_duration":2,"content":{"text":"散会","parse_mode":null}},{"message_id":"m123","after_start":8421,"actor_id":"a03","reply_to":null,"typing_duration":2,"content":{"text":"哈哈","parse_mode":null}},{"message_id":"m124","after_start":8490,"actor_id":"a04","reply_to":null,"typing_duration":2,"content":{"text":"晚点见","parse_mode":null}},{"message_id":"m125","after_start":8559,"actor_id":"a05","reply_to":null,"typing_duration":2,"content":{"text":"晚點聊","parse_mode":null}}]}
    script["version"] = "1.0"
    script.pop("chat", None)


    

    participants = script["participants"]
    actor_ids = [str(participant["actor_id"]) for participant in participants]
    placeholders = ", ".join("%s" for _ in actor_ids)
    session_rows = await MySQLPool.fetchall(
        "SELECT `bot_id`, `bot_token` FROM `bot` "
        f"WHERE check_group>=1 AND `bot_id` IN ({placeholders}) "
        "AND `bot_token` IS NOT NULL AND `bot_token` != ''",
        tuple(int(actor_id) if actor_id.isdigit() else actor_id for actor_id in actor_ids),
        error_tag="userbot.script_session_tokens_by_actor",
    )
    sessions_by_bot_id = {
        str(row["bot_id"]): str(row["bot_token"]).strip()
        for row in session_rows
    }
    missing_actor_ids = [
        actor_id for actor_id in actor_ids if actor_id not in sessions_by_bot_id
    ]
    if missing_actor_ids:
        raise RuntimeError(
            "bot 表中找不到这些 actor_id 对应的可用 bot_id/StringSession："
            + ", ".join(missing_actor_ids)
        )

    account_configs = {
        str(participant["sender_id"]): {
            "api_id": int(os.environ["API_ID"]),
            "api_hash": os.environ["API_HASH"],
            "session_string": sessions_by_bot_id[str(participant["actor_id"])],
        }
        for participant in participants
    }

    chat_id_value = os.getenv("CHAT_ID", "ACTIVE_CHAT_ID").strip()
    chat_id: int | str = (
        int(chat_id_value)
        if chat_id_value.lstrip("-").isdigit()
        else chat_id_value
    )
    message_thread_id=0
    # chat_id = -1004303617422
    # chat_id = -1001804924332    #测试群
    # chat_id = -1003975062729    #桃花林 
    # chat_id = -1004409893549    #桃花林 
    # message_thread_id=28452

    # chat_id = -1004430901330    #测试



    chat_invite_link = (
        os.getenv("CHAT_INVITE_LINK", "https://t.me/BJDADJB").strip()
        or None
    )
    # chat_invite_link = "https://t.me/+gXjWFqJTl-g0ZThk"
   
    # chat_id: int | str = os.environ["CHAT_ID"].strip()
    # if chat_id.lstrip("-").isdigit():
    #     chat_id = int(chat_id)

    try:
        result = await HumanBotOperator.run_chat_script(
            script_json=script,
            chat_id=chat_id,
            message_thread_id=message_thread_id,
            account_configs=account_configs,
            chat_invite_link=chat_invite_link,
            fast_mode=False,
        )
        print(f"聊天脚本执行结果：{result}", flush=True)
    finally:
        await MySQLPool.close()

async def _initialize_bbt_operator() -> HumanBotOperator | None:
    """按配置登录 BBT Bot，并在所有 HumanBotOperator 实例间共享。"""
    await HumanBotOperator.set_bbt_bot(None)
    if not BBT_TOKEN:
        print("BBT_TOKEN 未配置，跳过 BBT_OPERATOR 初始化。", flush=True)
        return None

    print("BBT_TOKEN 已配置，正在初始化 BBT_OPERATOR。", flush=True)
    bbt_operator = await HumanBotOperator.login_with_bot_token(
        bot_token=BBT_TOKEN,
        api_id=API_ID,
        api_hash=API_HASH,
    )
    await HumanBotOperator.set_bbt_bot(bbt_operator)
    print("BBT_OPERATOR 初始化完成。", flush=True)
    return bbt_operator


async def run_telethon_bot(
    config: dict | None = None,
    *,
    configure_mysql: bool = True,
) -> None:
    print("正在启动 Telethon 用户账号流程...", flush=True)
    account_manager = UserAccountManager()
    if config is None:
        
        config = account_manager.load_config()
    if configure_mysql:
        configure_mysql_pool(config)
    operator: dict[int, HumanBotOperator] = {}
    bbt_operator = None
    sleep_time = 60  # 默认休眠时间为 60 秒
    
    try:
        bbt_operator = await _initialize_bbt_operator()

        if FETCH_MODE == "render":
            session_rows = await MySQLPool.fetchall(
                "SELECT `bot_id`,`bot_token` FROM `bot` "
                "WHERE check_group IN (21) ",
                error_tag="userbot.random_session_tokens",
            )
        elif FETCH_MODE == "gridztd":
            session_rows = await MySQLPool.fetchall(
                "SELECT `bot_id`,`bot_token` FROM `bot` "
                "WHERE check_group IN (22) ",
                error_tag="userbot.random_session_tokens",
            )
        elif FETCH_MODE == "park":
            session_rows = await MySQLPool.fetchall(
                "SELECT `bot_id`,`bot_token` FROM `bot` "
                "WHERE check_group IN (23) ",
                error_tag="userbot.random_session_tokens",
            )  
        elif FETCH_MODE == "test":
            session_rows = await MySQLPool.fetchall(
                "SELECT `bot_id`,`bot_token` FROM `bot` "
                "WHERE check_group IN (19) ",
                error_tag="userbot.random_session_tokens",
            )    
        elif FETCH_MODE == "patrol":

            bots = await MySQLPool.fetchall(
                "SELECT * "
                "FROM `bot` "
                "WHERE bot_id = user_id "
                "AND bot_token IS NOT NULL "
                "AND work_status IN ('used', 'free') "
                "AND check_timestamp <= UNIX_TIMESTAMP() - 39600 "
                # "AND check_timestamp <= UNIX_TIMESTAMP() - 600 "
                "AND check_group IN (0, 1, 2, 15, 23) "
                # "AND check_group IN (19) "
                "ORDER BY check_timestamp ASC",
                error_tag="userbot.random_session_tokens",
            )

           
            if not bots:
                print("bot 資料表沒有任何資料",flush=True)
                return

            for bot in bots:
                print("\n\n" + "=" * 50 + "\n\n", flush=True)


                if bot['check_group'] != 19:
                    await account_manager.check_userbot(bot)
                    await asyncio.sleep(5)  # 避免過於頻繁的請求

               
                
                op = None
                try:
                    op = await HumanBotOperator.login_with_session(
                        session_string=bot["bot_token"],
                        api_id=API_ID,
                        api_hash=API_HASH,
                    )

                    tasks = []
                    if bot['check_group'] == 2 or bot['check_group'] == 18:
                        tasks.append(AIBot.gaoren1231212_bot)
                        tasks.append(AIBot.myai_01_bot)
                    tasks.extend([                        
                        AIBot.onyx_kfuhflrbot,
                        AIBot.cyberfreeplay001bot,
                        AIBot.QQCC_123_bot,
                        AIBot.huyaback_bot,
                        AIBot.linglongai_10bot,
                        AIBot.ShuoWen_bot,
                        AIBot.ftcyy04bot,
                        AIBot.xhgsgk_bot,
                        AIBot.dkeiwfBot,
                        AIBot.HuyaAgent5bot,
                        AIBot.LiteAI_ai,
                    ])

                    for task in tasks:
                        try:
                            print(f"\n\n👉 开始执行 {task.__name__}",flush=True)
                            await task(op)
                        except Exception as e:
                            print(f"❌{task.__name__} Failed: {e}", flush=True)
                    



                except Exception as exc:
                    print(f"登录失败: {exc}", flush=True)
                finally:
                    if op is not None:
                        await op.disconnect()
                    '''
                    设定 1 分钟后再次执行 main()
                    '''  
            return
        else:
            session_rows = await MySQLPool.fetchall(
                "SELECT `bot_id`,`bot_token` FROM `bot` "
                "WHERE check_group IN (99) ",
                error_tag="userbot.random_session_tokens",
            )

        if not session_rows:
            raise RuntimeError(
                f"从数据库中获取到的 session_rows 为空, FETCH_MODE={FETCH_MODE}"
            )
        if len(session_rows) < 1:
            raise RuntimeError(
                f"数据库中的 bot_token 数量不足：需要 1 个，实际只有 {len(session_rows)} 个"
            )

        session_set = {
            index: str(row["bot_token"]).strip()
            for index, row in enumerate(session_rows)
        }

        bot_id_set = {
            index: str(row["bot_id"]).strip()
            for index, row in enumerate(session_rows)
        }

        operator_title = {}
        operator_bot_id = {}
        operator_last_message_time = {}
        operator_check_message_time = {}
        operator_peer_flood_until = {}
        operator_count = 0
        global_last_message_time = datetime.now(timezone.utc)
       

        # 打印 bot_id_set
       

        # 随机从 session_set 中选择，形成另外的子集合
        selected_sessions = random.sample(list(session_set.values()), len(session_set))

        for i, session in enumerate(selected_sessions):
            try:
                operator_length = len(operator)

                op = await HumanBotOperator.login_with_session(
                    session_string=session,
                    api_id=API_ID,
                    api_hash=API_HASH,
                    taobao_bot_username=config.get("taobao_bot_username"),
                )
                operator[(operator_length)] = op

                me = await op.client.get_me()
                display_name = (
                    getattr(me, "first_name", None)
                    or getattr(me, "username", None)
                    or f"ID:{getattr(me, 'id', i)}"
                )
                operator_title[(operator_length)] = display_name
                operator_bot_id[(operator_length)] = int(me.id)

               
                #将 operator_opp 添加到 operator 字典中
                # operator[i] = operator_opp
                # await op.join_chat("https://t.me/+gXjWFqJTl-g0ZThk")    #测试
                # await op.join_chat("https://t.me/+_Pz9_6udznFlMDhi") #玉树花            
                # await op.client.send_message("@ztFreeJJBOT", "/start")         
                # await op.join_chat("+mhqJ-3C93F0zODEx") #桃花林 
                # await op.join_chat("+QEtmtaI-amU5NDRh") #桃花源


                if FETCH_MODE in ("render", "gridztd" , "park" ):
                    try:
                        # await op.update_profile(random_name=True)
                    
                        await op.join_chat("https://t.me/BJDDJB") 
                        print(f"Joined chat https://t.me/BJDDJB for operator {operator_length}",flush=True)
                        await asyncio.sleep(3)
                        
                        await op.join_chat("https://t.me/+i5S7P-Dol4dhNzA5")  #加入布吉岛主 
                        print(f"Joined chat https://t.me/+i5S7P-Dol4dhNzA5 for operator {operator_length}",flush=True)

                        await asyncio.sleep(3)
                        await op.join_chat("https://t.me/+iHyXV6FFCQAxN2Ix")  #加入布吉岛
                        print(f"Joined chat https://t.me/+iHyXV6FFCQAxN2Ix for operator {operator_length}",flush=True)
                    except Exception as e:
                        print(f"Failed to join chat or send message: {e}", flush=True)
    
                    try:
                        # 首頁    /start
                        start_result = await op.capture_bot_messages(f"@{HumanBotOperator.BJD_CODE_BOT_NAME}", "/start")
                        if start_result:
                            receive_text = start_result[-1].text if start_result else ""
                            if "天内无群聊发言" in receive_text:
                                print("‼️ 收到天内无群聊发言的提示，继续下一步。", flush=True)
                                await op.send_random_message(chat_id=[ACTIVE_CHAT_ID])
                            else:
                                print(f"receive_text={receive_text}", flush=True)
                        else:
                            print("未收到任何消息", flush=True)
                            await op.send_random_message(chat_id=[ACTIVE_CHAT_ID])


                        result2 = await op.capture_bot_messages(f"@{HumanBotOperator.BJD_CODE_BOT_NAME}", "/lang")
                        board_id = result2[-1].id
                        target_bot = await op._resolve_input_entity(f"@{HumanBotOperator.BJD_CODE_BOT_NAME}")
                    
                        result_most_recent = await op.capture_bot_messages(
                            target_bot, click_button_title="简体", message_id=board_id
                        )
                        print(result_most_recent,flush=True)

                        
                        start_result2 = await op.capture_bot_messages(f"@{HumanBotOperator.BJD_CODE_BOT_NAME}", "/me")
                        if start_result2:
                            receive_text = start_result2[-1].text if start_result2 else ""
                            await op.client.send_message(SharedConfig.get("key_man_id"), receive_text)
                            print(f"Received text from bot: {receive_text}\n\n", flush=True)

                    except Exception as e:
                        print(f"Failed to join chat: {e}", flush=True)
                    finally:
                        sleep_time = random.randint(5, 13)
                        print(f"==>Sleeping for {sleep_time} .", flush=True)
                        await asyncio.sleep(sleep_time)
                    
                       
                


                
                # await op.join_chat("+Y-FYbcmvdWgxMDJh") #新桃花林 
                # await op.join_chat("https://t.me/+PmSBya7t51JmOTNh") #unbrella
                # await op.join_chat("https://t.me/+LmR0F1WpnFQ0Y2Ix")  #测试群
                # await op.join_chat("https://t.me/+vxOstW9jyzQ2YjA1")  #测试群
                
                # await op.send_random_message(chat_id=[-1001804924332])
                # await op.routine_insert()
                # sleep_time = random.randint(3, 7)
                # print(f"==>Sleeping for {sleep_time} seconds before next operation.", flush=True)
                # await asyncio.sleep(sleep_time)

            except Exception as e:
                print(f"Session {i} 处理失败: {e}", flush=True)
        
        t=0
        operator_count = len(operator)
        while True:  # Infinite loop, adjust the condition as needed
            t += 1
            for i in operator:
                op = operator[i]

                try:
                    display_name = operator_title[i]
                except Exception as exc:
                    print(
                        f"{exc!r}",
                        flush=True,
                    )

          
                # await op.send_first_video_to_bot(source_chat=7613284106,target_bot="@di5k7bot",search_limit=5000)

                now = datetime.now(timezone.utc)
                app_now = now.astimezone(HumanBotOperator.DEFAULT_TIMEZONE)
                current_time = app_now.time()

                peer_flood_until = operator_peer_flood_until.get(i)
                if peer_flood_until is not None and now < peer_flood_until:
                    remaining_seconds = int(
                        (peer_flood_until - now).total_seconds()
                    )
                    print(
                        f"账号 {i} 仍在 PeerFlood 冷却期，剩余约 "
                        f"{remaining_seconds // 60 + 1} 分钟，跳过本轮。",
                        flush=True,
                    )
                    
                    continue

                try:
                    # 模拟按 Ctrl 键以避免进入休眠状态
                    await op.simulate_ctrl_press()
                    print(
                        f"\n\n第 {t} 轮、账号 {i}（{display_name}）开始提取...",
                        flush=True,
                    )
                    # 如果现在是北京时间 23:00 至次日 03:00 之间，则执行任务

                   
                    if FETCH_MODE != "test":
                        if operator_check_message_time.get(i) is None or (now - operator_check_message_time[i]).total_seconds() > (3600*6):
                            await account_manager.check_active_sessions(op.client)
                            await account_manager.forward_latest_group_messages(
                                op.client,
                                SharedConfig.get("key_man_id"),
                                777000,
                            )
                            operator_check_message_time[i] = now

                            if FETCH_MODE in ("render", "gridztd","park"):
                                start_result = await op.capture_bot_messages(f"@{HumanBotOperator.BJD_CODE_BOT_NAME}", "/me")
                                if start_result:
                                    receive_text = start_result[-1].text if start_result else ""
                                    await op.client.send_message(SharedConfig.get("key_man_id"), receive_text)
                                    print(f"Received text from bot: {receive_text}\n\n", flush=True)
                        
                        

                    if FETCH_MODE in ("render", "gridztd","park"):
                        if current_time >= time(0, 0) and current_time <= time(0, 30):
                            last_message_time = operator_last_message_time.get(i)
                            if (
                                last_message_time is None
                                or (now - last_message_time).total_seconds() > 83
                            ):
                                say_result = None
                                if current_time >= time(0, 1) and current_time < time(0, 3):
                                    say_result = await op.chat_water_gererator("greeting")
                                elif current_time >= time(0, 3) and current_time < time(0, 10):
                                    say_result = await op.chat_water_gererator("checkin")
                                elif current_time >= time(0, 10) and current_time < time(0, 30):
                                    say_result = await op.chat_water_gererator()
                                
                                if say_result and "message" in say_result:
                                    sleep_time = random.randint(5, 17)
                                    if sleep_time > 7:
                                        await op.client.send_message(ACTIVE_CHAT_ID, say_result['message'])
                                        operator_last_message_time[i] = now
                                        print(f"{say_result['message']}",flush=True)
                                    else:
                                        sleep_time = 3    
                                    # print(f"Generated message: {say_result['message']}", flush=True)
                                else:
                                    sleep_time = random.randint(3, 5)

                            
                            print(f"==>Sleeping for {sleep_time} seconds before next operation.", flush=True)
                            await asyncio.sleep(sleep_time)
                            continue

                    
                except PeerFloodError as exc:
                    peer_flood_until = now + timedelta(hours=24)
                    operator_peer_flood_until[i] = peer_flood_until
                    print(
                        f"第 {t} 轮、账号 {i} 触发 Telegram PeerFlood，"
                        f"暂停该账号发送 24 小时（至 {peer_flood_until.isoformat()}）："
                        f"{exc!r}",
                        flush=True,
                    )
                    continue
                except Exception as exc:
                    print(
                        f"第 {t} 轮、账号 {i} 执行定时任务发生错误，"
                        f"跳过本次并继续：{exc!r}",
                        flush=True,
                    )
                    continue 
                
                try:                  
                    op = operator[i]
                    # 获取上次发送消息的时间
                    last_message_time = operator_last_message_time.get(i)
                    if last_message_time is None:
                        last_message_time = operator_last_message_time[i] = now
                        
                    else:
                        print(f"last_message_time={last_message_time}",flush=True)

                    message_time_gap = (
                        (now - last_message_time).total_seconds()
                        if last_message_time is not None
                        else float("inf")
                    )

                    

                    global_last_message_time_gap = (now - global_last_message_time).total_seconds() if global_last_message_time else 0

                    # 如果现在的时间的分 是介于 0 ~ 10 之间                     
                    if (current_time >= time(11, 30) and current_time <= time(13, 30)) or (current_time >= time(20, 30) and current_time <= time(23, 30)) :
                        if message_time_gap > 60*60:
                            sleep_time = random.randint(5, 17)
                            if sleep_time > 7:
                                await op.send_random_message(chat_id=[ACTIVE_CHAT_ID])
                                operator_last_message_time[i] = now
                        

                    current_hour = app_now.hour

                    choice = (current_hour+i) % 6 

                    print(f"当前时间是北京时间 {current_hour} 点, global_last_message_time_gap={global_last_message_time_gap}, choice={choice}", flush=True) 
                    

                    if FETCH_MODE == "render":  #21
                        if (global_last_message_time_gap > 1700):
                            if choice == 1:
                                await op.fetch_top()  
                            elif choice == 2:
                                await op.fetch_list()                                
                            elif choice == 3 or choice == 5:
                                await op.tracking_message_range(chat=-1004372020134)
                                await op.extract(ask_like=True, bot_id=HumanBotOperator.BJD_CODE_BOT_ID, extract_status=0, fetch=True)
                               
                            else:
                                await op.tracking_message_range(chat=ACTIVE_CHAT_ID)
                                await op.extract(ask_like=True, bot_id=HumanBotOperator.BJD_CODE_BOT_ID, extract_status=2, fetch=True)
                            global_last_message_time = now   
                        
                    elif FETCH_MODE == "gridztd":   # Grp 22
                        if (global_last_message_time_gap > 3400):    
                            if (current_hour % operator_count) == i:                               
                                await op.tracking_message_range(chat=-1004372020134)    
                                # await op.extract(ask_like=True, bot_id=HumanBotOperator.BJD_CODE_BOT_ID, extract_status=2, fetch=True)                                                                   
                            else:
                                await op.tracking_message_range(chat=ACTIVE_CHAT_ID)     
                                # await op.extract(ask_like=True, bot_id=HumanBotOperator.BJD_CODE_BOT_ID, extract_status=0, fetch=False)
                            global_last_message_time = now

                    elif FETCH_MODE == "park":   #23                     
                        if (global_last_message_time_gap > 3400):
                            if ((current_hour+2) % operator_count) == i:
                                await op.tracking_message_range(chat=-1004372020134) 
                                # await op.extract(ask_like=True, bot_id=HumanBotOperator.BJD_CODE_BOT_ID, extract_status=2, fetch=True)                                
                            else:                                
                                await op.tracking_message_range(chat=ACTIVE_CHAT_ID)   
                                # await op.extract(ask_like=True, bot_id=HumanBotOperator.BJD_CODE_BOT_ID, extract_status=0, fetch=False)
                            global_last_message_time = now
                                
                    
                    elif FETCH_MODE == "test":
                        await op.extract(ask_like=True, bot_id=HumanBotOperator.BJD_CODE_BOT_ID, extract_status=0, fetch=False)
                        pass

                       
                except PeerFloodError as exc:
                    peer_flood_until = now + timedelta(hours=24)
                    operator_peer_flood_until[i] = peer_flood_until
                    print(
                        f"账号 {i} 触发 Telegram PeerFlood，暂停该账号发送 "
                        f"24 小时（至 {peer_flood_until.isoformat()}）：{exc!r}",
                        flush=True,
                    )
                    continue
                except Exception as exc:
                    print(
                        f"第 {t} 轮、账号 {i} 执行定时任务发生错误，"
                        f"跳过本次并继续：{exc!r}",
                        flush=True,
                    )
                    continue

                # leadtime = await HumanBotOperator.send_bot_message(operator, operator_bot_id) or 0

                sleep_time = random.randint(105, 318)
                print(f"==>Sleeping for {sleep_time} seconds before next operation.", flush=True)
                await asyncio.sleep(sleep_time)
        
        

    finally:
        print("✅ Completed", flush=True)
        try:
            for op in operator.values():
                try:
                    await op.disconnect()
                except Exception as exc:
                    print(f"⚠️ Telegram 账号断开失败：{exc}", flush=True)
            if bbt_operator:
                try:
                    await bbt_operator.disconnect()
                except Exception as exc:
                    print(f"⚠️ BBT 账号断开失败：{exc}", flush=True)
        finally:
            await HumanBotOperator.set_bbt_bot(None)
            print("所有操作已完成，正在断开连接...", flush=True)
            await MySQLPool.close()
        
def configure_mysql_pool(config: dict) -> None:
    """使用统一配置初始化 MySQLPool。"""
    MySQLPool.configure(
        host=config.get("db_host", os.getenv("MYSQL_DB_HOST", "localhost")),
        user=config.get("db_user", os.getenv("MYSQL_DB_USER", "")),
        password=config.get("db_password", os.getenv("MYSQL_DB_PASSWORD", "")),
        database=config.get("db_name", os.getenv("MYSQL_DB_NAME", "")),
        port=int(config.get("db_port", os.getenv("MYSQL_DB_PORT", 3306))),
    )


async def _start_health_server() -> tuple[web.AppRunner, str]:
    """启动用于 Render 端口探测的轻量 HTTP 服务。"""
    host = os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0"
    configured_port = os.getenv("PORT", "").strip()
    initial_port = int(configured_port or 10000)
    candidate_ports = (
        (initial_port,)
        if configured_port
        else tuple(range(initial_port, initial_port + 10))
    )

    app = web.Application()

    async def health(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "service": "tgone-userbot"})

    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    runner = web.AppRunner(app)
    await runner.setup()
    last_error: OSError | None = None
    for port in candidate_ports:
        site = web.TCPSite(runner, host=host, port=port)
        try:
            await site.start()
        except OSError as exc:
            last_error = exc
            if exc.errno != errno.EADDRINUSE or configured_port:
                await runner.cleanup()
                raise
            print(f"⚠️ 健康检查端口 {port} 已被占用，尝试下一个端口。", flush=True)
            continue
        return runner, f"http://{host}:{port}"

    await runner.cleanup()
    raise RuntimeError("找不到可用的健康检查端口（已尝试 10000–10009）") from last_error

async def run_business_once() -> None:
    """执行一轮业务流程：Telethon，并在有 Bot Token 时同时执行 Aiogram polling。"""
    account_manager = UserAccountManager()
    config = account_manager.load_config()
    configure_mysql_pool(config)
    aiogram_task: asyncio.Task | None = None
    aiogram_connected_task: asyncio.Task | None = None
    telethon_task: asyncio.Task | None = None
    try:
        bot_token = str(
            config.get("bot_token") or os.getenv("BOT_TOKEN", "")
        ).strip()

        if bot_token:
            print("正在并发启动 Aiogram 与 Telethon...", flush=True)
            aiogram_operator = AiogramBotOperator(config)
            aiogram_task = asyncio.create_task(
                aiogram_operator.run(),
                name="aiogram-bot-polling",
            )
            aiogram_connected_task = asyncio.create_task(
                aiogram_operator.connected_event.wait(),
                name="wait-aiogram-connected",
            )

            done, _ = await asyncio.wait(
                (aiogram_task, aiogram_connected_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if aiogram_task in done:
                # Aiogram 在连接成功前异常结束，直接向上传递异常，避免永久等待。
                await aiogram_task

            await aiogram_connected_task
            print("Aiogram Bot 已确认连接，正在启动 Telethon...", flush=True)
        else:
            print("未设定 bot_token，跳过 AiogramBotOperator。", flush=True)

        telethon_task = asyncio.create_task(
            run_telethon_bot(config, configure_mysql=False),
            name="telethon-user-flow",
        )

        running_tasks = [telethon_task]
        if aiogram_task is not None:
            running_tasks.append(aiogram_task)
        await asyncio.gather(*running_tasks)
    finally:
        tasks = [
            task
            for task in (aiogram_task, aiogram_connected_task, telethon_task)
            if task is not None
        ]
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run_main_loop(
    worker: Callable[[], Awaitable[None]],
    interval_seconds: float = 60,
) -> None:
    """持续执行指定业务 worker；每轮结束或失败后等待指定秒数再重新执行。"""
    if isinstance(interval_seconds, bool) or not isinstance(
        interval_seconds, (int, float)
    ):
        raise TypeError("interval_seconds 必须是数字")
    if interval_seconds <= 0:
        raise ValueError("interval_seconds 必须大于 0")

    while True:
        try:
            await worker()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"⚠️ 业务流程执行失败：{exc}", flush=True)

        print(
            f"业务流程本轮执行结束，{interval_seconds:g} 秒后再次执行。",
            flush=True,
        )
        await asyncio.sleep(interval_seconds)


async def main() -> None:
    """进程主入口：常驻健康检查服务，独立驱动业务循环。"""
    health_runner: web.AppRunner | None = None
    try:
        health_runner, bind_address = await _start_health_server()
        print(f"HTTP 健康检查服务已启动：{bind_address}", flush=True)

        if FETCH_MODE == "patrol":
            await run_main_loop(run_business_once, 7000)
        else:
            await run_business_once()
    finally:
        if health_runner is not None:
            await health_runner.cleanup()
            print("HTTP 健康检查服务已关闭，监听端口已释放。", flush=True)


if __name__ == "__main__":
    async def _run_all() -> None:
        await main_check_user()
        # await main_auto_talk()
        # await main_move()
        # await main()
        # await main_operator()



    asyncio.run(_run_all())
