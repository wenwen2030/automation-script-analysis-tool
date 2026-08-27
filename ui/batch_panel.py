"""批量跑模式的 GUI 控制面板"""

import os
import time
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
import tkinter as tk
import tkinter.ttk as ttk
from tkinter import messagebox
import paramiko

from .. import theme
from .analysis_dialog import AnalysisDialog
from ..config import MAX_RETRY, FEISHU_KB_URL, APP_VERSION
from ..execution.monitor import monitor
from .ssh_terminal import SshTerminal, SshTerminalContainer
from ..utils import get_data_dir, show_popup
from ..ssh_utils import get_ssh_client


class BatchControlPanel:
    """批量跑模式的 GUI 控制面板，执行期间保持可交互"""

    def __init__(self, host, user, password, monitor_dir, popup_enabled,
                 automation_cmd, dut_name, initial_scripts,
                 dut_ip="", dut_user="admin", dut_pass="pica8", max_retry=MAX_RETRY,
                 dut_devices=None, feishu_spreadsheet_token="", feishu_sheet_id="",
                 editable_scripts=True, panel_title="批量跑控制面板",
                 result_store_name="last_results.json"):
        self.host = host
        self.user = user
        self.password = password
        self.monitor_dir = monitor_dir
        self.popup_enabled = popup_enabled
        self.automation_cmd = automation_cmd
        self.dut_name = dut_name
        self.dut_devices = dut_devices or []
        self.dut_ip = dut_ip
        self.dut_user = dut_user
        self.dut_pass = dut_pass
        self.max_retry = max(1, int(max_retry))
        self.feishu_spreadsheet_token = feishu_spreadsheet_token
        self.feishu_sheet_id = feishu_sheet_id
        self.editable_scripts = editable_scripts
        self.panel_title = panel_title
        self.result_store_name = result_store_name

        self.stop_event = threading.Event()
        self.worker_thread = None
        self.summary = []
        self.current_start_time = None
        self.timer_id = None
        self.current_script_name = None
        self.picos_upgrade_dialog = None

        # 返回上一界面标记，由 __main__ 检测
        self.go_back = False
        # 关闭时当前的脚本列表快照（供返回登录界面后恢复）
        self.current_scripts = list(initial_scripts)
        self._script_status = {}  # 脚本名 -> waiting/running/pass/fail/unsupported/stopped

        self._build_gui(initial_scripts)

    def _build_gui(self, initial_scripts):
        self.root = tk.Tk()
        self.root.title(self.panel_title)
        self.root.geometry("1400x800")
        self.root.resizable(True, True)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._set_icon(self.root)

        # 应用主题（来自登录界面保存的设置）
        theme.apply(self.root)
        pal = theme.palette()

        # 顶部状态栏
        header = ttk.Frame(self.root, padding=(15, 10))
        header.pack(fill="x")

        self.status_var = tk.StringVar(value="● 就绪")
        status_label = ttk.Label(header, textvariable=self.status_var,
                                 font=("Segoe UI", 11, "bold"))
        status_label.pack(side="left")

        self.current_var = tk.StringVar(value="")
        ttk.Label(header, textvariable=self.current_var,
                  foreground=theme.color("accent"), font=("Segoe UI", 9)).pack(side="left", padx=15)

        # 主题切换 + 弹窗通知
        theme_frame = ttk.Frame(header)
        theme_frame.pack(side="right")

        self.popup_var = tk.BooleanVar(value=self.popup_enabled)
        ttk.Checkbutton(theme_frame, text="弹窗通知",
                        variable=self.popup_var,
                        command=self._on_popup_toggle).pack(side="left", padx=(0, 12))

        ttk.Label(theme_frame, text="主题:").pack(side="left", padx=(0, 4))
        self.theme_var = tk.StringVar(value=theme.get_label())
        ttk.Combobox(theme_frame, textvariable=self.theme_var,
                     values=[theme.get_label(n) for n in theme.THEME_NAMES],
                     width=10, state="readonly"
                     ).pack(side="left")
        self.theme_var.trace_add("write", self._on_theme_change)

        # 顶部菜单栏（文件/工具/设置/帮助）—— 需在 popup_var/theme_var 创建后挂载
        self._build_menu()

        # === 底部统一状态栏（先 pack，保证在控制按钮下方）===
        status_bar = ttk.Frame(self.root, padding=(15, 2))
        status_bar.pack(side="bottom", fill="x")
        self.sb_status_var = tk.StringVar(value="就绪")
        ttk.Label(status_bar, textvariable=self.sb_status_var,
                  font=("Segoe UI", 9, "bold")).pack(side="left")
        self.sb_info_var = tk.StringVar(
            value=f"服务器: {self.host}  用户: {self.user}  "
                  f"主题: {theme.get_label()}  v{APP_VERSION}")
        ttk.Label(status_bar, textvariable=self.sb_info_var,
                  foreground=pal["muted"]).pack(side="right")

        # === 底部固定控制按钮区（在 paned 之外，永远可见）===
        ctrl_frame = ttk.Frame(self.root, padding=(15, 8))
        ctrl_frame.pack(side="bottom", fill="x")
        self.start_btn = ttk.Button(ctrl_frame, text="▶  开始执行", width=14,
                                    style="Accent.TButton", command=self._start)
        self.start_btn.pack(side="left", padx=5)
        self.stop_btn = ttk.Button(ctrl_frame, text="■  停止", width=12,
                                   command=self._stop, state=tk.DISABLED)
        self.stop_btn.pack(side="left", padx=5)
        self.back_btn = ttk.Button(ctrl_frame, text="←  返回登录", width=14,
                                   command=self._on_back)
        self.back_btn.pack(side="right", padx=5)

        # === 主布局：左右分割 ===
        # 左侧：上=待执行脚本列表，下=执行结果
        # 右侧：Notebook（执行日志 / SSH 终端）
        main_paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        main_paned.pack(padx=12, pady=(0, 8), fill="both", expand=True)
        self.main_paned = main_paned
        main_paned.bind("<ButtonRelease-1>", self._save_sash_position)

        # 设置整窗最小尺寸，避免拖太小让按钮被遮住
        self.root.minsize(900, 560)

        # ---- 左侧上下分割 ----
        left_paned = ttk.PanedWindow(main_paned, orient=tk.VERTICAL)

        # 左上：待执行脚本列表
        list_title = (
            "  待执行脚本（可拖拽排序）  "
            if self.editable_scripts
            else "  待执行脚本  "
        )
        list_frame = ttk.LabelFrame(left_paned, text=list_title, padding=8)

        lb_frame = ttk.Frame(list_frame)
        lb_frame.pack(fill="both", expand=True)
        self.script_listbox = tk.Listbox(
            lb_frame, height=10, selectmode=tk.SINGLE,
            bg=pal["bg"], fg=pal["fg"],
            selectbackground=pal["select_bg"], selectforeground=pal["select_fg"],
            borderwidth=1, relief="solid", highlightthickness=0,
            font=("Consolas", 9),
        )
        scrollbar = ttk.Scrollbar(lb_frame, orient=tk.VERTICAL, command=self.script_listbox.yview)
        self.script_listbox.config(yscrollcommand=scrollbar.set)
        self.script_listbox.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="left", fill="y")

        for s in initial_scripts:
            self.script_listbox.insert(tk.END, s)

        # 绑定拖拽事件
        self.script_listbox.bind("<Button-1>", self._on_drag_start)
        self.script_listbox.bind("<B1-Motion>", self._on_drag_motion)
        self.script_listbox.bind("<ButtonRelease-1>", self._on_drag_release)
        self._drag_data = {"y": 0, "index": None, "dragging": False}

        input_frame = ttk.Frame(list_frame)
        if self.editable_scripts:
            input_frame.pack(fill="x", pady=(8, 3))
        # 按钮列先 pack 在右边，固定宽度；输入框填充剩余
        btn_col = ttk.Frame(input_frame)
        btn_col.pack(side="right", padx=4)
        ttk.Button(btn_col, text="批量添加", width=10, command=self._add_scripts).pack(pady=1, fill="x")
        ttk.Button(btn_col, text="删除选中", width=10, command=self._del_script).pack(pady=1, fill="x")
        ttk.Button(btn_col, text="清空列表", width=10, command=self._clear_scripts).pack(pady=1, fill="x")
        self.script_input_text = tk.Text(
            input_frame, height=3,
            bg=pal["bg"], fg=pal["fg"],
            insertbackground=pal["fg"],
            borderwidth=1, relief="solid", highlightthickness=0,
            font=("Consolas", 9),
        )
        self.script_input_text.pack(side="left", padx=2, fill="both", expand=True)

        move_frame = ttk.Frame(list_frame)
        if self.editable_scripts:
            move_frame.pack(pady=4)
        ttk.Button(move_frame, text="↑ 上移", width=10, command=self._move_up).pack(side="left", padx=5)
        ttk.Button(move_frame, text="↓ 下移", width=10, command=self._move_down).pack(side="left", padx=5)

        left_paned.add(list_frame, weight=1)

        # 左下：执行结果面板
        result_frame = ttk.LabelFrame(left_paned, text="  执行结果  ", padding=8)

        tree_container = ttk.Frame(result_frame)
        tree_container.pack(fill="both", expand=True)

        columns = ("script", "result", "duration")
        self.result_tree = ttk.Treeview(tree_container, columns=columns, show="headings", height=10)
        self.result_tree.heading("script", text="脚本名")
        self.result_tree.heading("result", text="结果")
        self.result_tree.heading("duration", text="耗时")
        self.result_tree.column("script", width=180, minwidth=100)
        self.result_tree.column("result", width=95, minwidth=80, anchor="center")
        self.result_tree.column("duration", width=70, minwidth=50, anchor="center")

        # 状态颜色在 _configure_colors 中按主题统一配置
        self._configure_colors()

        res_scrollbar = ttk.Scrollbar(tree_container, orient=tk.VERTICAL, command=self.result_tree.yview)
        self.result_tree.config(yscrollcommand=res_scrollbar.set)
        self.result_tree.pack(side="left", fill="both", expand=True)
        res_scrollbar.pack(side="left", fill="y")

        # 右键菜单：分析失败原因 / 复制脚本名 / 删除选中
        self.result_menu = tk.Menu(self.result_tree, tearoff=0)
        self.result_menu.add_command(label="复制脚本名", command=self._copy_script_name)
        self.result_menu.add_command(label="分析失败原因...", command=self._analyze_selected)
        self.result_menu.add_separator()
        self.result_menu.add_command(label="删除选中", command=self._delete_selected_results)
        self.result_tree.bind("<Button-3>", self._show_result_menu)
        # 双击直接分析
        self.result_tree.bind("<Double-1>", lambda e: self._analyze_selected())
        # Delete 键删除选中结果
        self.result_tree.bind("<Delete>", lambda e: self._delete_selected_results())

        self.stats_var = tk.StringVar(
            value="PASS: 0 (0%)    FAIL: 0    UNSUPPORTED: 0    总计: 0"
        )
        progress_row = ttk.Frame(result_frame)
        progress_row.pack(pady=(6, 0), fill="x")
        self.pass_progress = ttk.Progressbar(progress_row, maximum=100, value=0)
        self.pass_progress.pack(side="left", fill="x", expand=True)
        stats_frame = ttk.Frame(result_frame)
        stats_frame.pack(pady=(8, 0), fill="x")
        ttk.Label(stats_frame, textvariable=self.stats_var,
                  font=("Segoe UI", 9, "bold")).pack(side="left")
        self._stats_btn_clear = ttk.Button(stats_frame, text="清空结果",
                                           command=self._clear_results)
        self._stats_btn_clear.pack(side="right", padx=1)
        self._stats_btn_delete = ttk.Button(stats_frame, text="删除选中",
                                            command=self._delete_selected_results)
        self._stats_btn_delete.pack(side="right", padx=1)
        # 监听宽度变化,自适应按钮文字
        stats_frame.bind("<Configure>", self._adapt_stats_buttons)

        self.running_item_id = None

        left_paned.add(result_frame, weight=1)

        main_paned.add(left_paned, weight=1)
        # ---- 右侧：Notebook（执行日志 + SSH 终端） ----
        right_frame = ttk.Frame(main_paned)

        self.bottom_nb = ttk.Notebook(right_frame)
        self.bottom_nb.pack(fill="both", expand=True, padx=4, pady=4)

        # 执行日志标签页
        log_tab = ttk.Frame(self.bottom_nb, padding=4)
        self.log_text = tk.Text(
            log_tab, wrap=tk.WORD,
            bg=theme.color("terminal_bg"), fg=theme.color("fg"),
            font=("Consolas", 9), state=tk.DISABLED,
            insertbackground=theme.color("fg"),
            borderwidth=0, highlightthickness=0,
        )
        log_scrollbar = ttk.Scrollbar(log_tab, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.config(yscrollcommand=log_scrollbar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scrollbar.pack(side="left", fill="y")


        self.bottom_nb.add(log_tab, text="  执行日志  ")

        # SSH 终端标签页（支持多开）
        self.ssh_terminal = SshTerminalContainer(
            self.bottom_nb,
            default_host=self.dut_ip,
            default_user=self.dut_user,
            default_pass=self.dut_pass,
        )
        self.bottom_nb.add(self.ssh_terminal, text="  SSH 终端  ")

        main_paned.add(right_frame, weight=3)

        # 构建完成后再强制 apply 一次，确保所有 ttk 控件样式刷新
        self.root.update_idletasks()
        theme.apply(self.root)

        # tag 颜色必须在 theme apply 之后统一配置，否则会被主题覆盖
        self._configure_colors()

        # 分割线按比例（左右 2:5，或用户保存值）：窗口完成布局后应用两次，确保生效
        self.root.after(300, self._apply_sash_ratio)
        self.root.after(1200, self._apply_sash_ratio)
        # 恢复上次的执行结果
        self._load_results()

    # ---- 菜单栏 ----

    def _build_menu(self):
        menubar = tk.Menu(self.root)

        m_file = tk.Menu(menubar, tearoff=0)
        m_file.add_command(label="打开本地数据目录", command=self._open_data_dir)
        m_file.add_command(label="保存结果", command=self._save_results)
        menubar.add_cascade(label="文件(F)", menu=m_file)

        m_tool = tk.Menu(menubar, tearoff=0)
        m_tool.add_command(label="一键上传日志到服务器", accelerator="Ctrl+U",
                           command=self._open_upload)
        m_tool.add_command(label="PicOS版本升级...", command=self._open_picos_upgrade)
        m_tool.add_command(label="比对飞书生成重跑清单", command=self._open_compare_rounds)
        m_tool.add_command(label="失败分析", command=self._open_failure_analysis)
        m_tool.add_separator()
        m_tool.add_command(label="汇总报告", command=self._open_summary_report)
        m_tool.add_command(label="知识库管理", command=self._open_kb_manager)
        menubar.add_cascade(label="工具(T)", menu=m_tool)

        m_set = tk.Menu(menubar, tearoff=0)
        m_set.add_checkbutton(label="弹窗通知", variable=self.popup_var,
                              command=self._on_popup_toggle)
        m_theme = tk.Menu(m_set, tearoff=0)
        m_theme.add_radiobutton(label="亮色", variable=self.theme_var, value="light")
        m_theme.add_radiobutton(label="暗色", variable=self.theme_var, value="dark")
        m_set.add_cascade(label="主题", menu=m_theme)
        menubar.add_cascade(label="设置(S)", menu=m_set)

        m_help = tk.Menu(menubar, tearoff=0)
        m_help.add_command(label="关于", command=self._show_about)
        m_help.add_command(label="快捷键说明", command=self._show_shortcuts)
        menubar.add_cascade(label="帮助(H)", menu=m_help)

        self.root.config(menu=menubar)
        self.root.bind("<Control-u>", lambda e: self._open_upload())

    def _open_data_dir(self):
        """打开本地运行时数据目录(data/)"""
        try:
            os.startfile(str(get_data_dir()))
        except Exception as e:
            messagebox.showerror("打开失败", str(e), parent=self.root)

    def _open_upload(self):
        """打开一键上传日志对话框"""
        from .upload_dialog import UploadDialog
        UploadDialog(self.root)

    def _open_picos_upgrade(self):
        """打开PicOS版本升级对话框."""
        from .picos_upgrade_dialog import PicOSUpgradeDialog
        existing = self.picos_upgrade_dialog
        if existing and not existing.closed:
            try:
                existing.win.deiconify()
                existing.win.lift()
                existing.win.focus_force()
                return
            except tk.TclError:
                self.picos_upgrade_dialog = None
        devices = self.dut_devices
        if not devices and self.dut_ip:
            devices = [{"role": "DUT1", "ip": self.dut_ip}]
        if not devices:
            messagebox.showwarning(
                "未配置交换机", "请先在登录界面配置至少一台DUT设备", parent=self.root
            )
            return
        self.picos_upgrade_dialog = PicOSUpgradeDialog(
            self.root,
            devices=devices,
            dut_user=self.dut_user,
            dut_password=self.dut_pass,
            log_callback=self.log,
        )

    def _open_compare_rounds(self):
        """打开飞书跨轮比对，确认后把重跑清单填入待执行脚本列表"""
        from .compare_dialog import CompareRoundsDialog
        dlg = CompareRoundsDialog(self.root)
        self.root.wait_window(dlg)
        rerun = getattr(dlg, "selected_scripts", [])
        if not rerun:
            return

        self._clear_scripts()
        existing = set()
        for item in rerun:
            name = (item.get("script") or "").strip()
            if name and name not in existing:
                self.script_listbox.insert(tk.END, name)
                existing.add(name)
        self.current_scripts = list(self.script_listbox.get(0, tk.END))

        self.log(f"已从飞书比对载入 {len(rerun)} 个重跑脚本到待执行列表", "success")
        reasons = "；".join(f"{x['script']}({x['reason']})" for x in rerun)
        if len(reasons) > 600:
            reasons = reasons[:600] + "..."
        self.log(f"重跑原因: {reasons}", "info")

    def _open_failure_analysis(self):
        """打开失败分析窗口（从左侧日志列表选择脚本）"""
        AnalysisDialog(
            parent=self.root,
            host=self.host,
            user=self.user,
            password=self.password,
            monitor_dir=self.monitor_dir,
            script_name="",
            auto_analyze=False,
        )

    def _open_kb_manager(self):
        """打开飞书脚本分析知识库(网页)"""
        webbrowser.open(FEISHU_KB_URL)

    def _show_about(self):
        messagebox.showinfo(
            "关于",
            "Monitor Tool - PicOS自动化测试脚本监控工具\n\n"
            "批量跑 / 监控 / 日志分析 / AI 分析 / 知识库匹配",
            parent=self.root,
        )

    def _show_shortcuts(self):
        messagebox.showinfo(
            "快捷键说明",
            "Ctrl+U  一键上传日志到服务器\n"
            "Ctrl+F  分析窗口内搜索日志\n"
            "Ctrl+S  分析窗口内保存/导出\n"
            "Ctrl+R  分析窗口内重新分析\n"
            "Ctrl+1~5  分析窗口切换标签页",
            parent=self.root,
        )

    def _on_popup_toggle(self):
        self.popup_enabled = self.popup_var.get()

    def _on_theme_change(self, *_):
        label = self.theme_var.get()
        for name in theme.THEME_NAMES:
            if theme.get_label(name) == label:
                theme.set_current(name)
                break
        theme.apply(self.root)
        pal = theme.palette()
        for widget in (self.script_listbox, self.script_input_text):
            widget.configure(
                bg=pal["bg"], fg=pal["fg"],
                selectbackground=pal["select_bg"],
                selectforeground=pal["select_fg"],
            )
        self._configure_colors()
        try:
            self.sb_info_var.set(
                f"服务器: {self.host}  用户: {self.user}  "
                f"主题: {theme.get_label()}  v{APP_VERSION}")
        except tk.TclError:
            pass

    def _apply_sash_ratio(self, event=None):
        """窗口完成布局/缩放后，将分割线设为目标比例（2:5 或用户保存值）"""
        try:
            w = self.main_paned.winfo_width()
            if w < 100:
                return
            saved = self._load_sash_position()
            target = int(saved) if saved else int(w * 2 / 7)
            self.main_paned.sashpos(0, target)
        except Exception:
            pass

    def _ui_settings_path(self):
        import os
        return os.path.join(str(get_data_dir()), "ui_settings.json")

    def _load_sash_position(self):
        """读取上次保存的分割线位置"""
        try:
            import json
            with open(self._ui_settings_path(), "r", encoding="utf-8") as f:
                return json.load(f).get("sash_pos", 0)
        except Exception:
            return 0

    def _save_sash_position(self, event=None):
        """保存当前分割线位置（保留其他 UI 设置，如不再提醒标记）"""
        try:
            import json
            settings = self._load_ui_settings()
            settings["sash_pos"] = int(self.main_paned.sashpos(0))
            with open(self._ui_settings_path(), "w", encoding="utf-8") as f:
                json.dump(settings, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _mark_script_status(self, script_name, status):
        """记录脚本状态并刷新待执行列表着色"""
        if not script_name:
            return
        self._script_status[script_name] = status
        self._apply_listbox_status()

    def _apply_listbox_status(self):
        """按状态给待执行脚本列表着色（等待/运行中/通过/失败/停止）"""
        pal = theme.palette()
        colors = {
            "waiting": pal["fg"],
            "running": pal["accent"],
            "pass": pal["success"],
            "fail": pal["danger"],
            "unsupported": pal["warning"],
            "stopped": pal["muted"],
        }
        try:
            for i, name in enumerate(self.script_listbox.get(0, tk.END)):
                status = self._script_status.get(name, "waiting")
                self.script_listbox.itemconfig(
                    i, foreground=colors.get(status, pal["fg"]))
        except tk.TclError:
            pass

    def _configure_colors(self):
        """按当前主题配置非 ttk 控件与 tag 颜色（主题切换时重新调用）"""
        pal = theme.palette()
        try:
            self.log_text.configure(bg=theme.color("terminal_bg"), fg=pal["fg"],
                                    insertbackground=pal["fg"])
            self.log_text.tag_configure("info", foreground=pal["fg"])
            self.log_text.tag_configure("success", foreground=theme.color("success"))
            self.log_text.tag_configure("error", foreground=theme.color("danger"))
            self.log_text.tag_configure("highlight", foreground=theme.color("accent"))
        except (tk.TclError, AttributeError):
            pass
        self.result_tree.tag_configure("pass", foreground=theme.color("success"))
        self.result_tree.tag_configure("fail", foreground=theme.color("danger"))
        self.result_tree.tag_configure("unsupported", foreground=theme.color("warning"))
        self.result_tree.tag_configure("running", foreground=theme.color("accent"))
        self.result_tree.tag_configure("stopped", foreground=theme.color("muted"))

    def _show_result_menu(self, event):
        """右键执行结果项时弹出菜单"""
        item = self.result_tree.identify_row(event.y)
        if not item:
            return
        self.result_tree.selection_set(item)
        try:
            self.result_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.result_menu.grab_release()

    def _copy_script_name(self):
        """复制选中行的脚本名到剪贴板"""
        sel = self.result_tree.selection()
        if not sel:
            return
        script_name = self.result_tree.set(sel[0], "script")
        if script_name:
            self.root.clipboard_clear()
            self.root.clipboard_append(script_name)

    def _analyze_selected(self):
        """分析当前选中行对应的脚本日志"""
        sel = self.result_tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先在执行结果中选中一行", parent=self.root)
            return
        item = sel[0]
        script_name = self.result_tree.set(item, "script")
        if not script_name:
            return
        # 弹出分析窗口（异步加载日志）
        AnalysisDialog(
            parent=self.root,
            host=self.host,
            user=self.user,
            password=self.password,
            monitor_dir=self.monitor_dir,
            script_name=script_name,
        )

    # ---- 列表操作 ----

    def log(self, msg, tag="info"):
        """向日志面板追加一行文本（线程安全）"""
        def _append():
            try:
                self.log_text.config(state=tk.NORMAL)
                self.log_text.insert(tk.END, msg + "\n", tag)
                self.log_text.see(tk.END)
                self.log_text.config(state=tk.DISABLED)
            except (tk.TclError, RuntimeError):
                pass
        try:
            self.root.after(0, _append)
        except (RuntimeError, tk.TclError):
            pass

    def _add_scripts(self):
        raw = self.script_input_text.get("1.0", tk.END)
        existing = set(self.script_listbox.get(0, tk.END))
        for line in raw.splitlines():
            name = line.strip()
            if name and name not in existing:
                self.script_listbox.insert(tk.END, name)
                existing.add(name)
        self.script_input_text.delete("1.0", tk.END)

    def _del_script(self):
        sel = self.script_listbox.curselection()
        if sel:
            self.script_listbox.delete(sel[0])

    def _clear_scripts(self):
        self.script_listbox.delete(0, tk.END)

    def _move_up(self):
        sel = self.script_listbox.curselection()
        if sel and sel[0] > 0:
            idx = sel[0]
            text = self.script_listbox.get(idx)
            self.script_listbox.delete(idx)
            self.script_listbox.insert(idx - 1, text)
            self.script_listbox.selection_set(idx - 1)

    def _move_down(self):
        sel = self.script_listbox.curselection()
        if sel and sel[0] < self.script_listbox.size() - 1:
            idx = sel[0]
            text = self.script_listbox.get(idx)
            self.script_listbox.delete(idx)
            self.script_listbox.insert(idx + 1, text)
            self.script_listbox.selection_set(idx + 1)

    def _on_drag_start(self, event):
        """开始拖拽"""
        clicked_index = self.script_listbox.nearest(event.y)
        
        # 只有点击在有效项上才启动拖拽
        if 0 <= clicked_index < self.script_listbox.size():
            self._drag_data["index"] = clicked_index
            self._drag_data["y"] = event.y
            self._drag_data["dragging"] = False  # 还没开始真正拖拽
        else:
            self._drag_data["index"] = None

    def _on_drag_motion(self, event):
        """拖拽中 - 提供视觉反馈"""
        if self._drag_data["index"] is None:
            return
        
        # 判断是否真的在拖拽(移动距离>5像素才算拖拽,避免误触)
        if not self._drag_data["dragging"]:
            if abs(event.y - self._drag_data["y"]) > 5:
                self._drag_data["dragging"] = True
        
        if self._drag_data["dragging"]:
            # 改变鼠标样式
            self.script_listbox.config(cursor="hand2")
            
            # 高亮当前悬停位置
            hover_index = self.script_listbox.nearest(event.y)
            if 0 <= hover_index < self.script_listbox.size():
                # 清除之前的选择,高亮当前项
                self.script_listbox.selection_clear(0, tk.END)
                self.script_listbox.selection_set(hover_index)

    def _on_drag_release(self, event):
        """拖拽释放"""
        if self._drag_data["index"] is None:
            return
        
        # 只有真正拖拽了才执行移动
        if self._drag_data["dragging"]:
            try:
                new_index = self.script_listbox.nearest(event.y)
                old_index = self._drag_data["index"]
                
                # 边界检查: 确保new_index在有效范围内
                if 0 <= new_index < self.script_listbox.size() and new_index != old_index:
                    # 移动项目
                    text = self.script_listbox.get(old_index)
                    self.script_listbox.delete(old_index)
                    self.script_listbox.insert(new_index, text)
                    self.script_listbox.selection_set(new_index)
                    
                    # 记录日志,让用户知道发生了什么
                    self.log(f"脚本 '{text}' 已从位置 {old_index+1} 移动到 {new_index+1}", "info")
            except tk.TclError:
                # 窗口关闭时可能抛出TclError,忽略
                pass
        
        # 重置
        self._drag_data = {"y": 0, "index": None, "dragging": False}
        try:
            self.script_listbox.config(cursor="")
        except tk.TclError:
            pass

    # ---- 执行控制 ----

    def _start(self):
        self.stop_event.clear()
        self.summary = []
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.status_var.set("● 执行中...")
        self.sb_status_var.set("执行中...")
        self._script_status = {s: "waiting" for s in self.script_listbox.get(0, tk.END)}
        self._apply_listbox_status()
        self.worker_thread = threading.Thread(target=self._batch_worker, daemon=True)
        self.worker_thread.start()
        self._poll_worker()

    def _stop(self):
        if not messagebox.askyesno("确认停止", "将终止脚本并恢复交换机配置，确定吗？"):
            return
        self.stop_event.set()
        self.status_var.set("○ 正在停止...")
        self.sb_status_var.set("正在停止...")
        self.stop_btn.config(state=tk.DISABLED)
        threading.Thread(target=self._kill_remote, daemon=True).start()

    def _kill_remote(self):
        """停止按钮触发：kill 远程进程 + 恢复交换机"""
        script_name = self.current_script_name
        self._cleanup_and_restore(script_name)

    def _cleanup_and_restore(self, script_name=None):
        """清理远程进程并恢复交换机初始配置（可在任意线程调用）"""
        # 1. 终止远程服务器上的脚本进程
        if script_name:
            try:
                client = paramiko.SSHClient()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                client.connect(self.host, username=self.user, password=self.password, timeout=10)
                kill_cmd = f"pkill -f '{self.dut_name} {script_name}'"
                client.exec_command(kill_cmd)
                time.sleep(1)
                kill_cmd2 = f"pkill -9 -f '{self.dut_name} {script_name}'"
                client.exec_command(kill_cmd2)
                client.close()
                self.log(f"已终止远程进程: {script_name}", "highlight")
            except Exception as e:
                self.log(f"终止远程进程失败: {e}", "error")

        # 2. SSH 到交换机恢复初始配置
        if not self.dut_devices:
            self.log("未配置 DUT 设备，跳过交换机配置恢复")
            return

        def _restore_one(dev):
            """恢复单台设备配置，返回 (label, ok: bool)。"""
            role = dev.get("role", "DUT")
            ip = dev.get("ip", "")
            label = f"{role}({ip})"
            try:
                self.log(f"正在连接 {role}({ip}) 恢复配置...", "highlight")
                dut_client = get_ssh_client(ip, self.dut_user, self.dut_pass, timeout=15)
                shell = dut_client.invoke_shell(width=200, height=50)
                time.sleep(1)
                if shell.recv_ready():
                    shell.recv(65535)

                shell.send("configure\n")
                time.sleep(2)
                shell.send("load override /cftmp/pica_startup.boot\n")
                time.sleep(5)
                shell.send("commit\n")

                # 轮询等待 commit 完成并检查结果
                output = b""
                deadline = time.time() + 30
                commit_ok = False
                while time.time() < deadline:
                    if shell.recv_ready():
                        output += shell.recv(65535)
                    output_str = output.decode('utf-8', errors='replace')
                    if "Commit OK" in output_str:
                        commit_ok = True
                        break
                    if "Error" in output_str or "Failed" in output_str:
                        break
                    time.sleep(1)

                # 兜底读取剩余输出
                time.sleep(1)
                while shell.recv_ready():
                    output += shell.recv(65535)
                output_str = output.decode('utf-8', errors='replace')
                self.log(f"{label} 输出: {output_str}")

                if commit_ok:
                    self.log(f"{label} 配置已恢复 \u2713", "success")
                else:
                    self.log(f"{label} commit 可能失败，请手动检查!", "error")

                shell.send("exit\n")
                time.sleep(1)
                # 连接由 ssh_utils 连接池管理，不手动关闭
                return label, commit_ok
            except Exception as e:
                self.log(f"{label} 配置恢复失败: {e}", "error")
                return label, False

        # 过滤掉没有 ip 的设备
        valid_devices = [d for d in self.dut_devices if d.get("ip", "")]
        ok_list = []
        fail_list = []

        if len(valid_devices) <= 1:
            # 单设备直接串行，避免线程池开销
            for dev in valid_devices:
                label, ok = _restore_one(dev)
                (ok_list if ok else fail_list).append(label)
        else:
            self.log(f"正在并行恢复 {len(valid_devices)} 台设备...", "highlight")
            with ThreadPoolExecutor(max_workers=len(valid_devices)) as executor:
                futures = {executor.submit(_restore_one, d): d for d in valid_devices}
                for future in as_completed(futures):
                    label, ok = future.result()
                    (ok_list if ok else fail_list).append(label)

        # 弹窗汇总配置恢复结果
        if ok_list or fail_list:
            parts = []
            if ok_list:
                parts.append(f"已恢复: {'、'.join(ok_list)}")
            if fail_list:
                parts.append(f"失败: {'、'.join(fail_list)}")
            msg = "\n".join(parts)
            if fail_list:
                self.root.after(0, lambda m=msg: messagebox.showwarning("配置恢复结果", m))
            else:
                self.root.after(0, lambda m=msg: messagebox.showinfo("配置恢复结果", m))

    def _poll_worker(self):
        if self.worker_thread and self.worker_thread.is_alive():
            self.root.after(500, self._poll_worker)
        else:
            self._stop_timer()
            self.start_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            if self.stop_event.is_set():
                self.status_var.set("⏹ 已停止")
            else:
                self.status_var.set("✓ 全部完成")
            self._log_summary()

    def _take_next_script(self):
        result = []
        event = threading.Event()
        def _pop():
            if self.script_listbox.size() > 0:
                name = self.script_listbox.get(0)
                self.script_listbox.delete(0)
                result.append(name)
            event.set()
        self.root.after(0, _pop)
        event.wait(timeout=5)
        return result[0] if result else None

    def _update_status(self, text):
        self.root.after(0, lambda: self.current_var.set(text))

    def _log_summary(self):
        """将汇总信息输出到日志面板"""
        self.log(f"\n{'='*50}", "highlight")
        self.log("批量执行汇总", "highlight")
        self.log(f"{'='*50}", "highlight")
        pass_count = unsupported_count = other_count = 0
        for i, (name, result, attempts) in enumerate(self.summary, 1):
            if result == "PASS":
                tag = "success"
                pass_count += 1
            elif result == "UNSUPPORTED":
                tag = "highlight"
                unsupported_count += 1
            else:
                tag = "error"
                other_count += 1
            self.log(f"  {i}. {name:<30} {result:<12} (第{attempts}次)", tag)
        self.log(f"{'='*50}", "highlight")
        self.log(
            f"总计: {len(self.summary)} 个脚本，PASS: {pass_count}，"
            f"UNSUPPORTED: {unsupported_count}，其他: {other_count}",
            "highlight",
        )

    # ---- 结果面板 ----

    def _add_running_item(self, script_name):
        event = threading.Event()
        def _add():
            item_id = self.result_tree.insert("", "end", values=(script_name, "运行中...", "0:00"), tags=("running",))
            self.running_item_id = item_id
            self.result_tree.see(item_id)
            self.current_start_time = time.time()
            self._start_timer()
            event.set()
        self.root.after(0, _add)
        event.wait(timeout=5)

    def _start_timer(self):
        if self.running_item_id and self.current_start_time:
            elapsed = int(time.time() - self.current_start_time)
            mins, secs = divmod(elapsed, 60)
            hours, mins = divmod(mins, 60)
            time_str = f"{hours}:{mins:02d}:{secs:02d}" if hours > 0 else f"{mins}:{secs:02d}"
            try:
                self.result_tree.set(self.running_item_id, "duration", time_str)
            except tk.TclError:
                pass
        self.timer_id = self.root.after(1000, self._start_timer)

    def _stop_timer(self):
        if self.timer_id:
            self.root.after_cancel(self.timer_id)
            self.timer_id = None

    def _update_result_item(self, result_text):
        def _update():
            if self.running_item_id:
                self._stop_timer()
                elapsed = int(time.time() - self.current_start_time) if self.current_start_time else 0
                mins, secs = divmod(elapsed, 60)
                hours, mins = divmod(mins, 60)
                time_str = f"{hours}:{mins:02d}:{secs:02d}" if hours > 0 else f"{mins}:{secs:02d}"
                result_upper = result_text.upper()
                if result_upper == "PASS":
                    tag = "pass"
                elif result_upper == "UNSUPPORTED":
                    tag = "unsupported"
                elif result_upper in ("FAIL", "ERRSCRIPT", "UNDEFINED"):
                    tag = "fail"
                else:
                    tag = "stopped"
                self.result_tree.item(self.running_item_id, values=(
                    self.result_tree.set(self.running_item_id, "script"),
                    result_upper, time_str
                ), tags=(tag,))
                script_name = self.result_tree.set(self.running_item_id, "script")
                self._mark_script_status(script_name, tag)
                self.running_item_id = None
                self.current_start_time = None
                self._update_stats()
        self.root.after(0, _update)

    def _adapt_stats_buttons(self, event=None):
        """根据stats_frame宽度自适应按钮文字(长名/短名)"""
        try:
            width = event.width if event else 300
            if width >= 350:
                self._stats_btn_delete.config(text="删除选中")
                self._stats_btn_clear.config(text="清空结果")
            else:
                self._stats_btn_delete.config(text="删除")
                self._stats_btn_clear.config(text="清空")
        except Exception:
            pass

    def _update_stats(self):
        pass_count = fail_count = unsupported_count = 0
        for item_id in self.result_tree.get_children():
            result = self.result_tree.set(item_id, "result")
            if result == "PASS":
                pass_count += 1
            elif result == "UNSUPPORTED":
                unsupported_count += 1
            elif result in ("FAIL", "ERRSCRIPT", "UNKNOWN", "中断", "UNDEFINED"):
                fail_count += 1
        total = pass_count + fail_count + unsupported_count
        ratio = int(pass_count / total * 100) if total else 0
        try:
            self.pass_progress["value"] = ratio
        except tk.TclError:
            pass
        self.stats_var.set(
            f"PASS: {pass_count} ({ratio}%)    FAIL: {fail_count}    "
            f"UNSUPPORTED: {unsupported_count}    总计: {total}"
        )

    def _clear_results(self):
        """清空执行结果"""
        self.result_tree.delete(*self.result_tree.get_children())
        self.summary = []
        self._update_stats()

    def _delete_selected_results(self):
        """删除执行结果中选中的行"""
        sel = self.result_tree.selection()
        if not sel:
            return
        for item_id in sel:
            self.result_tree.delete(item_id)
        self._update_stats()
        self._save_results()

    def _generate_summary_html(self):
        """SSH连接服务器,扫描monitor_dir下所有日志,生成bws汇总HTML"""
        self.log("生成汇总报告...", "highlight")
        threading.Thread(target=self._gen_html_worker, daemon=True).start()

    def _open_summary_report(self):
        """工具菜单入口：首次使用弹功能说明，确认后生成汇总报告"""
        settings = self._load_ui_settings()
        if not settings.get("summary_intro_done"):
            if not self._show_summary_intro():
                return
        self._generate_summary_html()

    def _show_summary_intro(self):
        """汇总报告功能说明弹窗，可选"不再提醒"（本地持久化）"""
        result = {"proceed": False}
        dlg = tk.Toplevel(self.root)
        dlg.title("汇总报告功能说明")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.geometry("500x330")
        pal = theme.palette()

        frame = ttk.Frame(dlg, padding=15)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="汇总报告功能说明",
                  font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(0, 10))
        ttk.Label(frame, justify="left", wraplength=460, text=(
            "该功能会 SSH 连接当前服务器，扫描执行目录下的所有日志文件，\n"
            "汇总每个脚本的 状态(PASS/FAIL/UNSUPPORTED...)、标题、\n"
            "耗时、维护人等信息，生成一份 bws 汇总 HTML 报告。\n\n"
            "适合在一轮批量执行结束后，快速总览整体结果。\n"
            "生成后可在服务器上打开 HTML 查看。"
        )).pack(anchor="w", fill="x")

        self._intro_no_remind = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, text="不再提醒",
                        variable=self._intro_no_remind).pack(anchor="w", pady=(12, 0))

        btn_row = ttk.Frame(frame)
        btn_row.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(btn_row, text="取消", width=10,
                   command=dlg.destroy).pack(side="right", padx=4)
        ttk.Button(btn_row, text="知道了，继续", style="Accent.TButton",
                   command=lambda: self._intro_confirm(dlg, result)).pack(side="right", padx=4)

        self.root.wait_window(dlg)
        return result["proceed"]

    def _intro_confirm(self, dlg, result):
        """功能说明弹窗"继续"：勾选不再提醒则本地持久化"""
        if self._intro_no_remind.get():
            settings = self._load_ui_settings()
            settings["summary_intro_done"] = True
            self._save_ui_settings(settings)
        result["proceed"] = True
        dlg.destroy()

    def _load_ui_settings(self):
        """读取本地 UI 设置（data/ui_settings.json）"""
        try:
            import json
            with open(self._ui_settings_path(), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_ui_settings(self, data):
        """保存本地 UI 设置（data/ui_settings.json）"""
        try:
            import json
            with open(self._ui_settings_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _gen_html_worker(self):
        """后台生成汇总HTML"""
        import re as _re
        import time as _time

        FINISH_RE = _re.compile(
            r"script finished:\s*"
            r"(pass|fail|unsupported|undefined|errScript\w+|errDeviceDied)",
            _re.IGNORECASE,
        )
        TITLE_RE = _re.compile(r"script title:\s*\"(.+?)\"", _re.IGNORECASE)
        MAINTAINER_RE = _re.compile(r"sMaintainer.*?=\s*(.+)", _re.IGNORECASE)
        TIME_RE = _re.compile(r"^(\d{2}:\d{2}:\d{2})\s", _re.MULTILINE)

        try:
            import paramiko
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(self.host, username=self.user, password=self.password, timeout=10)

            # 列出所有.txt文件
            _, stdout, _ = client.exec_command(f"ls -1 {self.monitor_dir}/*.txt 2>/dev/null | grep -v TestCases.txt")
            files = [f.strip() for f in stdout.read().decode().splitlines() if f.strip()]
            self.log(f"找到 {len(files)} 个日志文件")

            if not files:
                self.log("目录下没有日志文件", "error")
                client.close()
                return

            results = []
            for filepath in sorted(files):
                import os
                filename = os.path.basename(filepath)
                test_id = filename[:-4] if filename.endswith(".txt") else filename

                # 读取文件内容(前20行+后20行,用于提取元数据和结果)
                _, stdout, _ = client.exec_command(f"head -50 '{filepath}' 2>/dev/null")
                head = stdout.read().decode("utf-8", errors="replace")
                _, stdout, _ = client.exec_command(f"tail -20 '{filepath}' 2>/dev/null")
                tail = stdout.read().decode("utf-8", errors="replace")

                # 获取首尾时间戳计算RUNTIME
                _, stdout, _ = client.exec_command(f"head -1 '{filepath}' 2>/dev/null")
                first_line = stdout.read().decode("utf-8", errors="replace")
                _, stdout, _ = client.exec_command(f"tail -1 '{filepath}' 2>/dev/null")
                last_line = stdout.read().decode("utf-8", errors="replace")

                content = head + "\n" + tail

                # STATUS
                status = "unknown"
                match = FINISH_RE.search(tail)
                if match:
                    status = match.group(1)

                # TITLE
                title = ""
                match = TITLE_RE.search(head)
                if match:
                    title = match.group(1)

                # MAINTAINER
                maintainer = ""
                match = MAINTAINER_RE.search(head)
                if match:
                    maintainer = match.group(1).strip()

                # RUNTIME
                runtime = ""
                t1 = TIME_RE.search(first_line)
                t2 = TIME_RE.search(last_line)
                if t1 and t2:
                    try:
                        def to_sec(t):
                            h, m, s = t.split(":")
                            return int(h) * 3600 + int(m) * 60 + int(s)
                        diff = to_sec(t2.group(1)) - to_sec(t1.group(1))
                        if diff < 0:
                            diff += 86400
                        h, rem = divmod(diff, 3600)
                        m, s = divmod(rem, 60)
                        runtime = f"{h:02d}:{m:02d}:{s:02d}"
                    except Exception:
                        pass

                results.append({
                    "test_id": test_id,
                    "title": title,
                    "runtime": runtime,
                    "status": status,
                    "maintainer": maintainer,
                    "filename": filename,
                })

            client.close()

            # 生成HTML
            html_lines = []
            html_lines.append("""<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body { font-family: Arial, sans-serif; margin: 20px; }
        table { border-collapse: collapse; }
        th, td { border: 1px solid #000; padding: 8px 12px; text-align: left; }
        th { background-color: #f0f0f0; }
        .status-pass { background-color: #00FF00; color: #000; font-weight: bold; }
        .status-fail { background-color: #FF0000; color: #FFF; font-weight: bold; }
        .status-unsupported { background-color: #FFFF00; color: #000; font-weight: bold; }
        a { color: #0000EE; }
    </style>
</head>
<body>
<table>
    <tr>
        <th style="text-align: center;">TEST ID</th>
        <th style="border: 1px solid #000; padding: 8px; text-align: center; width: 600px;">TITLE</th>
        <th style="text-align: center;">RUNTIME</th>
        <th style="text-align: center;">BASELINE</th>
        <th style="text-align: center;">STATUS</th>
        <th style="text-align: center;">BUGS</th>
        <th style="text-align: center;">MAINTAINER</th>
    </tr>""")

            for r in results:
                s = r["status"].lower()
                if s == "pass":
                    css = "status-pass"
                elif s in ("undefined", "unsupported"):
                    css = "status-unsupported"
                else:
                    css = "status-fail"
                html_lines.append(f"""    <tr>
        <td><a href="{r['filename']}" type="text/plain" target="_blank">{r['test_id']}</a></td>
        <td style="border: 1px solid #000; padding: 8px; text-align: left; width: 600px;">{r['title']}</td>
        <td>{r['runtime']}</td>
        <td style="border: 1px solid #000;"></td>
        <td class="{css}">{r['status']}</td>
        <td>&nbsp;</td>
        <td style="border: 1px solid #000; padding: 8px; text-align: center;">{r['maintainer']}</td>
    </tr>""")

            html_lines.append("</table>\n</body>\n</html>")
            html_content = "\n".join(html_lines)

            # 写到远程服务器
            client2 = paramiko.SSHClient()
            client2.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client2.connect(self.host, username=self.user, password=self.password, timeout=10)
            sftp = client2.open_sftp()
            remote_path = f"{self.monitor_dir}/bws_summary.html"
            with sftp.file(remote_path, "w") as f:
                f.write(html_content.encode("utf-8"))
            sftp.close()
            client2.close()

            pass_count = sum(
                1 for r in results if r["status"].lower() == "pass"
            )
            unsupported_count = sum(
                1 for r in results if r["status"].lower() == "unsupported"
            )
            other_count = len(results) - pass_count - unsupported_count
            self.log(f"汇总报告已生成: {remote_path}", "success")
            self.log(
                f"总计 {len(results)} 个脚本, PASS: {pass_count}, "
                f"UNSUPPORTED: {unsupported_count}, FAIL/其他: {other_count}",
                "highlight",
            )

        except Exception as e:
            self.log(f"生成汇总报告失败: {e}", "error")

    # ---- 后台执行 ----

    def _batch_worker(self):
        self.log("=== 测试脚本工具 (批量跑模式) ===", "highlight")
        self.log(f"服务器: {self.host}")
        self.log(f"DUT: {self.dut_name}")
        self.log(f"失败重试: 最多 {self.max_retry} 次")

        # 飞书表格权限预检
        if self.feishu_spreadsheet_token and self.feishu_sheet_id:
            self.log("飞书表格: 已配置,验证权限...", "highlight")
            from ..integrations.feishu_client import get_tenant_token
            token = get_tenant_token()
            if token:
                self.log("飞书表格: ✓ 连接正常,PASS结果将自动填写", "success")
            else:
                self.log("飞书表格: ✗ Token获取失败,PASS结果不会自动填写", "error")

        idx = 0
        while not self.stop_event.is_set():
            script_name = self._take_next_script()
            if script_name is None:
                break
            self.root.after(0, lambda n=script_name: self._mark_script_status(n, "running"))

            idx += 1
            self._update_status(f"正在执行: {script_name}")
            self._add_running_item(script_name)
            self.log(f"\n{'='*50}", "highlight")
            self.log(f"[{idx}] {script_name}", "highlight")
            self.log(f"{'='*50}", "highlight")

            final_result = None
            attempts = 0

            for attempt in range(1, self.max_retry + 1):
                if self.stop_event.is_set():
                    self._update_result_item("中断")
                    self.summary.append((script_name, "中断", attempt))
                    return

                attempts = attempt
                self.log(f"--- 第 {attempt}/{self.max_retry} 次执行 ---")

                try:
                    result = self._run_one(script_name)
                except Exception as e:
                    self.log(f"  执行异常: {e}", "error")
                    result = "fail"

                if result is None:
                    self._update_result_item("中断")
                    self.summary.append((script_name, "中断", attempts))
                    return

                if result.lower() == "pass":
                    final_result = result
                    if self.popup_enabled:
                        show_popup(result)
                    # 飞书表格自动填写PASS结果
                    if getattr(self, "feishu_spreadsheet_token", "") and getattr(self, "feishu_sheet_id", ""):
                        from ..integrations.feishu_sheets import fill_pass_async
                        fill_pass_async(self.feishu_spreadsheet_token, self.feishu_sheet_id,
                                        script_name, log_fn=self.log,
                                        host=self.host, user=self.user,
                                        password=self.password, monitor_dir=self.monitor_dir)
                    break
                elif result.lower() in ("undefined", "unsupported"):
                    # 正常结束但未执行测试,不需要重试或恢复环境
                    final_result = result
                    self.log(
                        f"  结果: {result.upper()}，跳过重试",
                        "highlight",
                    )
                    if self.popup_enabled:
                        show_popup(result)
                    break
                else:
                    # 异常/卡住/失败时，先清理远程进程并恢复交换机环境
                    if result.lower() in ("stall", "errscript"):
                        self.log(f"  脚本异常({result.upper()})，正在清理环境...", "error")
                        self._cleanup_and_restore(script_name)

                    if attempt < self.max_retry:
                        self.log(f"  结果: {result.upper()}，将重试...", "error")
                    else:
                        self.log(f"  结果: {result.upper()}，已达最大重试次数，跳过", "error")
                        final_result = result
                        if self.popup_enabled:
                            show_popup(result)

            self._update_result_item(final_result.upper() if final_result else "UNKNOWN")
            self.summary.append((script_name, final_result.upper() if final_result else "UNKNOWN", attempts))

        self._update_status("")
        self._stop_timer()
        self.root.after(0, lambda: self.sb_status_var.set("执行完成"))

    def _run_one(self, script_name):
        self.current_script_name = script_name
        full_cmd = f"cd {self.monitor_dir} && {self.automation_cmd} {self.dut_name} {script_name}"

        log_file = f"{self.monitor_dir.rstrip('/')}/{script_name}.txt"

        # 通过终端前台执行脚本，让用户能实时看到输出
        # 先确保终端连接到服务器
        result_holder = []
        done_event = threading.Event()
        def _get_term():
            try:
                t = self.ssh_terminal.get_or_create_terminal_for(
                    self.host, self.user, self.password, port=22,
                    title=f"服务器 ({self.host})")
                result_holder.append(t)
            finally:
                done_event.set()
        self.root.after(0, _get_term)
        done_event.wait(timeout=5)

        if not result_holder:
            self.log("  无法创建终端", "error")
            self.current_script_name = None
            return "fail"
        term = result_holder[0]

        if not term.wait_connected(timeout=15):
            self.log("  终端连接服务器失败", "error")
            self.current_script_name = None
            return "fail"

        # 切换到终端标签页
        try:
            self.root.after(0, lambda: self.bottom_nb.select(self.ssh_terminal))
        except Exception:
            pass

        # 等 shell ready
        time.sleep(0.5)

        # 前台执行脚本（终端能实时看到输出）
        self.log(f"  执行: {full_cmd}")
        term.send_command(full_cmd)

        # 等一会让脚本启动并创建日志文件
        time.sleep(3)

        # 用独立 SSH 连接监控日志文件等待结果
        result = monitor(log_file, self.host, self.user, self.password,
                         stop_event=self.stop_event, log_fn=self.log,
                         process_keyword=f"{self.dut_name} {script_name}")
        self.current_script_name = None
        return result

    def _shutdown_upgrade_dialog(self):
        """安全停止升级调度;写盘阶段禁止关闭主窗口."""
        dialog = self.picos_upgrade_dialog
        if not dialog or dialog.closed:
            return True
        if not dialog.shutdown(prompt=True):
            return False
        self.picos_upgrade_dialog = None
        return True

    def _on_back(self):
        """返回登录界面：如果有任务在跑则确认，停止后退出当前面板"""
        script_running = bool(self.worker_thread and self.worker_thread.is_alive())
        if script_running and not messagebox.askyesno(
            "确认返回", "脚本正在执行中，返回登录界面将停止执行，确定吗？"
        ):
            return
        if not self._shutdown_upgrade_dialog():
            return
        if script_running:
            self.stop_event.set()
            # 等待线程退出，最多等 2 秒
            self.worker_thread.join(timeout=2)
        self.go_back = True
        # 保存当前脚本列表快照
        self.current_scripts = list(self.script_listbox.get(0, tk.END))
        # 保存执行结果
        self._save_results()
        self._stop_timer()
        try:
            if hasattr(self, "ssh_terminal"):
                self.ssh_terminal.disconnect_all()
        except Exception:
            pass
        self.root.destroy()

    def _save_results(self):
        """保存执行结果到本地文件"""
        import json as _json
        import os as _os
        results = []
        for item_id in self.result_tree.get_children():
            script = self.result_tree.set(item_id, "script")
            result = self.result_tree.set(item_id, "result")
            duration = self.result_tree.set(item_id, "duration")
            results.append({"script": script, "result": result, "duration": duration})
        try:
            path = _os.path.join(str(get_data_dir()), self.result_store_name)
            with open(path, "w", encoding="utf-8") as f:
                _json.dump(results, f, ensure_ascii=False, indent=2)
            print(f"[save_results] saved {len(results)} items to {path}")
        except Exception as e:
            print(f"[save_results] ERROR: {e}")

    def _load_results(self):
        """恢复上次保存的执行结果"""
        import json as _json
        import os as _os
        try:
            path = _os.path.join(str(get_data_dir()), self.result_store_name)
            if not _os.path.exists(path):
                print(f"[load_results] not found: {path}")
                return
            with open(path, "r", encoding="utf-8") as f:
                results = _json.load(f)
            print(f"[load_results] loaded {len(results)} items")
            for r in results:
                result = r["result"]
                if result == "PASS":
                    tag = "pass"
                elif result == "UNSUPPORTED":
                    tag = "unsupported"
                elif result in ("FAIL", "ERRSCR", "ERRSCRIPT", "STALL"):
                    tag = "fail"
                else:
                    tag = "stopped"
                self.result_tree.insert("", "end",
                                        values=(r["script"], result, r["duration"]),
                                        tags=(tag,))
            self._update_stats()
            self._update_stats()
        except Exception as e:
            print(f"[load_results] ERROR: {e}")

    def _on_close(self):
        script_running = bool(self.worker_thread and self.worker_thread.is_alive())
        if script_running and not messagebox.askyesno(
            "确认退出", "脚本正在执行中，确定要退出吗？"
        ):
            return
        if not self._shutdown_upgrade_dialog():
            return
        if script_running:
            self.stop_event.set()
        self._stop_timer()
        # 保存执行结果
        self._save_results()
        # 先断开所有终端连接并等待线程退出
        try:
            if hasattr(self, "ssh_terminal"):
                self.ssh_terminal.disconnect_all()
        except Exception:
            pass
        # 等待 worker 线程退出
        if self.worker_thread and self.worker_thread.is_alive():
            self.worker_thread.join(timeout=2)
        # 短暂等待让后台线程完全退出，避免 GC 在错误线程回收 Tk 变量
        import time
        time.sleep(0.2)
        self.root.destroy()

    def run(self):
        self.root.mainloop()

    @staticmethod
    def _set_icon(window):
        import os, sys
        if getattr(sys, 'frozen', False):
            icon_path = os.path.join(os.path.dirname(sys.executable), "app_icon.ico")
        else:
            icon_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app_icon.ico")
        if os.path.exists(icon_path):
            try:
                window.iconbitmap(icon_path)
            except Exception:
                pass
