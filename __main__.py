"""
测试脚本监控工具入口

用法: python -m monitor_tool
"""

import sys

from .ui.login_dialog import show_login
from .ui.monitor_panel import MonitorPanel
from .ui.batch_panel import BatchControlPanel
from .ui.python_batch_panel import PythonBatchControlPanel
from .analysis.script_index import get_index
from .integrations.updater import check_update


def main():
    # 首次运行时迁移配置(静默,不阻塞)
    try:
        from .utils.config_migrator import get_config_dir, get_config_files
        from pathlib import Path
        config_dir = get_config_dir()
        config_files = get_config_files()
        
        # 如果配置文件少于3个,尝试迁移
        existing = [f for f in config_files if (Path(config_dir) / f).exists()]
        if len(existing) < 3:
            from .utils.config_migrator import migrate_configs, get_old_config_dir
            old_dir = get_old_config_dir()
            if old_dir:
                migrate_configs(old_dir)
    except Exception:
        pass  # 迁移失败不影响应用启动
    
    # 启动时异步建立脚本索引（不阻塞UI）
    get_index().build_async()

    pending_scripts = None

    while True:
        params = show_login(initial_scripts=pending_scripts)
        if params is None:
            sys.exit()

        if params["mode"] == "monitor":
            panel = MonitorPanel(
                params["host"], params["user"], params["password"],
                params["monitor_dir"], params["popup"],
            )
            panel.run()
            if panel.go_back:
                continue
            break
        elif params["mode"] == "python_batch":
            panel = PythonBatchControlPanel(
                host=params["host"],
                user=params["user"],
                password=params["password"],
                project_dir=params["python_project_dir"],
                script_path=params["python_script_path"],
                json_file=params["python_json_file"],
                popup_enabled=params["popup"],
            )
            panel.run()
            if panel.go_back:
                continue
            break
        else:
            panel = BatchControlPanel(
                host=params["host"],
                user=params["user"],
                password=params["password"],
                monitor_dir=params["monitor_dir"],
                popup_enabled=params["popup"],
                automation_cmd=params["automation_cmd"],
                dut_name=params["dut_name"],
                initial_scripts=pending_scripts or params["scripts"],
                dut_ip=params.get("dut_ip", ""),
                dut_user=params.get("dut_user", "admin"),
                dut_pass=params.get("dut_pass", "pica8"),
                max_retry=params.get("max_retry", 3),
                dut_devices=params.get("dut_devices", []),
                feishu_spreadsheet_token=params.get("feishu_spreadsheet_token", ""),
                feishu_sheet_id=params.get("feishu_sheet_id", ""),
            )
            panel.run()
            if panel.go_back:
                pending_scripts = panel.current_scripts
                continue
            break


if __name__ == "__main__":
    main()
