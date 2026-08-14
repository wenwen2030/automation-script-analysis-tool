"""比对飞书：读取上轮/本轮自动化分析结果表，预览重跑清单

用法（模态）:
    dlg = CompareRoundsDialog(parent)
    parent.wait_window(dlg)
    rerun = dlg.selected_scripts  # [{"script":..., "reason":...}, ...] 或 []

说明：上轮/本轮链接每次现填，不记忆（每轮文档不同）。
"""

import re
import threading
import tkinter as tk
import tkinter.ttk as ttk
from tkinter import messagebox

from .. import theme
from ..analysis.compare_rounds import compare_rounds
from ..integrations.feishu_sheets import read_result_rows


def parse_feishu_link(link):
    """从飞书表格链接解析 spreadsheet_token 和 sheet_id

    支持格式:
        https://xxx.feishu.cn/sheets/TOKEN?sheet=SHEET_ID
        https://xxx.feishu.cn/sheets/TOKEN
    """
    if not link:
        return "", ""
    m = re.search(r"/sheets/([A-Za-z0-9]+)", link)
    token = m.group(1) if m else ""
    m2 = re.search(r"[?&]sheet=([A-Za-z0-9]+)", link)
    sheet_id = m2.group(1) if m2 else ""
    return token, sheet_id


# 会话内缓存：比对窗口关闭后仍保留内容，程序退出时自动清空（不落盘）
_SESSION_CACHE = {}


class CompareRoundsDialog(tk.Toplevel):
    """跨轮次比对对话框"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("比对飞书 - 生成重跑清单")
        self.geometry("900x640")
        self.resizable(True, True)
        self.minsize(560, 420)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # 比对结果
        self.selected_scripts = []
        self._result = None
        self._rerun_items = []
        self._rerun_selected = set()
        self._busy = False

        self._build_ui()
        theme.apply(self)
        self._restore_cache()
        self.after(100, self._center)

    # ---- UI ----

    def _build_ui(self):
        pal = theme.palette()

        # grid 布局：按钮栏固定行高，中间 Notebook 弹性伸缩，避免小窗口时按钮被挤出
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        top = ttk.Frame(self, padding=(12, 10))
        top.grid(row=0, column=0, sticky="ew")

        ttk.Label(top, text="上轮文档（已分析）:").grid(row=0, column=0, sticky="w", pady=3)
        self.prev_entry = ttk.Entry(top)
        self.prev_entry.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=3)

        ttk.Label(top, text="本轮文档（待分析）:").grid(row=1, column=0, sticky="w", pady=3)
        self.cur_entry = ttk.Entry(top)
        self.cur_entry.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=3)

        top.columnconfigure(1, weight=1)

        btn_row = ttk.Frame(top)
        btn_row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.compare_btn = ttk.Button(btn_row, text="开始比对", style="Accent.TButton",
                                      command=self._start_compare)
        self.compare_btn.pack(side="left")
        self.status_label = ttk.Label(btn_row, text="")
        self.status_label.pack(side="left", padx=12)
        self.progress = ttk.Progressbar(btn_row, mode="determinate",
                                        maximum=100, length=220)
        self.progress.pack(side="left", padx=(0, 12))

        # ---- 结果 Notebook ----
        self.nb = ttk.Notebook(self)
        self.nb.grid(row=1, column=0, sticky="nsew", padx=12, pady=(8, 4))

        self.rerun_tab = ttk.Frame(self.nb, padding=6)
        self.manual_tab = ttk.Frame(self.nb, padding=6)
        self.notrun_tab = ttk.Frame(self.nb, padding=6)
        self.nb.add(self.rerun_tab, text="重跑清单 (0)")
        self.nb.add(self.manual_tab, text="人工/AI清单 (0)")
        self.nb.add(self.notrun_tab, text="上轮有·本轮未跑 (0)")

        self._build_rerun_tab(pal)
        self._build_readonly_tab(self.manual_tab,
                                 ("script", "cur_status", "reason"),
                                 ("脚本", "本轮状态", "原因"),
                                 "manual_tree")
        self._build_readonly_tab(self.notrun_tab,
                                 ("script", "prev_status", "reason"),
                                 ("脚本", "上轮状态", "原因"),
                                 "notrun_tree")

        bottom = ttk.Frame(self, padding=(12, 8))
        bottom.grid(row=2, column=0, sticky="ew")
        self.confirm_btn = ttk.Button(bottom, text="确认使用重跑清单", style="Accent.TButton",
                                      command=self._confirm, state=tk.DISABLED)
        self.confirm_btn.pack(side="right")
        ttk.Button(bottom, text="关闭", command=self._on_close).pack(side="right", padx=8)

    def _build_rerun_tab(self, pal):
        bar = ttk.Frame(self.rerun_tab)
        bar.pack(fill="x", pady=(0, 4))
        ttk.Button(bar, text="全选", width=8, command=self._select_all).pack(side="left")
        ttk.Button(bar, text="全不选", width=8, command=self._select_none).pack(side="left", padx=6)
        self.rerun_hint = ttk.Label(bar, text="")
        self.rerun_hint.pack(side="left", padx=8)

        cols = ("select", "script", "reason")
        self.rerun_tree = ttk.Treeview(self.rerun_tab, columns=cols, show="headings", height=18)
        self.rerun_tree.heading("select", text="选")
        self.rerun_tree.heading("script", text="脚本")
        self.rerun_tree.heading("reason", text="重跑原因")
        self.rerun_tree.column("select", width=42, anchor="center", stretch=False)
        self.rerun_tree.column("script", width=240, minwidth=140)
        self.rerun_tree.column("reason", width=260, minwidth=160)
        sb = ttk.Scrollbar(self.rerun_tab, orient=tk.VERTICAL, command=self.rerun_tree.yview)
        self.rerun_tree.config(yscrollcommand=sb.set)
        self.rerun_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.rerun_tree.bind("<Button-1>", self._on_rerun_click)

    def _build_readonly_tab(self, parent, cols, headings, tree_name):
        tree = ttk.Treeview(parent, columns=cols, show="headings", height=18)
        for col, head in zip(cols, headings):
            tree.heading(col, text=head)
            tree.column(col, width=240 if col == "script" else 300,
                        minwidth=120)
        sb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=tree.yview)
        tree.config(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        setattr(self, tree_name, tree)

    def _center(self):
        try:
            self.update_idletasks()
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            w = max(480, min(900, sw - 80))
            h = max(360, min(640, sh - 120))
            x = max(0, sw // 2 - w // 2)
            y = max(0, sh // 2 - h // 2)
            self.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass

    # ---- 比对流程 ----

    def _start_compare(self):
        prev_link = self.prev_entry.get().strip()
        cur_link = self.cur_entry.get().strip()
        if not prev_link or not cur_link:
            messagebox.showwarning("缺少链接", "请填写上轮和本轮两个飞书表格链接", parent=self)
            return
        prev_token, prev_sheet = parse_feishu_link(prev_link)
        cur_token, cur_sheet = parse_feishu_link(cur_link)
        if not (prev_token and prev_sheet and cur_token and cur_sheet):
            messagebox.showerror(
                "链接解析失败",
                "链接格式应为 https://xxx.feishu.cn/sheets/TOKEN?sheet=SHEET_ID",
                parent=self,
            )
            return
        self._set_busy(True, "正在读取两个表格并比对...")
        self.progress.config(value=0)
        threading.Thread(
            target=self._fetch_worker,
            args=(prev_token, prev_sheet, cur_token, cur_sheet),
            daemon=True,
        ).start()

    def _fetch_worker(self, prev_token, prev_sheet, cur_token, cur_sheet):
        try:
            def _prev_cb(pages):
                self._post(lambda: self._update_progress(
                    min(48, pages * 48 // 20),
                    f"正在读取上轮文档... 第 {pages} 页"))

            prev_rows = read_result_rows(prev_token, prev_sheet,
                                         progress_cb=_prev_cb)

            def _cur_cb(pages):
                self._post(lambda: self._update_progress(
                    48 + min(48, pages * 48 // 20),
                    f"正在读取本轮文档... 第 {pages} 页"))

            cur_rows = read_result_rows(cur_token, cur_sheet,
                                        progress_cb=_cur_cb)
            self._post(lambda: self._update_progress(96, "正在比对..."))
            result = compare_rounds(prev_rows, cur_rows)
        except Exception as e:
            self._post(lambda: self._set_busy(False, ""))
            self._post(lambda: messagebox.showerror("比对失败", str(e), parent=self))
            return
        self._post(lambda: self._show_result(result))

    def _show_result(self, result):
        self._result = result
        self._set_busy(False, "")
        self.progress.config(value=100)
        self.status_label.config(text="比对完成")

        rerun = result.get("rerun", [])
        manual = result.get("manual", [])
        not_run = result.get("not_run_prev", [])

        self._rerun_items = list(rerun)
        self._rerun_selected = {x["script"] for x in rerun}
        self.rerun_tree.delete(*self.rerun_tree.get_children())
        for x in rerun:
            self.rerun_tree.insert("", tk.END, values=("☑", x["script"], x["reason"]))
        self._apply_selection_marks()

        self.manual_tree.delete(*self.manual_tree.get_children())
        for x in manual:
            self.manual_tree.insert("", tk.END,
                                    values=(x["script"], x.get("cur_status", ""), x["reason"]))

        self.notrun_tree.delete(*self.notrun_tree.get_children())
        for x in not_run:
            self.notrun_tree.insert("", tk.END,
                                    values=(x["script"], x.get("prev_status", ""), x["reason"]))

        self.nb.tab(self.rerun_tab, text=f"重跑清单 ({len(rerun)})")
        self.nb.tab(self.manual_tab, text=f"人工/AI清单 ({len(manual)})")
        self.nb.tab(self.notrun_tab, text=f"上轮有·本轮未跑 ({len(not_run)})")
        self.confirm_btn.config(state=tk.NORMAL if rerun else tk.DISABLED)

    def _set_busy(self, busy, text):
        self._busy = busy
        self.compare_btn.config(state=tk.DISABLED if busy else tk.NORMAL)
        self.status_label.config(text=text)

    def _update_progress(self, value, text):
        self.progress.config(value=value)
        self.status_label.config(text=text)

    # ---- 重跑清单勾选 ----

    def _on_rerun_click(self, event):
        item = self.rerun_tree.identify_row(event.y)
        if not item:
            return
        script = self.rerun_tree.set(item, "script")
        if script in self._rerun_selected:
            self._rerun_selected.discard(script)
            self.rerun_tree.set(item, "select", "☐")
        else:
            self._rerun_selected.add(script)
            self.rerun_tree.set(item, "select", "☑")
        self._update_rerun_hint()

    def _select_all(self):
        if not self._rerun_items:
            return
        self._rerun_selected = {x["script"] for x in self._rerun_items}
        self._apply_selection_marks()

    def _select_none(self):
        self._rerun_selected = set()
        self._apply_selection_marks()

    def _apply_selection_marks(self):
        """按当前勾选集合同步重跑清单的 ☑/☐ 标记"""
        for item in self.rerun_tree.get_children():
            script = self.rerun_tree.set(item, "script")
            mark = "☑" if script in self._rerun_selected else "☐"
            self.rerun_tree.set(item, "select", mark)
        self._update_rerun_hint()

    def _update_rerun_hint(self):
        self.rerun_hint.config(text=f"已选 {len(self._rerun_selected)} / {len(self._rerun_items)}")

    # ---- 确认/关闭 ----

    def _confirm(self):
        selected = [x for x in self._rerun_items if x["script"] in self._rerun_selected]
        self.selected_scripts = selected
        self._save_cache()
        self.destroy()

    def _on_close(self):
        self.selected_scripts = []
        self._save_cache()
        self.destroy()

    # ---- 会话缓存 ----

    def _restore_cache(self):
        """从会话缓存恢复上次的链接和比对结果（程序退出自动清除）"""
        prev_link = _SESSION_CACHE.get("prev_link") or ""
        cur_link = _SESSION_CACHE.get("cur_link") or ""
        if prev_link:
            self.prev_entry.insert(0, prev_link)
        if cur_link:
            self.cur_entry.insert(0, cur_link)
        result = _SESSION_CACHE.get("result")
        if result:
            self._show_result(result)
            self._rerun_selected = set(_SESSION_CACHE.get("rerun_selected") or [])
            self._apply_selection_marks()

    def _save_cache(self):
        _SESSION_CACHE["prev_link"] = self.prev_entry.get().strip()
        _SESSION_CACHE["cur_link"] = self.cur_entry.get().strip()
        _SESSION_CACHE["result"] = self._result
        _SESSION_CACHE["rerun_selected"] = sorted(self._rerun_selected)

    def _post(self, cb):
        """线程安全地把回调投递到主线程（窗口已销毁则忽略）"""
        try:
            self.after(0, cb)
        except (tk.TclError, RuntimeError):
            pass
