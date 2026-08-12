"""常量和默认配置"""

import os
import re
import json
import sys


def _get_secrets_path():
    """获取敏感配置文件路径"""
    if getattr(sys, 'frozen', False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "config_secrets.json")


def _load_secrets():
    """加载敏感配置:优先从配置文件,其次从环境变量"""
    secrets = {}
    
    # 1. 尝试从配置文件加载
    secrets_path = _get_secrets_path()
    if os.path.exists(secrets_path):
        try:
            with open(secrets_path, "r", encoding="utf-8") as f:
                secrets = json.load(f)
        except Exception:
            pass
    
    # 2. 环境变量优先级更高(方便CI/CD环境)
    env_mappings = {
        "DEFAULT_PASS": "MONITOR_DEFAULT_PASS",
        "DEEPSEEK_API_KEY": "DEEPSEEK_API_KEY",
        "FEISHU_APP_ID": "FEISHU_APP_ID",
        "FEISHU_APP_SECRET": "FEISHU_APP_SECRET",
        "KB_REMOTE_PASS": "KB_REMOTE_PASS",
    }
    
    for config_key, env_key in env_mappings.items():
        env_val = os.environ.get(env_key)
        if env_val:
            secrets[config_key] = env_val
    
    return secrets


# 加载敏感配置
_SECRETS = _load_secrets()


def get_secret(key, default=""):
    """获取敏感配置项"""
    return _SECRETS.get(key, default)


# 脚本源码搜索目录(按优先级排列,先找到先返回)
SCRIPT_SEARCH_DIRS = [
    r"Z:\automation\suite\xorplus_new",
    r"Z:\automation\suite\xorplus",
]

# 脚本结束标志
FINISH_PATTERN = re.compile(
    r"script finished:\s*"
    r"(pass|fail|unsupported|undefined|errScript\w+|errDeviceDied)",
    re.IGNORECASE,
)
POLL_INTERVAL = 5
MAX_RETRY = 3

# 忽略的文件名
IGNORE_FILES = {"TestCases.txt"}

# 日志静默兜底(秒):仅在无法通过任务关键词确认远程进程时判定卡住
STALL_TIMEOUT = 360

# 脚本致命错误关键词:日志中出现这些内容则立即判定脚本异常
ERROR_PATTERNS = [
    "errScriptAborted",
    "errDeviceDied",
]

# 登录界面默认值
DEFAULT_HOST = "10.28.165.18"
DEFAULT_USER = "Ableson.Niu"
DEFAULT_PASS = get_secret("DEFAULT_PASS", "admin@fs123")
DEFAULT_DIR = "/home/Ableson.Niu/N8550-64C_Q2_main_P0P1P2_1/"
DEFAULT_AUTOMATION_CMD = "../automation/ws"
DEFAULT_DUT_NAME = "N8550-64C_DUT7"
DEFAULT_DUT_IP = ""
DEFAULT_DUT_USER = "admin"
DEFAULT_DUT_PASS = "pica8"

# DeepSeek API 配置
DEEPSEEK_API_KEY = get_secret("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = "https://api.deepseek.com"

# 飞书应用配置(统一定义,其他模块引用)
FEISHU_APP_ID = get_secret("FEISHU_APP_ID", "")
FEISHU_APP_SECRET = get_secret("FEISHU_APP_SECRET", "")

# 飞书多维表格(知识库后端)
FEISHU_BITABLE_TOKEN = "J1uobQuWfapKePsgR53c7BHnnxh"

# TCL脚本知识库表格
FEISHU_TCL_TABLE_ID = "tblXeYRs2gX0JpR9"

# Python脚本知识库表格
FEISHU_PYTHON_TABLE_ID = "tblmZ8ZSFYhhtPV1"

# 默认使用TCL表格(兼容旧代码)
FEISHU_TABLE_ID = FEISHU_TCL_TABLE_ID

# 知识库存储后端: "ssh" / "feishu" / "local"
KB_STORAGE_BACKEND = "feishu"

# 知识库SSH后端配置
KB_REMOTE_HOST = "10.28.164.199"
KB_REMOTE_USER = "admin"
KB_REMOTE_PASS = get_secret("KB_REMOTE_PASS", "pica8")
KB_REMOTE_DIR = "/home/pica8/Log/Ableson.Niu/knowledge_base"

# 版本信息
APP_VERSION = "1.2.0"
GITHUB_REPO = "wenwen2030/automation-script-analysis-tool"
