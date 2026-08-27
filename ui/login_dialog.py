"""登录对话框 GUI（sv-ttk 主题）"""

import json
import os
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from .. import theme
from ..utils import get_data_dir
from ..config import (
    DEFAULT_HOST, DEFAULT_USER, DEFAULT_PASS, DEFAULT_DIR,
    DEFAULT_AUTOMATION_CMD, DEFAULT_DUT_NAME,
    DEFAULT_DUT_IP, DEFAULT_DUT_USER, DEFAULT_DUT_PASS,
    DEFAULT_PYTHON_DIR, MAX_RETRY,
)
from ..execution.python_runner import (
    build_pytest_command,
    find_remote_python_scripts,
    normalize_script_name,
)


def _get_settings_path():
    return os.path.join(str(get_data_dir()), "login_settings.json")


def _load_settings():
    path = _get_settings_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_settings(data):
    path = _get_settings_path()
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class LoginDialog:
    """SSH 登录参数输入对话框，支持监控模式和批量跑模式切换"""

    FIELD_LABELS = {
        "host": "SSH_HOST",
        "user": "SSH_USER",
        "password": "SSH_PASS",
        "monitor_dir": "Monitor_Dir",
    }

    def __init__(self, master, initial_scripts=None):
        self.top = tk.Toplevel(master)
        self.top.title("测试脚本工具")
        self.top.resizable(True, True)
        self.top.minsize(700, 620)
        self.top.geometry("760x800")
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self._result = None

        self._set_icon(self.top)

        saved = _load_settings()
        self._history_hosts = saved.get("history_hosts", []) or []
        self._history_users = saved.get("history_users", []) or []

        # 主题已经在 show_login 里应用过，这里只确保设置同步
        theme.set_current(saved.get("theme", "light"))

        # 主容器
        container = ttk.Frame(self.top, padding=15)
        container.pack(fill="both", expand=True)

        # === 顶部标题 ===
        title_frame = ttk.Frame(container)
        title_frame.pack(fill="x", pady=(0, 10))
        ttk.Label(title_frame, text="测试脚本工具", font=("Segoe UI", 14, "bold")).pack(side="left")

        # 主题切换
        self.theme_var = tk.StringVar(value=theme.get_label())
        theme_frame = ttk.Frame(title_frame)
        theme_frame.pack(side="right")
        ttk.Label(theme_frame, text="主题:").pack(side="left", padx=(0, 5))
        ttk.Combobox(theme_frame, textvariable=self.theme_var,
                     values=[theme.get_label(n) for n in theme.THEME_NAMES],
                     width=10, state="readonly"
                     ).pack(side="left")
        self.theme_var.trace_add("write", self._on_theme_change)

        # === 公共字段 ===
        form_frame = ttk.LabelFrame(container, text="服务器连接", padding=10)
        form_frame.pack(fill="x", pady=(0, 8))

        self.host_var = tk.StringVar(value=saved.get("host", DEFAULT_HOST))
        self.user_var = tk.StringVar(value=saved.get("user", DEFAULT_USER))
        self.pass_var = tk.StringVar(value=saved.get("password", DEFAULT_PASS))
        self.dir_var = tk.StringVar(value=saved.get("monitor_dir", DEFAULT_DIR))

        self._add_field(form_frame, 0, "SSH_HOST:", self.host_var,
                        values=self._history_hosts)
        self._add_field(form_frame, 1, "SSH_USER:", self.user_var,
                        values=self._history_users)
        self._add_field(form_frame, 2, "SSH_PASS:", self.pass_var, show="*")
        self.dir_label = ttk.Label(form_frame, text="TCL Monitor_Dir:")
        self.dir_label.grid(row=3, column=0, sticky="e", padx=5, pady=4)
        self.dir_entry = ttk.Entry(form_frame, textvariable=self.dir_var)
        self.dir_entry.grid(row=3, column=1, sticky="ew", padx=5, pady=4)
        form_frame.columnconfigure(1, weight=1)

        # === 脚本类型与运行模式(左右布局) ===
        modes_frame = ttk.Frame(container)
        modes_frame.pack(fill="x", pady=8)
        modes_frame.columnconfigure(0, weight=1)
        modes_frame.columnconfigure(1, weight=1)

        self.mode_var = tk.StringVar(value=saved.get("last_mode", "monitor"))
        if self.mode_var.get() == "python_monitor":
            self.mode_var.set("monitor")
        self._mode_cards = {}

        tcl_modes = ttk.LabelFrame(modes_frame, text="TCL脚本", padding=6)
        tcl_modes.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self._make_mode_card(
            tcl_modes, "monitor", "监控模式", "持续监控远程日志"
        )
        self._make_mode_card(
            tcl_modes, "batch", "运行/分析脚本", "批量执行与失败分析"
        )

        python_modes = ttk.LabelFrame(
            modes_frame, text="Python脚本", padding=6
        )
        python_modes.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self._make_mode_card(
            python_modes,
            "python_monitor",
            "监控模式",
            "暂未开放",
            enabled=False,
        )
        self._make_mode_card(
            python_modes,
            "python_batch",
            "运行/分析脚本",
            "远程执行单个pytest脚本",
        )
        self._refresh_mode_cards()

        self.popup_var = tk.BooleanVar(value=True)

        # === 批量跑配置区 ===
        self.batch_frame = ttk.LabelFrame(container, text="批量跑配置", padding=10)
        self.batch_frame.pack(fill="both", expand=True, pady=(0, 8))

        self.dut_var = tk.StringVar(value=saved.get("dut_name", DEFAULT_DUT_NAME))
        self.dut_user_var = tk.StringVar(value=saved.get("dut_user", DEFAULT_DUT_USER))
        self.dut_pass_var = tk.StringVar(value=saved.get("dut_pass", DEFAULT_DUT_PASS))
        self.cmd_var = tk.StringVar(value=saved.get("automation_cmd", DEFAULT_AUTOMATION_CMD))
        self.retry_var = tk.IntVar(value=int(saved.get("max_retry", MAX_RETRY)))

        self._add_field(self.batch_frame, 0, "DB 名称:", self.dut_var)

        # === 拓扑模式切换: 单机 / 组网 ===
        topo_frame = ttk.Frame(self.batch_frame)
        topo_frame.grid(row=1, column=0, columnspan=2, sticky="ew", padx=5, pady=4)
        ttk.Label(topo_frame, text="拓扑模式:").pack(side="left", padx=(0, 10))
        self._topo_mode = tk.StringVar(value=saved.get("topo_mode", "single"))
        ttk.Radiobutton(topo_frame, text="单机", variable=self._topo_mode,
                        value="single", command=self._toggle_topo).pack(side="left", padx=5)
        ttk.Radiobutton(topo_frame, text="组网", variable=self._topo_mode,
                        value="multi", command=self._toggle_topo).pack(side="left", padx=5)

        # --- 单机模式: 单个DUT IP输入框 ---
        self._single_frame = ttk.Frame(self.batch_frame)
        self.dut_ip_var = tk.StringVar(value=saved.get("dut_ip", DEFAULT_DUT_IP))
        ttk.Label(self._single_frame, text="DUT IP:").grid(row=0, column=0, sticky="e", padx=5, pady=4)
        ttk.Entry(self._single_frame, textvariable=self.dut_ip_var).grid(row=0, column=1, sticky="ew", padx=5, pady=4)
        self._single_frame.columnconfigure(1, weight=1)

        # --- 组网模式: DUT设备列表 ---
        self._multi_frame = ttk.Frame(self.batch_frame)

        dut_list_label = ttk.Label(self._multi_frame, text="DUT 列表:")
        dut_list_label.grid(row=0, column=0, sticky="ne", padx=5, pady=4)

        dut_list_container = ttk.Frame(self._multi_frame)
        dut_list_container.grid(row=0, column=1, sticky="ew", padx=5, pady=4)

        self.dut_listbox = tk.Listbox(dut_list_container, height=4, width=40,
                                       font=("Consolas", 9))
        self.dut_listbox.pack(side="left", fill="both", expand=True)
        dut_sb = ttk.Scrollbar(dut_list_container, orient=tk.VERTICAL,
                                command=self.dut_listbox.yview)
        dut_sb.pack(side="left", fill="y")
        self.dut_listbox.config(yscrollcommand=dut_sb.set)

        dut_btn_frame = ttk.Frame(dut_list_container)
        dut_btn_frame.pack(side="left", padx=(8, 0))
        ttk.Button(dut_btn_frame, text="添加", width=6,
                   command=self._add_dut).pack(pady=2)
        ttk.Button(dut_btn_frame, text="删除", width=6,
                   command=self._remove_dut).pack(pady=2)

        self._multi_frame.columnconfigure(1, weight=1)

        # 加载已保存的DUT列表
        self._dut_devices = saved.get("dut_devices", [])
        if not self._dut_devices and saved.get("dut_ip"):
            self._dut_devices = [{"role": "DUT1", "ip": saved["dut_ip"]}]
        self._refresh_dut_listbox()

        # 初始显示对应模式
        self._toggle_topo()

        # === DUT 用户/密码/执行命令/重试/飞书 ===
        self._advanced_frame = ttk.Frame(self.batch_frame)
        self._advanced_frame.grid(row=3, column=0, columnspan=2, sticky="ew")
        self._advanced_frame.columnconfigure(1, weight=1)

        self._add_field(self._advanced_frame, 0, "DUT 用户:", self.dut_user_var)
        self._add_field(self._advanced_frame, 1, "DUT 密码:", self.dut_pass_var, show="*")
        self._add_field(self._advanced_frame, 2, "执行命令:", self.cmd_var)

        # 重试次数行
        ttk.Label(self._advanced_frame, text="失败重试次数:").grid(row=3, column=0, sticky="e", padx=5, pady=4)
        retry_row = ttk.Frame(self._advanced_frame)
        retry_row.grid(row=3, column=1, sticky="w", pady=4)
        ttk.Spinbox(retry_row, from_=1, to=10, width=5,
                    textvariable=self.retry_var).pack(side="left")
        ttk.Label(retry_row, text="（连续 N 次都 fail 才算 fail）",
                  foreground="gray").pack(side="left", padx=8)

        # 飞书表格链接(可选,PASS时自动填写结果) — 不保存,每次手动填
        self.feishu_link_var = tk.StringVar(value="")
        ttk.Label(self._advanced_frame, text="飞书表格:").grid(row=4, column=0, sticky="e", padx=5, pady=4)
        feishu_row = ttk.Frame(self._advanced_frame)
        feishu_row.grid(row=4, column=1, sticky="ew", pady=4)
        ttk.Entry(feishu_row, textvariable=self.feishu_link_var,
                  font=("Consolas", 9)).pack(side="left", fill="x", expand=True)
        ttk.Label(feishu_row, text="(可选,PASS自动填写)",
                  foreground="gray").pack(side="left", padx=4)

        self.batch_frame.columnconfigure(1, weight=1)

        # === Python单文件配置区 ===
        self.python_frame = ttk.LabelFrame(
            container, text="Python单文件配置", padding=10
        )
        self.python_dir_var = tk.StringVar(
            value=saved.get("python_project_dir", DEFAULT_PYTHON_DIR)
        )
        self.python_script_var = tk.StringVar(
            value=saved.get("python_script_name", "")
        )
        self.python_json_var = tk.StringVar(
            value=saved.get("python_json_file", "")
        )
        self.python_resolved_var = tk.StringVar(value="")
        self.python_command_var = tk.StringVar(value="")
        self.python_lookup_var = tk.StringVar(
            value="输入脚本文件名后点击查找,开始时也会自动查找"
        )
        self._python_lookup_in_progress = False

        self._add_field(
            self.python_frame, 0, "Python工作目录:", self.python_dir_var
        )
        ttk.Label(self.python_frame, text="脚本文件名:").grid(
            row=1, column=0, sticky="e", padx=5, pady=4
        )
        script_row = ttk.Frame(self.python_frame)
        script_row.grid(row=1, column=1, sticky="ew", padx=5, pady=4)
        python_script_entry = ttk.Entry(
            script_row, textvariable=self.python_script_var
        )
        python_script_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(
            script_row,
            text="查找",
            width=8,
            command=self._start_python_lookup,
        ).pack(side="left", padx=(6, 0))
        python_script_entry.bind(
            "<Return>", lambda event: self._start_python_lookup()
        )
        self._add_field(
            self.python_frame, 2, "JSON配置:", self.python_json_var
        )
        self._add_field(
            self.python_frame, 3, "解析路径:", self.python_resolved_var
        )
        self._add_field(
            self.python_frame, 4, "执行命令:", self.python_command_var
        )
        ttk.Label(
            self.python_frame,
            textvariable=self.python_lookup_var,
            foreground="gray",
        ).grid(row=5, column=0, columnspan=2, sticky="w", padx=5, pady=4)
        self.python_frame.columnconfigure(1, weight=1)
        self.python_script_var.trace_add(
            "write", self._on_python_lookup_input_changed
        )
        self.python_json_var.trace_add(
            "write", self._on_python_lookup_input_changed
        )

        # 返回登录时恢复模式
        if initial_scripts:
            self.mode_var.set("batch")

        self._toggle_batch()

        # === 底部按钮 ===
        btn_frame = ttk.Frame(container)
        btn_frame.pack(fill="x", pady=(5, 0))
        ttk.Button(btn_frame, text="取消", width=12,
                   command=self._on_cancel).pack(side="right", padx=4)
        self.start_btn = ttk.Button(
            btn_frame,
            text="开始",
            width=12,
            style="Accent.TButton",
            command=self._on_connect,
        )
        self.start_btn.pack(side="right", padx=4)

        # 构建完成后再强制 apply 一次，确保所有 ttk 控件样式刷新
        self.top.update_idletasks()
        theme.apply(self.top)
        # 居中显示
        try:
            w = self.top.winfo_width()
            h = self.top.winfo_height()
            x = self.top.winfo_screenwidth() // 2 - w // 2
            y = self.top.winfo_screenheight() // 2 - h // 2
            self.top.geometry(f"+{max(0, x)}+{max(0, y)}")
        except tk.TclError:
            pass

    def _add_field(self, parent, row, label, var, show=None, values=None):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="e", padx=5, pady=4)
        kwargs = {"textvariable": var}
        if show:
            kwargs["show"] = show
        if values:
            combo = ttk.Combobox(parent, values=values, **kwargs)
            combo.grid(row=row, column=1, sticky="ew", padx=5, pady=4)
        else:
            entry = ttk.Entry(parent, **kwargs)
            entry.grid(row=row, column=1, sticky="ew", padx=5, pady=4)

    def _make_mode_card(self, parent, name, title, desc, enabled=True):
        """创建紧凑模式卡片,所有可用卡片共用一个选择变量。"""
        pal = theme.palette()
        card = tk.Frame(
            parent,
            bg=pal["card_bg"],
            relief="solid",
            bd=1,
            cursor="hand2" if enabled else "arrow",
            padx=9,
            pady=5,
        )
        tk.Label(
            card,
            text=title,
            bg=pal["card_bg"],
            fg=pal["fg"] if enabled else pal["muted"],
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")
        tk.Label(
            card,
            text=desc,
            bg=pal["card_bg"],
            fg=pal["muted"],
            font=("Segoe UI", 8),
        ).pack(anchor="w")
        if enabled:
            card.bind("<Button-1>", lambda e, n=name: self._select_mode(n))
            for child in card.winfo_children():
                child.bind(
                    "<Button-1>", lambda e, n=name: self._select_mode(n)
                )
        self._mode_cards[name] = (card, enabled)
        card.pack(side="left", fill="x", expand=True, padx=3)
        return card

    def _select_mode(self, name):
        self.mode_var.set(name)
        self._refresh_mode_cards()
        self._toggle_batch()

    def _refresh_mode_cards(self):
        """刷新卡片选中态（高亮边框）"""
        pal = theme.palette()
        current = self.mode_var.get()
        for name, (card, enabled) in self._mode_cards.items():
            selected = enabled and name == current
            card.configure(
                bg=pal["card_bg"] if not selected else pal["hover"],
                highlightbackground=(
                    pal["accent"] if selected else pal["border"]
                ),
                highlightthickness=2 if selected else 1,
            )
            for child in card.winfo_children():
                child.configure(
                    bg=pal["card_bg"] if not selected else pal["hover"]
                )

    def _on_theme_change(self, *_):
        label = self.theme_var.get()
        for name in theme.THEME_NAMES:
            if theme.get_label(name) == label:
                theme.set_current(name)
                break
        theme.apply(self.top)
        self._refresh_mode_cards()

    @staticmethod
    def _set_icon(window):
        if getattr(sys, 'frozen', False):
            icon_path = os.path.join(os.path.dirname(sys.executable), "app_icon.ico")
        else:
            icon_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app_icon.ico")
        if os.path.exists(icon_path):
            try:
                window.iconbitmap(icon_path)
            except Exception:
                pass

    @staticmethod
    def _parse_feishu_link(link):
        """从飞书表格链接中解析出spreadsheet_token和sheet_id

        支持格式:
            https://xxx.feishu.cn/sheets/TOKEN?sheet=SHEET_ID
            https://xxx.feishu.cn/sheets/TOKEN
        """
        import re
        if not link:
            return "", ""
        # 提取 spreadsheet_token
        m = re.search(r"/sheets/([A-Za-z0-9]+)", link)
        token = m.group(1) if m else ""
        # 提取 sheet_id (从?sheet=参数)
        m2 = re.search(r"[?&]sheet=([A-Za-z0-9]+)", link)
        sheet_id = m2.group(1) if m2 else ""
        return token, sheet_id

    def _toggle_batch(self):
        self.batch_frame.pack_forget()
        self.python_frame.pack_forget()
        mode = self.mode_var.get()
        if mode == "batch":
            self.batch_frame.pack(fill="both", expand=True, pady=(0, 8))
        elif mode == "python_batch":
            self.python_frame.pack(fill="x", pady=(0, 8))
        if mode.startswith("python_"):
            self.dir_label.grid_remove()
            self.dir_entry.grid_remove()
        else:
            self.dir_label.grid()
            self.dir_entry.grid()
        self.top.update_idletasks()

    def _toggle_topo(self):
        """切换单机/组网模式显示"""
        if self._topo_mode.get() == "single":
            self._multi_frame.grid_forget()
            self._single_frame.grid(row=2, column=0, columnspan=2, sticky="ew", padx=0, pady=0)
        else:
            self._single_frame.grid_forget()
            self._multi_frame.grid(row=2, column=0, columnspan=2, sticky="ew", padx=0, pady=0)
        self.top.update_idletasks()

    def _refresh_dut_listbox(self):
        """刷新DUT设备列表显示"""
        self.dut_listbox.delete(0, tk.END)
        for dev in self._dut_devices:
            self.dut_listbox.insert(tk.END, f"{dev['role']}  {dev['ip']}")

    def _add_dut(self):
        """弹窗添加一台DUT设备"""
        dialog = tk.Toplevel(self.top)
        dialog.title("添加 DUT")
        dialog.resizable(False, False)
        dialog.transient(self.top)
        dialog.grab_set()
        self._set_icon(dialog)

        frame = ttk.Frame(dialog, padding=15)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="角色名:").grid(row=0, column=0, sticky="e", padx=5, pady=5)
        role_var = tk.StringVar(value=f"DUT{len(self._dut_devices) + 1}")
        ttk.Entry(frame, textvariable=role_var, width=20).grid(row=0, column=1, padx=5, pady=5)

        ttk.Label(frame, text="IP 地址:").grid(row=1, column=0, sticky="e", padx=5, pady=5)
        ip_var = tk.StringVar()
        ttk.Entry(frame, textvariable=ip_var, width=20).grid(row=1, column=1, padx=5, pady=5)

        def _confirm():
            role = role_var.get().strip()
            ip = ip_var.get().strip()
            if not role or not ip:
                return
            self._dut_devices.append({"role": role, "ip": ip})
            self._refresh_dut_listbox()
            dialog.destroy()

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=2, column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btn_frame, text="确定", command=_confirm).pack(side="left", padx=5)
        ttk.Button(btn_frame, text="取消", command=dialog.destroy).pack(side="left", padx=5)

        dialog.wait_window()

    def _remove_dut(self):
        """删除选中的DUT设备"""
        sel = self.dut_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        self._dut_devices.pop(idx)
        self._refresh_dut_listbox()

    def _on_python_lookup_input_changed(self, *_):
        if not hasattr(self, "python_resolved_var"):
            return
        self.python_resolved_var.set("")
        self.python_command_var.set("")

    def _start_python_lookup(self, start_after=False):
        """后台查找远程脚本,避免SSH连接阻塞Tk主线程。"""
        if self._python_lookup_in_progress:
            return
        project_dir = self.python_dir_var.get().strip()
        script_name = self.python_script_var.get().strip()
        json_file = self.python_json_var.get().strip()
        if not project_dir or not script_name or not json_file:
            messagebox.showwarning(
                "输入不完整",
                "请填写Python工作目录、脚本文件名和JSON配置",
                parent=self.top,
            )
            return
        try:
            normalized_name = normalize_script_name(script_name)
        except ValueError as exc:
            messagebox.showwarning("脚本名无效", str(exc), parent=self.top)
            return

        self._python_lookup_in_progress = True
        self.start_btn.config(state=tk.DISABLED)
        self.python_lookup_var.set("正在连接服务器并查找脚本...")

        def _worker():
            try:
                matches, config_exists = find_remote_python_scripts(
                    self.host_var.get().strip(),
                    self.user_var.get().strip(),
                    self.pass_var.get(),
                    project_dir,
                    normalized_name,
                    json_file,
                )
                error = None
            except Exception as exc:
                matches, config_exists, error = [], False, str(exc)
            try:
                self.top.after(
                    0,
                    lambda: self._finish_python_lookup(
                        matches, config_exists, error, json_file, start_after
                    ),
                )
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_python_lookup(
        self, matches, config_exists, error, json_file, start_after
    ):
        self._python_lookup_in_progress = False
        self.start_btn.config(state=tk.NORMAL)
        if error:
            self.python_lookup_var.set("查找失败")
            messagebox.showerror("远程查找失败", error, parent=self.top)
            return
        if not config_exists:
            self.python_lookup_var.set("JSON配置不存在")
            messagebox.showwarning(
                "JSON配置不存在",
                f"远程data/{json_file}不存在",
                parent=self.top,
            )
            return
        if not matches:
            self.python_lookup_var.set("未找到脚本")
            messagebox.showwarning(
                "未找到脚本",
                "在远程automation_python/tests目录下未找到该文件",
                parent=self.top,
            )
            return
        selected = matches[0]
        if len(matches) > 1:
            selected = self._choose_python_match(matches)
            if not selected:
                self.python_lookup_var.set("已取消路径选择")
                return
        self.python_resolved_var.set(selected)
        self.python_command_var.set(build_pytest_command(selected, json_file))
        self.python_lookup_var.set(f"已找到唯一脚本: {selected}")
        if start_after and self.mode_var.get() == "python_batch":
            self._finalize_connect()

    def _choose_python_match(self, matches):
        """同名脚本超过一个时要求用户明确选择。"""
        dialog = tk.Toplevel(self.top)
        dialog.title("选择Python脚本路径")
        dialog.transient(self.top)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="发现多个同名脚本,请选择:").pack(anchor="w")
        listbox = tk.Listbox(frame, width=90, height=min(10, len(matches)))
        listbox.pack(fill="both", expand=True, pady=8)
        for match in matches:
            listbox.insert(tk.END, match)
        listbox.selection_set(0)
        result = {"value": ""}

        def _confirm():
            selection = listbox.curselection()
            if selection:
                result["value"] = listbox.get(selection[0])
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(
            side="right", padx=4
        )
        ttk.Button(buttons, text="确定", command=_confirm).pack(
            side="right", padx=4
        )
        self.top.wait_window(dialog)
        return result["value"]

    def validate_fields(self):
        empty = []
        values = {
            "host": self.host_var.get(),
            "user": self.user_var.get(),
            "password": self.pass_var.get(),
        }
        if self.mode_var.get() in ("monitor", "batch"):
            values["monitor_dir"] = self.dir_var.get()
        for key, val in values.items():
            if not val.strip():
                empty.append(self.FIELD_LABELS[key])
        return empty

    def _on_connect(self):
        empty = self.validate_fields()
        if empty:
            messagebox.showwarning(
                "输入不完整",
                f"请填写以下字段:{', '.join(empty)}",
                parent=self.top,
            )
            return
        if self.mode_var.get() == "python_batch":
            self._start_python_lookup(start_after=True)
            return
        self._finalize_connect()

    def _finalize_connect(self):
        empty = self.validate_fields()
        if empty:
            messagebox.showwarning("输入不完整", f"请填写以下字段：{', '.join(empty)}")
            return

        mode = self.mode_var.get()
        if mode == "batch":
            if not self.dut_var.get().strip():
                messagebox.showwarning("输入不完整", "请填写 DUT 名称")
                return

        self._result = {
            "host": self.host_var.get().strip(),
            "user": self.user_var.get().strip(),
            "password": self.pass_var.get(),
            "monitor_dir": (
                self.python_dir_var.get().strip()
                if mode == "python_batch"
                else self.dir_var.get().strip()
            ),
            "mode": mode,
            "popup": self.popup_var.get(),
        }
        if mode == "batch":
            self._result["dut_name"] = self.dut_var.get().strip()
            # 根据拓扑模式构建设备列表
            if self._topo_mode.get() == "single":
                ip = self.dut_ip_var.get().strip()
                self._result["dut_devices"] = [{"role": "DUT1", "ip": ip}] if ip else []
                self._result["dut_ip"] = ip
            else:
                self._result["dut_devices"] = self._dut_devices
                self._result["dut_ip"] = self._dut_devices[0]["ip"] if self._dut_devices else ""
            self._result["dut_user"] = self.dut_user_var.get().strip()
            self._result["dut_pass"] = self.dut_pass_var.get()
            self._result["automation_cmd"] = self.cmd_var.get().strip()
            self._result["scripts"] = []
            try:
                self._result["max_retry"] = max(1, int(self.retry_var.get()))
            except (ValueError, tk.TclError):
                self._result["max_retry"] = MAX_RETRY
            # 解析飞书表格链接
            feishu_link = self.feishu_link_var.get().strip()
            fs_token, fs_sheet = self._parse_feishu_link(feishu_link)
            self._result["feishu_spreadsheet_token"] = fs_token
            self._result["feishu_sheet_id"] = fs_sheet
        elif mode == "python_batch":
            resolved_path = self.python_resolved_var.get().strip()
            if not resolved_path:
                messagebox.showwarning(
                    "脚本尚未解析",
                    "请先查找并确认远程Python脚本路径",
                    parent=self.top,
                )
                return
            self._result["python_project_dir"] = (
                self.python_dir_var.get().strip()
            )
            self._result["python_script_name"] = (
                self.python_script_var.get().strip()
            )
            self._result["python_script_path"] = resolved_path
            self._result["python_json_file"] = (
                self.python_json_var.get().strip()
            )
            self._result["python_command"] = (
                self.python_command_var.get().strip()
            )
            self._result["scripts"] = [resolved_path]

        try:
            saved_retry = max(1, int(self.retry_var.get()))
        except (ValueError, tk.TclError):
            saved_retry = MAX_RETRY

        # 更新历史记录（最近 10 条，去重）
        def _push_history(history, value):
            if not value:
                return history
            items = [v for v in history if v != value]
            items.insert(0, value)
            return items[:10]

        host_v = self.host_var.get().strip()
        user_v = self.user_var.get().strip()
        hosts = _push_history(self._history_hosts, host_v)
        users = _push_history(self._history_users, user_v)

        _save_settings({
            "host": self.host_var.get().strip(),
            "user": self.user_var.get().strip(),
            "password": self.pass_var.get(),
            "monitor_dir": self.dir_var.get().strip(),
            "dut_name": self.dut_var.get().strip(),
            "topo_mode": self._topo_mode.get(),
            "dut_devices": self._dut_devices,
            "dut_ip": self.dut_ip_var.get().strip(),
            "dut_user": self.dut_user_var.get().strip(),
            "dut_pass": self.dut_pass_var.get(),
            "automation_cmd": self.cmd_var.get().strip(),
            "max_retry": saved_retry,
            "python_project_dir": self.python_dir_var.get().strip(),
            "python_script_name": self.python_script_var.get().strip(),
            "python_json_file": self.python_json_var.get().strip(),
            "last_mode": mode,
            "theme": theme.get_current(),
            "history_hosts": hosts,
            "history_users": users,
        })

        self.top.destroy()

    def _on_cancel(self):
        self._result = None
        self.top.destroy()

    @property
    def result(self):
        return self._result


def show_login(initial_scripts=None):
    root = tk.Tk()
    root.withdraw()
    # 先应用主题到根窗口，让 sv-ttk 资源（样式/字体）在创建 Toplevel 前就绪
    saved = _load_settings()
    theme.set_current(saved.get("theme", "light"))
    theme.apply(root)

    dlg = LoginDialog(root, initial_scripts=initial_scripts)

    # 启动后台版本检查(延迟100ms,确保主循环已启动)
    # 注意: 必须用root.after(),不能用dlg.top.after(),因为after()必须在创建窗口的线程中调用
    from ..integrations.updater import check_update
    root.after(100, lambda: check_update(dlg.top, root))

    root.wait_window(dlg.top)
    result = dlg.result
    root.destroy()
    return result
