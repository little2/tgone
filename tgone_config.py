import os
from dotenv import load_dotenv
import json


load_dotenv(dotenv_path='rely.env')

from shared_config import SharedConfig  # noqa: E402
SharedConfig.load(True)

CONTROL_CHAT_ID = -1004237132658
CONTROL_TOPIC_ID = int(SharedConfig.get("board_id", 0),0)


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

# Keep media mirror settings available when CONFIGURATION is split into env vars.
for config_key, env_key in (
    ('mirror_bot', 'MIRROR_BOT'),
    ('mirror_queue_size', 'MIRROR_QUEUE_SIZE'),
    ('mirror_forward_interval', 'MIRROR_FORWARD_INTERVAL'),
    ('media_queue_path', 'MEDIA_QUEUE_PATH'),
    ('account_gate_dir', 'ACCOUNT_GATE_DIR'),
    ('media_request_interval', 'MEDIA_REQUEST_INTERVAL'),
    ('media_backup_interval', 'MEDIA_BACKUP_INTERVAL'),
):
    env_value = os.getenv(env_key)
    if config_key not in config and env_value is not None:
        config[config_key] = env_value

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

KEY_USER_ID     = int(
    os.getenv('KEY_USER_ID')
    or SharedConfig.get("key_man_id")
    or config.get('key_user_id')
    or 0
)

KEY_USER_PHONE     = str(
    os.getenv('KEY_USER_PHONE')
    or SharedConfig.get("key_user_phone")
    or config.get('key_user_phone')
    or ''
)

BOT_TOKEN     = str(
    os.getenv('BOT_TOKEN')
    or SharedConfig.get("my_bot_token")
    or config.get('bot_token')
    or ''
)

BOT_NAME    = str(
    os.getenv('BOT_NAME')
    or SharedConfig.get("my_bot_name")
    or config.get('bot_name')
    or ''
)




s_raw = os.getenv("SWITCHBOT_CONFIGURATION")
if s_raw:
    s_conf = json.loads(s_raw)
else:
    s_conf = {}


SWITCHBOT_TOKEN     = str(
    os.getenv('SWITCHBOT_TOKEN')
    or SharedConfig.get("switch_bot_token")
    or s_conf["switchbot_token"]
    or ''
)

SWITCHBOT_USERNAME     = str(
    os.getenv('SWITCHBOT_USERNAME')
    or SharedConfig.get("switch_bot_username")
    or s_conf["switchbot_username"]
    or ''
)






version = "0.1.2"








