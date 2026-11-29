import os
from dotenv import load_dotenv
import json


load_dotenv(dotenv_path='rely.env')


BOT_MODE = os.getenv("BOT_MODE", "webhook").lower()
WEBHOOK_HOST = os.getenv("WEBHOOK_HOST")
WEBHOOK_PATH = os.getenv("WEBHOOK_PATH")
WEBAPP_HOST = os.getenv("WEBAPP_HOST")
WEBAPP_PORT = int(os.getenv("WEBAPP_PORT", 10000))

AES_KEY = os.getenv("AES_KEY", "")

ENVIRONMENT = os.getenv("ENVIRONMENT", "prd").lower()

RESULTS_PER_PAGE = 6

config = {}
# 嘗試載入 JSON 並合併參數
try:
    configuration_json = json.loads(os.getenv('CONFIGURATION', '') or '{}')
    if isinstance(configuration_json, dict):
        config.update(configuration_json)  # 將 JSON 鍵值對合併到 config 中
except Exception as e:
    print(f"⚠️ 無法解析 CONFIGURATION：{e}")

API_ID          = int(config.get('api_id', os.getenv('API_ID', 0)))
API_HASH        = config.get('api_hash', os.getenv('API_HASH', ''))
SESSION_STRING  = os.getenv("USER_SESSION_STRING")


PHONE_NUMBER    = config.get('phone_number', os.getenv('PHONE_NUMBER', ''))


MYSQL_HOST      = config.get('db_host', os.getenv('MYSQL_DB_HOST', 'localhost'))
MYSQL_USER      = config.get('db_user', os.getenv('MYSQL_DB_USER', ''))
MYSQL_PASSWORD  = config.get('db_password', os.getenv('MYSQL_DB_PASSWORD', ''))
MYSQL_DB        = config.get('db_name', os.getenv('MYSQL_DB_NAME', ''))
MYSQL_DB_PORT   = int(config.get('db_port', os.getenv('MYSQL_DB_PORT', 3306)))

POSTGRES_DSN = os.getenv("POSTGRES_DSN")

KEY_USER_ID     = int(config.get('key_user_id', os.getenv('KEY_USER_ID', 0)))
KEY_USER_PHONE     = config.get('key_user_phone', os.getenv('KEY_USER_PHONE', ''))

BOT_TOKEN       = config.get('bot_token', os.getenv('BOT_TOKEN', ''))
SWITCHBOT_USERNAME = os.getenv("SWITCHBOT_USERNAME", "")
# TARGET_GROUP_ID = int(config.get('target_group_id', os.getenv('TARGET_GROUP_ID', 0)))
# TARGET_GROUP_ID_FROM_BOT = int(config.get('target_group_id_from_bot', os.getenv('TARGET_GROUP_ID_FROM_BOT', 0)))

s_raw = os.getenv("SWITCHBOT_CONFIGURATION")
s_conf = json.loads(s_raw)
SWITCHBOT_CHAT_ID: int = s_conf["chat_id"]
SWITCHBOT_THREAD_ID: int = s_conf["thread_id"]
SWITCHBOT_TOKEN: str = s_conf["switchbot_token"]
SWITCHBOT_USERNAME = s_conf["switchbot_username"]

version = "0.1.2"








