"""常量和默认配置"""

import os
import re
import json
import sys
import threading
from pathlib import Path

from .utils import get_data_dir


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
DEFAULT_PYTHON_DIR = "/home/Ableson.Niu/automation_python"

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

# 飞书脚本分析知识库页面(多维表格) —— 知识库管理入口直接打开此链接
FEISHU_KB_URL = "https://mah2eds8ab.feishu.cn/base/J1uobQuWfapKePsgR53c7BHnnxh"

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
APP_VERSION = "1.3.0"
GITHUB_REPO = "wenwen2030/automation-script-analysis-tool"


# ===== 配置管理器(集中管理运行时配置文件) =====


class ConfigManager:
    """配置管理器 - 单例模式(线程安全)"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._config_dir = self._get_config_dir()
        self._secrets = self._load_secrets()

    def _get_config_dir(self):
        """获取配置文件目录(敏感配置 config_secrets.json 所在目录)"""
        if getattr(sys, 'frozen', False):
            # 打包后的exe目录
            return Path(sys.executable).parent
        else:
            # 开发环境: monitor_tool目录
            return Path(__file__).parent

    def _load_secrets(self):
        """加载敏感配置"""
        secrets = {}
        secrets_file = self._config_dir / "config_secrets.json"

        if secrets_file.exists():
            try:
                with open(secrets_file, 'r', encoding='utf-8') as f:
                    secrets = json.load(f)
            except Exception:
                pass

        # 环境变量优先级更高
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

    def get_secret(self, key, default=""):
        """获取敏感配置项"""
        return self._secrets.get(key, default)

    def get_config_path(self, filename):
        """获取敏感配置文件完整路径(config_secrets.json 等)"""
        return self._config_dir / filename

    def load_json_config(self, filename, default=None, data_dir=False):
        """加载JSON配置文件

        Args:
            filename: 配置文件名
            default: 默认值(文件不存在时返回)
            data_dir: True 时从运行时数据目录(data/)读取, False 时从配置目录读取
        """
        config_path = self.get_data_path(filename) if data_dir else self.get_config_path(filename)
        if config_path.exists():
            try:
                with open(config_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return default if default is not None else {}

    def save_json_config(self, filename, data, data_dir=False):
        """保存JSON配置文件

        Args:
            filename: 配置文件名
            data: 配置数据
            data_dir: True 时保存到运行时数据目录(data/)
        """
        config_path = self.get_data_path(filename) if data_dir else self.get_config_path(filename)
        try:
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def get_data_path(self, filename):
        """获取运行时数据文件完整路径(data/ 下)"""
        return get_data_dir() / filename

    @property
    def login_settings(self):
        """登录界面设置"""
        return self.load_json_config("login_settings.json", {
            "host": "10.28.165.18",
            "user": "Ableson.Niu",
            "monitor_dir": "/home/Ableson.Niu/N8550-64C_Q2_main_P0P1P2_1/",
            "automation_cmd": "../automation/ws",
            "dut_name": "N8550-64C_DUT7",
        }, data_dir=True)

    @login_settings.setter
    def login_settings(self, value):
        self.save_json_config("login_settings.json", value, data_dir=True)

    @property
    def ssh_terminal_settings(self):
        """SSH终端设置"""
        return self.load_json_config("ssh_terminal_settings.json", {}, data_dir=True)

    @ssh_terminal_settings.setter
    def ssh_terminal_settings(self, value):
        self.save_json_config("ssh_terminal_settings.json", value, data_dir=True)

    @property
    def last_results(self):
        """上次执行结果"""
        return self.load_json_config("last_results.json", [], data_dir=True)

    @last_results.setter
    def last_results(self, value):
        self.save_json_config("last_results.json", value, data_dir=True)

    @property
    def picos_upgrade_settings(self):
        """PicOS版本升级的非敏感设置."""
        defaults = {
            "server_host": "10.10.50.22",
            "server_user": "pica8",
            "directory": "/tftp/build/daily",
            "pattern": "*.bin",
            "mode": "upgrade2",
            "access_mode": "ssh",
            "temp_dir": "/cftmp",
            "management_vrf": False,
            "log_enabled": True,
            "log_directory": r"D:\Kiro\test_logs",
            "target_devices": None,
            "console_devices": {},
            "reboot_timeout": 1800,
            "schedule_enabled": False,
            "schedule_time": "08:00",
            "schedule_catch_up": True,
        }
        saved = self.load_json_config(
            "picos_upgrade_settings.json", {}, data_dir=True
        )
        if not isinstance(saved, dict):
            return defaults
        return {**defaults, **saved}

    @picos_upgrade_settings.setter
    def picos_upgrade_settings(self, value):
        self.save_json_config("picos_upgrade_settings.json", value, data_dir=True)


# 全局配置管理器实例
config_manager = ConfigManager()
