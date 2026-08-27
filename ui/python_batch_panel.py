"""Python单文件pytest执行面板,复用TCL批量面板的界面外壳。"""

from __future__ import annotations

import os
import time
import tkinter as tk
import tkinter.ttk as ttk
from tkinter import messagebox

from .batch_panel import BatchControlPanel
from ..execution.python_runner import PytestRunResult, run_remote_pytest
from ..utils import get_data_dir, show_popup


class PythonBatchControlPanel(BatchControlPanel):
    """在远程automation_python目录运行一个pytest脚本。"""

    def __init__(
        self,
        host: str,
        user: str,
        password: str,
        project_dir: str,
        script_path: str,
        json_file: str,
        popup_enabled: bool,
    ):
        self.python_project_dir = project_dir.rstrip("/")
        self.python_json_file = json_file
        self.python_results: dict[str, dict] = {}
        self._remote_pid = None
        super().__init__(
            host=host,
            user=user,
            password=password,
            monitor_dir=self.python_project_dir,
            popup_enabled=popup_enabled,
            automation_cmd="pytest",
            dut_name="Python",
            initial_scripts=[script_path],
            dut_ip=host,
            dut_user=user,
            dut_pass=password,
            max_retry=1,
            dut_devices=[],
            editable_scripts=False,
            panel_title="Python脚本执行面板",
            result_store_name="python_last_results.json",
        )
        self._update_stats()

    def _build_menu(self):
        menubar = tk.Menu(self.root)
        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="打开本地数据目录", command=self._open_data_dir)
        file_menu.add_command(label="保存结果", command=self._save_results)
        menubar.add_cascade(label="文件(F)", menu=file_menu)

        settings = tk.Menu(menubar, tearoff=0)
        settings.add_checkbutton(
            label="弹窗通知",
            variable=self.popup_var,
            command=self._on_popup_toggle,
        )
        menubar.add_cascade(label="设置(S)", menu=settings)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="关于", command=self._show_about)
        menubar.add_cascade(label="帮助(H)", menu=help_menu)
        self.root.config(menu=menubar)

    def _show_about(self):
        messagebox.showinfo(
            "关于",
            "Monitor Tool - Python单文件pytest执行面板\n\n"
            "远程执行 / 实时日志 / pytest统计 / Allure结果",
            parent=self.root,
        )

    def _stop(self):
        if not messagebox.askyesno(
            "确认停止", "将终止当前pytest任务,确定吗?", parent=self.root
        ):
            return
        self.stop_event.set()
        self.status_var.set("○ 正在停止...")
        self.sb_status_var.set("正在停止...")
        self.stop_btn.config(state=tk.DISABLED)

    def _batch_worker(self):
        self.log("=== Python单文件pytest执行 ===", "highlight")
        self.log(f"服务器: {self.host}")
        self.log(f"项目目录: {self.python_project_dir}")
        self.log(f"JSON配置: {self.python_json_file}")

        script_path = self._take_next_script()
        if not script_path:
            return
        self.root.after(
            0, lambda: self._mark_script_status(script_path, "running")
        )
        self._update_status(f"正在执行: {script_path}")
        self._add_running_item(script_path)

        try:
            result = self._run_one(script_path)
        except Exception as exc:
            self.log(f"pytest执行异常: {exc}", "error")
            result = PytestRunResult(
                status="ERROR", exit_code=-1, output=str(exc)
            )

        self._record_python_result(script_path, result)
        self._update_result_item(result.status)
        self.summary.append((script_path, result.status, 1))
        if self.popup_enabled:
            show_popup(result.status)
        self._update_status("")
        self.root.after(0, lambda: self.sb_status_var.set("执行完成"))

    def _run_one(self, script_path: str) -> PytestRunResult:
        self.current_script_name = script_path
        self.log(
            f"执行: cd {self.python_project_dir} && pytest {script_path} "
            f"--json_file={self.python_json_file}",
            "highlight",
        )
        result = run_remote_pytest(
            host=self.host,
            user=self.user,
            password=self.password,
            project_dir=self.python_project_dir,
            script_path=script_path,
            json_file=self.python_json_file,
            stop_event=self.stop_event,
            output_cb=lambda line: self.log(f"  | {line}"),
            pid_cb=lambda pid: setattr(self, "_remote_pid", pid),
        )
        self.current_script_name = None
        self._remote_pid = None
        return result

    def _record_python_result(
        self, script_path: str, result: PytestRunResult
    ) -> None:
        log_dir = os.path.join(str(get_data_dir()), "python_run_logs")
        os.makedirs(log_dir, exist_ok=True)
        safe_name = os.path.basename(script_path).replace(".py", "")
        log_path = os.path.join(
            log_dir, f"{safe_name}_{time.strftime('%Y%m%d_%H%M%S')}.log"
        )
        with open(log_path, "w", encoding="utf-8") as stream:
            stream.write(result.output)
        self.python_results[script_path] = {
            "status": result.status,
            "exit_code": result.exit_code,
            "counts": result.counts,
            "allure_dir": result.allure_dir,
            "log_path": log_path,
        }
        counts = result.counts
        self.log(
            "pytest统计: "
            f"passed={counts.get('passed', 0)}, "
            f"failed={counts.get('failed', 0)}, "
            f"skipped={counts.get('skipped', 0)}, "
            f"error={counts.get('error', 0)}",
            "success" if result.status == "PASS" else "error",
        )
        self.log(f"pytest退出状态: {result.exit_code}")
        self.log(f"Allure结果目录: {result.allure_dir}", "highlight")
        self.log(f"本地执行日志: {log_path}")

    def _update_result_item(self, result_text):
        def _update():
            if not self.running_item_id:
                return
            self._stop_timer()
            elapsed = int(time.time() - self.current_start_time)
            minutes, seconds = divmod(elapsed, 60)
            hours, minutes = divmod(minutes, 60)
            duration = (
                f"{hours}:{minutes:02d}:{seconds:02d}"
                if hours
                else f"{minutes}:{seconds:02d}"
            )
            status = result_text.upper()
            tag = {
                "PASS": "pass",
                "FAIL": "fail",
                "SKIPPED": "unsupported",
                "ERROR": "fail",
                "STOPPED": "stopped",
            }.get(status, "stopped")
            script = self.result_tree.set(self.running_item_id, "script")
            self.result_tree.item(
                self.running_item_id,
                values=(script, status, duration),
                tags=(tag,),
            )
            self._mark_script_status(script, tag)
            self.running_item_id = None
            self.current_start_time = None
            self._update_stats()

        self.root.after(0, _update)

    def _update_stats(self):
        counts = {"PASS": 0, "FAIL": 0, "SKIPPED": 0, "ERROR": 0}
        for item_id in self.result_tree.get_children():
            status = self.result_tree.set(item_id, "result")
            if status in counts:
                counts[status] += 1
        total = sum(counts.values())
        ratio = int(counts["PASS"] / total * 100) if total else 0
        self.pass_progress["value"] = ratio
        self.stats_var.set(
            f"PASS: {counts['PASS']} ({ratio}%)    "
            f"FAIL: {counts['FAIL']}    SKIPPED: {counts['SKIPPED']}    "
            f"ERROR: {counts['ERROR']}    总计: {total}"
        )

    def _log_summary(self):
        self.log(f"\n{'=' * 50}", "highlight")
        self.log("Python执行汇总", "highlight")
        for name, status, _ in self.summary:
            tag = "success" if status == "PASS" else "error"
            self.log(f"  {name}: {status}", tag)
            detail = self.python_results.get(name, {})
            if detail.get("allure_dir"):
                self.log(f"  Allure: {detail['allure_dir']}")
        self.log(f"{'=' * 50}", "highlight")

    def _analyze_selected(self):
        selection = self.result_tree.selection()
        if not selection:
            messagebox.showinfo(
                "提示", "请先在执行结果中选中一行", parent=self.root
            )
            return
        script = self.result_tree.set(selection[0], "script")
        detail = self.python_results.get(script)
        if not detail:
            messagebox.showinfo(
                "暂无分析数据",
                "该结果来自历史记录,本地详细日志不可用.",
                parent=self.root,
            )
            return

        dialog = tk.Toplevel(self.root)
        dialog.title(f"Python失败分析 - {os.path.basename(script)}")
        dialog.geometry("1000x700")
        frame = ttk.Frame(dialog, padding=10)
        frame.pack(fill="both", expand=True)
        summary = (
            f"结果: {detail['status']}\n"
            f"pytest退出状态: {detail['exit_code']}\n"
            f"统计: {detail['counts']}\n"
            f"Allure结果: {detail['allure_dir']}\n"
            f"本地日志: {detail['log_path']}\n\n"
        )
        text = tk.Text(frame, wrap=tk.WORD, font=("Consolas", 9))
        scrollbar = ttk.Scrollbar(frame, command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="left", fill="y")
        text.insert("1.0", summary)
        try:
            with open(detail["log_path"], "r", encoding="utf-8") as stream:
                text.insert(tk.END, stream.read())
        except OSError as exc:
            text.insert(tk.END, f"读取日志失败: {exc}")
        text.config(state=tk.DISABLED)
