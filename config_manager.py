"""配置管理器 - 集中管理所有配置项"""

import json
import os
import sys
import threading
from pathlib import Path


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
        """获取配置文件目录"""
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
        """获取配置文件完整路径"""
        return self._config_dir / filename
    
    def load_json_config(self, filename, default=None):
        """加载JSON配置文件
        
        Args:
            filename: 配置文件名
            default: 默认值(文件不存在时返回)
            
        Returns:
            配置字典
        """
        config_path = self.get_config_path(filename)
        if config_path.exists():
            try:
                with open(config_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return default if default is not None else {}
    
    def save_json_config(self, filename, data):
        """保存JSON配置文件
        
        Args:
            filename: 配置文件名
            data: 配置数据
        """
        config_path = self.get_config_path(filename)
        try:
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    
    @property
    def login_settings(self):
        """登录界面设置"""
        return self.load_json_config("login_settings.json", {
            "host": "10.28.165.18",
            "user": "Ableson.Niu",
            "monitor_dir": "/home/Ableson.Niu/N8550-64C_Q2_main_P0P1P2_1/",
            "automation_cmd": "../automation/ws",
            "dut_name": "N8550-64C_DUT7",
        })
    
    @login_settings.setter
    def login_settings(self, value):
        self.save_json_config("login_settings.json", value)
    
    @property
    def ssh_terminal_settings(self):
        """SSH终端设置"""
        return self.load_json_config("ssh_terminal_settings.json", {})
    
    @ssh_terminal_settings.setter
    def ssh_terminal_settings(self, value):
        self.save_json_config("ssh_terminal_settings.json", value)
    
    @property
    def last_results(self):
        """上次执行结果"""
        return self.load_json_config("last_results.json", [])
    
    @last_results.setter
    def last_results(self, value):
        self.save_json_config("last_results.json", value)


# 全局配置管理器实例
config_manager = ConfigManager()
