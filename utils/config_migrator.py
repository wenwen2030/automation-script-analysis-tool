"""
配置文件迁移助手

在应用更新时,自动迁移上一版本的配置文件到新版本目录
"""

import os
import shutil
import sys
from pathlib import Path

from . import get_data_dir


def get_config_dir():
    """获取配置文件目录
    
    开发环境: 项目根目录
    打包后: exe所在目录
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    else:
        return Path(__file__).parent.parent


def get_old_config_dir():
    """获取旧版本配置目录
    
    策略:
    1. 查找父目录中的MonitorTool安装
    2. 查找常见的安装位置
    3. 让用户手动选择
    """
    current_dir = get_config_dir()
    
    # 1. 检查父目录
    parent = current_dir.parent
    for candidate in parent.glob("MonitorTool*"):
        if candidate != current_dir and candidate.is_dir():
            return candidate
    
    # 2. 检查常见安装位置
    common_paths = [
        Path(os.environ.get('ProgramFiles', 'C:\\Program Files')) / 'MonitorTool',
        Path(os.environ.get('LocalAppData', '')) / 'Programs' / 'MonitorTool',
        Path.home() / 'AppData' / 'Local' / 'Programs' / 'MonitorTool',
    ]
    
    for path in common_paths:
        if path.exists() and path != current_dir:
            return path
    
    return None


def get_config_files():
    """获取需要迁移的配置文件列表"""
    return [
        "config_secrets.json",
        "knowledge_base.json", 
        "last_results.json",
        "login_settings.json",
        "ssh_terminal_settings.json",
        "picos_upgrade_settings.json",
        ".skip_version",
        ".update_cache",
    ]


def _target_dir(filename):
    """运行时数据文件进 data/, 敏感配置留在根目录"""
    if filename == "config_secrets.json":
        return get_config_dir()
    return get_data_dir()


def migrate_configs(old_dir=None):
    """迁移配置文件
    
    Args:
        old_dir: 旧版本目录,如果为None则自动查找
    
    Returns:
        dict: 迁移结果 {"migrated": [...], "skipped": [...], "errors": [...]}
    """
    result = {
        "migrated": [],
        "skipped": [],
        "errors": []
    }
    
    # 1. 确定旧版本目录
    if not old_dir:
        old_dir = get_old_config_dir()
    
    if not old_dir:
        result["skipped"].append("未找到旧版本目录")
        return result
    
    old_dir = Path(old_dir)
    
    # 2. 迁移配置文件
    config_files = get_config_files()
    
    for filename in config_files:
        old_file = old_dir / filename
        new_file = _target_dir(filename) / filename
        
        # 跳过不存在的文件
        if not old_file.exists():
            result["skipped"].append(filename)
            continue
        
        # 跳过已存在的文件(不覆盖)
        if new_file.exists():
            result["skipped"].append(f"{filename} (已存在)")
            continue
        
        # 复制文件
        try:
            shutil.copy2(old_file, new_file)
            result["migrated"].append(filename)
        except Exception as e:
            result["errors"].append(f"{filename}: {str(e)}")
    
    return result


def show_migration_dialog(parent=None):
    """显示迁移对话框
    
    Returns:
        bool: 是否迁移成功
    """
    import tkinter as tk
    from tkinter import messagebox, filedialog
    
    # 检查是否需要迁移
    config_files = get_config_files()
    
    # 如果已有配置文件,跳过迁移
    existing = [f for f in config_files if (_target_dir(f) / f).exists()]
    if len(existing) >= 3:  # 至少有3个配置文件,说明已经有配置了
        return True
    
    # 查找旧版本
    old_dir = get_old_config_dir()
    
    if not old_dir:
        # 未找到旧版本,询问用户
        response = messagebox.askyesno(
            "配置迁移",
            "检测到这是首次运行。\n\n"
            "是否从旧版本迁移配置文件?\n\n"
            "点击'是'选择旧版本目录\n"
            "点击'否'使用默认配置",
            parent=parent
        )
        
        if response:
            # 让用户选择目录
            selected = filedialog.askdirectory(
                title="选择旧版本MonitorTool目录",
                parent=parent
            )
            if selected:
                old_dir = Path(selected)
            else:
                return False
        else:
            return False
    
    # 执行迁移
    result = migrate_configs(old_dir)
    
    # 显示迁移结果
    msg = "配置文件迁移完成!\n\n"
    if result["migrated"]:
        msg += f"已迁移: {len(result['migrated'])} 个文件\n"
        msg += "\n".join(f"  ✓ {f}" for f in result["migrated"][:5])
        if len(result["migrated"]) > 5:
            msg += f"\n  ... 等共 {len(result['migrated'])} 个"
    
    if result["skipped"]:
        msg += f"\n\n跳过: {len(result['skipped'])} 个文件"
    
    if result["errors"]:
        msg += f"\n\n错误: {len(result['errors'])} 个文件"
        msg += "\n".join(f"  ✗ {e}" for e in result["errors"][:3])
    
    messagebox.showinfo("迁移完成", msg, parent=parent)
    
    return len(result["migrated"]) > 0


if __name__ == "__main__":
    # 测试迁移功能
    print("配置文件目录:", get_config_dir())
    print("旧版本目录:", get_old_config_dir())
    print("\n执行迁移:")
    result = migrate_configs()
    print("迁移结果:", result)
