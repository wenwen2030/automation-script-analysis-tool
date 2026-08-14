"""一键上传日志到服务器对话框(等价 scp -r)"""

import json
import os
import threading
import tkinter as tk
import tkinter.ttk as ttk
from tkinter import filedialog, messagebox

from .. import theme
from ..utils import get_data_dir
from ..execution.uploader import plan_upload, upload_directory

SETTINGS_FILE = "upload_settings.json"
DEFAULT_REMOTE_HOST = "10.28.243.199"
DEFAULT_REMOTE_USER = "root"
DEFAULT_REMOTE_DIR = "/home/pica8/Log/Ableson.Niu"
DEFAULT_LOCAL_DIR = r"Z:\N5580-32C_4.8.4E_P0_2"


def _settings_path():
    return os.path.join(str(get_data_dir()), SETTINGS_FILE)


def load_upload_settings():
    try:
        with open(_settings_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_upload_settings(settings):
    try:
        with open(_settings_path(), "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class UploadDialog:
    """上传对话框: 本地目录 + 远端连接 + 进度 + 远端 ls 回显"""

    def __init__(self, parent):
        self.parent = parent
        self.cancel_event = threading.Event()

        self.win = tk.Toplevel(parent)
        self.win.title("一键上传日志到服务器")
        self.win.geometry("720x520")
        self.win.resizable(True, True)
        theme.apply(self.win)
        self.win.protocol("WM_DELETE_WINDOW", self._close)

        self._build()
        self._load_defaults()

    def _build(self):
        container = ttk.Frame(self.win, padding=12)
        container.pack(fill="both", expand=True)

        # 本地目录
        row = ttk.Frame(container)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text="本地目录:", width=10).pack(side="left")
        self.local_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.local_var, font=("Consolas", 9)).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="浏览...", width=8, command=self._on_browse).pack(side="left")

        # 远端连接信息
        conn = ttk.LabelFrame(container, text="  远端服务器  ", padding=8)
        conn.pack(fill="x", pady=(6, 0))

        r1 = ttk.Frame(conn)
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="主机:", width=10).pack(side="left")
        self.host_var = tk.StringVar()
        ttk.Entry(r1, textvariable=self.host_var, width=22).pack(side="left", padx=4)
        ttk.Label(r1, text="用户名:", width=8).pack(side="left")
        self.user_var = tk.StringVar()
        ttk.Entry(r1, textvariable=self.user_var, width=12).pack(side="left", padx=4)

        r2 = ttk.Frame(conn)
        r2.pack(fill="x", pady=2)
        ttk.Label(r2, text="远端目录:", width=10).pack(side="left")
        self.remote_var = tk.StringVar()
        ttk.Entry(r2, textvariable=self.remote_var, font=("Consolas", 9)).pack(
            side="left", fill="x", expand=True, padx=4)

        r3 = ttk.Frame(conn)
        r3.pack(fill="x", pady=2)
        ttk.Label(r3, text="密码:", width=10).pack(side="left")
        self.pass_var = tk.StringVar()
        ttk.Entry(r3, textvariable=self.pass_var, show="*", width=24).pack(side="left", padx=4)
        ttk.Label(r3, text="(密码不保存, 每次输入)", foreground="#888888").pack(side="left")

        # 进度
        prog_frame = ttk.Frame(container)
        prog_frame.pack(fill="x", pady=(10, 3))
        self.progress = ttk.Progressbar(prog_frame, maximum=100, value=0)
        self.progress.pack(fill="x")
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(container, textvariable=self.status_var, foreground="#0078d4").pack(anchor="w")

        # 结果/远端回显
        ttk.Label(container, text="远端回显(ls -l):").pack(anchor="w", pady=(8, 2))
        self.result_text = tk.Text(container, height=8, font=("Consolas", 9),
                                   bg="#1e1e1e", fg="#d4d4d4",
                                   borderwidth=1, relief="solid")
        self.result_text.pack(fill="both", expand=True)

        # 按钮
        btn_frame = ttk.Frame(container)
        btn_frame.pack(fill="x", pady=(8, 0))
        self.upload_btn = ttk.Button(btn_frame, text="开始上传", style="Accent.TButton",
                                     command=self._on_upload)
        self.upload_btn.pack(side="left")
        ttk.Button(btn_frame, text="取消", command=self._on_cancel).pack(side="left", padx=6)
        ttk.Button(btn_frame, text="关闭", command=self._close).pack(side="right")

    def _load_defaults(self):
        settings = load_upload_settings()
        self.local_var.set(settings.get("local_dir", DEFAULT_LOCAL_DIR))
        self.host_var.set(settings.get("host", DEFAULT_REMOTE_HOST))
        self.user_var.set(settings.get("user", DEFAULT_REMOTE_USER))
        self.remote_var.set(settings.get("remote_dir", DEFAULT_REMOTE_DIR))

    def _on_browse(self):
        path = filedialog.askdirectory(parent=self.win, title="选择要上传的本地目录")
        if path:
            self.local_var.set(path)

    def _on_upload(self):
        local = self.local_var.get().strip().strip('"')
        host = self.host_var.get().strip()
        user = self.user_var.get().strip()
        remote = self.remote_var.get().strip()
        password = self.pass_var.get()
        if not local or not host or not user or not remote:
            messagebox.showwarning("输入不完整", "本地目录/主机/用户名/远端目录为必填项", parent=self.win)
            return
        try:
            files, total = plan_upload(local)
        except Exception as e:
            messagebox.showerror("路径错误", str(e), parent=self.win)
            return

        self.cancel_event.clear()
        self.upload_btn.config(state=tk.DISABLED)
        self.progress.config(maximum=max(len(files), 1), value=0)
        self.status_var.set(f"开始上传 {len(files)} 个文件 ({total/1024/1024:.1f} MB)...")
        self.result_text.delete("1.0", tk.END)

        threading.Thread(
            target=self._worker,
            args=(local, host, user, password, remote, len(files)),
            daemon=True,
        ).start()

    def _worker(self, local, host, user, password, remote, total_files):
        def cb(i, n, p, size):
            name = os.path.basename(p)
            self.win.after(0, lambda: self._on_progress(i, n, name, size))

        try:
            result = upload_directory(
                local, host, user, password, remote,
                progress_cb=cb, cancel_event=self.cancel_event,
            )
            self.win.after(0, lambda: self._on_done(result))
        except Exception as e:
            self.win.after(0, lambda: self._on_error(str(e)))

    def _on_progress(self, i, n, name, size):
        self.progress.config(value=i)
        self.status_var.set(f"({i}/{n}) {name}  ({size/1024:.0f} KB)")

    def _on_done(self, result):
        self.upload_btn.config(state=tk.NORMAL)
        if result["cancelled"]:
            self.status_var.set(f"已取消, 完成 {result['uploaded']}/{result['total_files']} 个文件")
            return
        if result["errors"]:
            self.status_var.set(f"上传出错: {result['errors'][0]}")
            messagebox.showerror("上传失败", "\n".join(result["errors"]), parent=self.win)
            return
        self.status_var.set(
            f"上传完成: {result['uploaded']} 个文件, {result['bytes']/1024/1024:.1f} MB -> {result['target_dir']}")
        # 保存配置(不含密码), 方便下次一键
        save_upload_settings({
            "local_dir": self.local_var.get().strip().strip('"'),
            "host": self.host_var.get().strip(),
            "user": self.user_var.get().strip(),
            "remote_dir": self.remote_var.get().strip(),
        })
        text = f"目标目录: {result['target_dir']}\n远端 ls -l 回显:\n{result['remote_ls']}"
        self.result_text.delete("1.0", tk.END)
        self.result_text.insert(tk.END, text)
        messagebox.showinfo("上传完成",
                            f"已上传 {result['uploaded']} 个文件 ({result['bytes']/1024/1024:.1f} MB)\n"
                            f"目标: {result['target_dir']}", parent=self.win)

    def _on_error(self, msg):
        self.upload_btn.config(state=tk.NORMAL)
        self.status_var.set(f"上传失败: {msg[:120]}")
        messagebox.showerror("上传失败", msg, parent=self.win)

    def _on_cancel(self):
        self.cancel_event.set()
        self.status_var.set("正在取消...")

    def _close(self):
        self.cancel_event.set()
        try:
            self.win.destroy()
        except (tk.TclError, RuntimeError):
            pass
