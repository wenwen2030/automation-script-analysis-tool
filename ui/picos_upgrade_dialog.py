"""PicOS立即/定时升级、串口配置和日志选项对话框."""

from __future__ import annotations

import ipaddress
import tempfile
import threading
import tkinter as tk
import tkinter.ttk as ttk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

from .. import theme
from ..config import config_manager
from ..execution.picos_upgrade import (
    DeviceTarget,
    ImageArtifact,
    UpgradeOptions,
    build_arch_directory,
    discover_images,
    normalize_image_arch,
    repository_base_directory,
    upgrade_device,
)


class PicOSUpgradeDialog:
    """到点重新发现镜像并通过SSH或串口串行升级设备."""

    def __init__(self, parent, devices, dut_user, dut_password, log_callback=None):
        self.parent = parent
        settings = config_manager.picos_upgrade_settings
        self.default_image_pattern = settings.get("pattern", "*.bin") or "*.bin"
        saved_devices = settings.get("target_devices")
        source_devices = saved_devices if isinstance(saved_devices, list) else devices
        self.devices = [dict(item) for item in source_devices if item.get("ip")]
        self._device_seq = 0
        self.dut_user = dut_user
        self.dut_password = dut_password
        self.log_callback = log_callback
        self.cancel_event = threading.Event()
        self.artifacts_by_profile: dict[
            tuple[str, str], list[ImageArtifact]
        ] = {}
        self.artifacts_by_iid: dict[str, ImageArtifact] = {}
        self.artifact_profiles_by_iid: dict[str, tuple[str, str]] = {}
        self.running = False
        self.current_cancellable = True
        self.closed = False
        self.schedule_active = False
        self.schedule_after_id = None
        self.last_trigger_date = None
        self.schedule_snapshot = None

        self.win = tk.Toplevel(parent)
        self.win.title("PicOS版本升级")
        self.win.geometry("1180x820")
        self.win.minsize(980, 700)
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        theme.apply(self.win)
        self._build()
        self._load_defaults()

    def _build(self):
        container = ttk.Frame(self.win, padding=10)
        container.pack(fill="both", expand=True)

        repo = ttk.LabelFrame(container, text="  镜像仓库  ", padding=7)
        repo.pack(fill="x")
        row1 = ttk.Frame(repo)
        row1.pack(fill="x", pady=2)
        ttk.Label(row1, text="服务器:", width=9).pack(side="left")
        self.server_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.server_var, width=18).pack(side="left", padx=3)
        ttk.Label(row1, text="用户名:", width=7).pack(side="left")
        self.server_user_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.server_user_var, width=12).pack(side="left", padx=3)
        ttk.Label(row1, text="密码:", width=6).pack(side="left")
        self.server_pass_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.server_pass_var, show="*", width=16).pack(
            side="left", padx=3
        )
        ttk.Label(row1, text="(不保存)", foreground=theme.color("muted")).pack(side="left")

        row2 = ttk.Frame(repo)
        row2.pack(fill="x", pady=2)
        ttk.Label(row2, text="基础目录:", width=9).pack(side="left")
        self.directory_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self.directory_var, font=("Consolas", 9)).pack(
            side="left", fill="x", expand=True, padx=3
        )
        ttk.Label(row2, text="默认过滤:", width=9).pack(side="left")
        self.pattern_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self.pattern_var, width=20).pack(side="left", padx=3)
        self.discover_btn = ttk.Button(row2, text="检查最新版本", command=self._discover)
        self.discover_btn.pack(side="left", padx=(6, 0))

        image_frame = ttk.LabelFrame(
            container, text="  候选镜像(每个架构+过滤条件选择1个,默认各选最新)  ", padding=5
        )
        image_frame.pack(fill="both", pady=(7, 0))
        columns = ("arch", "pattern", "name", "version", "size", "modified", "md5")
        self.image_tree = ttk.Treeview(
            image_frame, columns=columns, show="headings", height=4,
            selectmode="extended"
        )
        headings = {
            "arch": "架构", "pattern": "过滤条件", "name": "文件名",
            "version": "版本", "size": "大小(MB)",
            "modified": "更新时间", "md5": "MD5",
        }
        widths = {
            "arch": 55, "pattern": 175, "name": 285, "version": 190,
            "size": 70, "modified": 135, "md5": 45,
        }
        for key in columns:
            self.image_tree.heading(key, text=headings[key])
            self.image_tree.column(key, width=widths[key], anchor="w")
        self.image_tree.pack(fill="both", expand=True)

        device_frame = ttk.LabelFrame(
            container, text="  目标交换机(串口模式需逐台配置服务器和TCP端口)  ", padding=5
        )
        device_frame.pack(fill="both", pady=(7, 0))
        device_body = ttk.Frame(device_frame)
        device_body.pack(fill="both", expand=True)
        columns = (
            "role", "ip", "image_arch", "image_pattern",
            "console_host", "console_port",
        )
        self.device_tree = ttk.Treeview(
            device_body, columns=columns, show="headings", height=4,
            selectmode="extended"
        )
        for key, text, width in (
            ("role", "设备", 120), ("ip", "管理IP", 125),
            ("image_arch", "镜像类型", 75),
            ("image_pattern", "镜像过滤", 200),
            ("console_host", "串口服务器IP", 130),
            ("console_port", "串口TCP端口", 95),
        ):
            self.device_tree.heading(key, text=text)
            self.device_tree.column(key, width=width)
        self.device_tree.pack(side="left", fill="both", expand=True)
        device_actions = ttk.Frame(device_body)
        device_actions.pack(side="left", padx=(7, 0), anchor="n")
        ttk.Button(
            device_actions, text="添加交换机", command=self._add_device, width=12
        ).pack(fill="x", pady=(0, 4))
        ttk.Button(
            device_actions, text="修改交换机", command=self._edit_device, width=12
        ).pack(fill="x", pady=4)
        ttk.Button(
            device_actions, text="删除选中", command=self._delete_devices, width=12
        ).pack(fill="x", pady=4)
        self.device_tree.bind("<Double-1>", lambda _event: self._edit_device())
        for index, device in enumerate(self.devices):
            iid = self._next_device_iid()
            self.device_tree.insert(
                "", "end", iid=iid,
                values=(
                    device.get("role", f"DUT{index + 1}"),
                    device.get("ip", ""),
                    device.get("image_arch") or "未设置",
                    device.get("image_pattern") or self.default_image_pattern,
                    device.get("console_host", ""),
                    device.get("console_port", ""),
                ),
            )
        if self.devices:
            self.device_tree.selection_set(self.device_tree.get_children())

        options = ttk.LabelFrame(container, text="  升级选项  ", padding=6)
        options.pack(fill="x", pady=(7, 0))
        option_row1 = ttk.Frame(options)
        option_row1.pack(fill="x", pady=2)
        ttk.Label(option_row1, text="方式:").pack(side="left")
        self.mode_var = tk.StringVar()
        ttk.Combobox(option_row1, textvariable=self.mode_var,
                     values=("upgrade2", "upgrade"), state="readonly", width=10).pack(
            side="left", padx=(3, 12)
        )
        ttk.Label(option_row1, text="控制通道:").pack(side="left")
        self.access_mode_var = tk.StringVar()
        ttk.Combobox(option_row1, textvariable=self.access_mode_var,
                     values=("SSH", "串口"), state="readonly", width=8).pack(
            side="left", padx=(3, 12)
        )
        ttk.Label(option_row1, text="临时目录:").pack(side="left")
        self.temp_dir_var = tk.StringVar()
        ttk.Entry(option_row1, textvariable=self.temp_dir_var, width=15).pack(
            side="left", padx=(3, 12)
        )
        self.mgmt_vrf_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(option_row1, text="管理口使用mgmt-vrf",
                        variable=self.mgmt_vrf_var).pack(side="left")

        option_row2 = ttk.Frame(options)
        option_row2.pack(fill="x", pady=2)
        self.log_enabled_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(option_row2, text="保存完整升级日志",
                        variable=self.log_enabled_var).pack(side="left")
        ttk.Label(option_row2, text="目录:").pack(side="left", padx=(5, 2))
        self.log_directory_var = tk.StringVar()
        ttk.Entry(
            option_row2, textvariable=self.log_directory_var, width=38
        ).pack(side="left", fill="x", expand=True, padx=2)
        ttk.Button(
            option_row2, text="浏览...", command=self._browse_log_directory,
            width=8,
        ).pack(side="left", padx=(3, 10))
        ttk.Label(option_row2, text="重启超时(秒):").pack(side="left")
        self.reboot_timeout_var = tk.StringVar()
        ttk.Entry(option_row2, textvariable=self.reboot_timeout_var, width=7).pack(
            side="left", padx=3
        )

        schedule = ttk.LabelFrame(container, text="  每日定时升级  ", padding=6)
        schedule.pack(fill="x", pady=(7, 0))
        ttk.Label(schedule, text="执行时间(HH:MM):").pack(side="left")
        self.schedule_time_var = tk.StringVar()
        ttk.Entry(schedule, textvariable=self.schedule_time_var, width=7).pack(
            side="left", padx=(3, 10)
        )
        self.catch_up_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(schedule, text="当天错过时间后补跑",
                        variable=self.catch_up_var).pack(side="left")
        self.schedule_btn = ttk.Button(
            schedule, text="启用定时", command=self._toggle_schedule
        )
        self.schedule_btn.pack(side="left", padx=12)
        self.schedule_status_var = tk.StringVar(value="未启用(需保持Monitor Tool运行)")
        ttk.Label(schedule, textvariable=self.schedule_status_var,
                  foreground=theme.color("accent")).pack(side="left")

        self.progress = ttk.Progressbar(container, maximum=100, value=0)
        self.progress.pack(fill="x", pady=(8, 0))
        self.status_var = tk.StringVar(value="请先检查最新版本,或配置每日定时升级")
        ttk.Label(container, textvariable=self.status_var,
                  foreground=theme.color("accent")).pack(anchor="w", pady=(2, 0))

        self.log_text = tk.Text(
            container, height=7, wrap=tk.WORD, font=("Consolas", 9),
            bg=theme.color("terminal_bg"), fg=theme.color("fg"),
            insertbackground=theme.color("fg"), state=tk.DISABLED,
        )
        self.log_text.pack(fill="both", expand=True, pady=(5, 0))

        buttons = ttk.Frame(container)
        buttons.pack(fill="x", pady=(7, 0))
        self.start_btn = ttk.Button(
            buttons, text="立即升级", style="Accent.TButton",
            command=self._start, state=tk.DISABLED
        )
        self.start_btn.pack(side="left")
        ttk.Button(buttons, text="取消当前任务", command=self._cancel).pack(
            side="left", padx=6
        )
        ttk.Button(buttons, text="关闭", command=self._close).pack(side="right")

    def _browse_log_directory(self):
        initial = self.log_directory_var.get().strip() or r"D:\Kiro\test_logs"
        selected = filedialog.askdirectory(
            parent=self.win, title="选择升级日志保存目录", initialdir=initial
        )
        if selected:
            self.log_directory_var.set(selected)
            self._persist_log_directory()

    def _persist_log_directory(self):
        settings = dict(config_manager.picos_upgrade_settings)
        settings["log_directory"] = self.log_directory_var.get().strip()
        config_manager.picos_upgrade_settings = settings

    def _load_defaults(self):
        settings = config_manager.picos_upgrade_settings
        self.server_var.set(settings.get("server_host", "10.10.50.22"))
        self.server_user_var.set(settings.get("server_user", "pica8"))
        self.server_pass_var.set("pica8")
        saved_directory = settings.get("directory", "/tftp/build/daily")
        try:
            saved_directory = repository_base_directory(saved_directory)
        except ValueError:
            saved_directory = "/tftp/build/daily"
        self.directory_var.set(saved_directory)
        self.pattern_var.set(settings.get("pattern", "*.bin"))
        self.mode_var.set(settings.get("mode", "upgrade2"))
        self.access_mode_var.set(
            "串口" if settings.get("access_mode") == "console" else "SSH"
        )
        self.temp_dir_var.set(settings.get("temp_dir", "/cftmp"))
        self.mgmt_vrf_var.set(bool(settings.get("management_vrf", False)))
        self.log_enabled_var.set(bool(settings.get("log_enabled", True)))
        self.log_directory_var.set(
            settings.get("log_directory", r"D:\Kiro\test_logs")
        )
        self.reboot_timeout_var.set(str(settings.get("reboot_timeout", 1800)))
        self.schedule_time_var.set(settings.get("schedule_time", "08:00"))
        self.catch_up_var.set(bool(settings.get("schedule_catch_up", True)))
        console_devices = settings.get("console_devices", {})
        for iid in self.device_tree.get_children():
            values = list(self.device_tree.item(iid, "values"))
            saved_console = console_devices.get(str(values[1]), {})
            if saved_console:
                values[4] = saved_console.get("host", values[4])
                values[5] = saved_console.get("port", values[5])
                self.device_tree.item(iid, values=values)

    def _save_settings(self, schedule_enabled=None):
        old = config_manager.picos_upgrade_settings
        target_devices = self._device_records()
        console_devices = {}
        for item in target_devices:
            ip = item["ip"]
            console_host = item["console_host"]
            console_port = item["console_port"]
            if console_host and console_port:
                console_devices[ip] = {"host": console_host, "port": console_port}
        config_manager.picos_upgrade_settings = {
            "server_host": self.server_var.get().strip(),
            "server_user": self.server_user_var.get().strip(),
            "directory": repository_base_directory(
                self.directory_var.get().strip()
            ),
            "pattern": self.pattern_var.get().strip(),
            "mode": self.mode_var.get(),
            "access_mode": "console" if self.access_mode_var.get() == "串口" else "ssh",
            "temp_dir": self.temp_dir_var.get().strip(),
            "management_vrf": self.mgmt_vrf_var.get(),
            "log_enabled": self.log_enabled_var.get(),
            "log_directory": self.log_directory_var.get().strip(),
            "target_devices": target_devices,
            "console_devices": console_devices,
            "reboot_timeout": int(self.reboot_timeout_var.get()),
            "schedule_time": self.schedule_time_var.get().strip(),
            "schedule_catch_up": self.catch_up_var.get(),
            "schedule_enabled": old.get("schedule_enabled", False)
            if schedule_enabled is None else schedule_enabled,
        }

    def _safe_after(self, callback):
        if self.closed:
            return
        try:
            self.win.after(0, callback)
        except (tk.TclError, RuntimeError):
            pass

    def _append_log(self, message):
        try:
            self.log_text.config(state=tk.NORMAL)
            self.log_text.insert(tk.END, message.rstrip() + "\n")
            self.log_text.see(tk.END)
            self.log_text.config(state=tk.DISABLED)
        except (tk.TclError, RuntimeError):
            pass
        if self.log_callback:
            self.log_callback(f"[版本升级] {message}")

    def _validate_repository(self):
        values = (self.server_var.get().strip(), self.server_user_var.get().strip(),
                  self.server_pass_var.get(), self.directory_var.get().strip())
        if not all(values):
            raise ValueError("服务器、用户名、密码和仓库基础目录均为必填项")
        repository_base_directory(self.directory_var.get().strip())

    def _parse_schedule_time(self):
        value = self.schedule_time_var.get().strip()
        try:
            parsed = datetime.strptime(value, "%H:%M").time()
        except ValueError as exc:
            raise ValueError("定时时间格式必须为HH:MM,例如08:00") from exc
        return parsed

    def _selected_targets(self):
        targets = []
        access_mode = "console" if self.access_mode_var.get() == "串口" else "ssh"
        for iid in self.device_tree.selection():
            (
                role, ip, image_arch, image_pattern,
                console_host, console_port,
            ) = self.device_tree.item(iid, "values")
            try:
                image_arch = normalize_image_arch(str(image_arch))
            except ValueError as exc:
                raise ValueError(
                    f"{role}未设置镜像类型,请修改交换机并选择x86或x86h"
                ) from exc
            image_pattern = str(image_pattern).strip()
            if (
                not image_pattern
                or not image_pattern.lower().endswith(".bin")
                or "/" in image_pattern
                or "\\" in image_pattern
            ):
                raise ValueError(
                    f"{role}的镜像过滤条件必须是不含路径且以.bin结尾的文件模式"
                )
            if access_mode == "console" and (not console_host or not console_port):
                raise ValueError(f"{role}未配置串口服务器IP或TCP端口")
            try:
                port_value = int(console_port) if console_port else 0
            except ValueError as exc:
                raise ValueError(f"{role}的串口TCP端口不是有效数字") from exc
            targets.append(DeviceTarget(
                role=role, host=ip, user=self.dut_user, password=self.dut_password,
                console_host=console_host, console_port=port_value,
                image_arch=image_arch, image_pattern=image_pattern,
            ))
        if not targets:
            raise ValueError("请至少选择一台交换机")
        return targets

    def _snapshot_runtime(self):
        self._validate_repository()
        reboot_timeout = int(self.reboot_timeout_var.get())
        if reboot_timeout < 300:
            raise ValueError("重启超时不能少于300秒")
        targets = self._selected_targets()
        log_directory = self.log_directory_var.get().strip()
        if self.log_enabled_var.get():
            if not log_directory:
                raise ValueError("启用升级日志时必须填写日志目录")
            try:
                log_folder = Path(log_directory).expanduser()
                log_folder.mkdir(parents=True, exist_ok=True)
                if not log_folder.is_dir():
                    raise OSError("路径不是目录")
                with tempfile.NamedTemporaryFile(
                    prefix=".picos_upgrade_write_test_",
                    dir=log_folder,
                    delete=True,
                ):
                    pass
            except OSError as exc:
                raise ValueError(f"升级日志目录不可用或不可写:{exc}") from exc
            log_directory = str(log_folder)
        options = UpgradeOptions(
            server_host=self.server_var.get().strip(),
            server_user=self.server_user_var.get().strip(),
            server_password=self.server_pass_var.get(),
            mode=self.mode_var.get(),
            temp_dir=self.temp_dir_var.get().strip(),
            management_vrf=self.mgmt_vrf_var.get(),
            access_mode="console" if self.access_mode_var.get() == "串口" else "ssh",
            log_enabled=self.log_enabled_var.get(),
            log_directory=log_directory,
            reboot_timeout=reboot_timeout,
        )
        repository = {
            "host": self.server_var.get().strip(),
            "user": self.server_user_var.get().strip(),
            "password": self.server_pass_var.get(),
            "directory": repository_base_directory(
                self.directory_var.get().strip()
            ),
            "pattern": self.pattern_var.get().strip(),
        }
        return targets, options, repository

    def _next_device_iid(self):
        self._device_seq += 1
        return f"device_{self._device_seq}"

    def _device_records(self):
        records = []
        for iid in self.device_tree.get_children():
            (
                role, ip, image_arch, image_pattern,
                console_host, console_port,
            ) = self.device_tree.item(iid, "values")
            normalized_arch = (
                str(image_arch).lower()
                if str(image_arch).lower() in {"x86", "x86h"}
                else ""
            )
            records.append({
                "role": str(role),
                "ip": str(ip),
                "image_arch": normalized_arch,
                "image_pattern": str(image_pattern).strip() or "*.bin",
                "console_host": str(console_host),
                "console_port": int(console_port) if console_port else 0,
            })
        return records

    def _persist_devices(self):
        self.devices = self._device_records()
        settings = dict(config_manager.picos_upgrade_settings)
        settings["target_devices"] = self.devices
        settings["console_devices"] = {
            item["ip"]: {"host": item["console_host"], "port": item["console_port"]}
            for item in self.devices if item["console_host"] and item["console_port"]
        }
        config_manager.picos_upgrade_settings = settings
        self.artifacts_by_profile = {}
        self.artifacts_by_iid = {}
        self.artifact_profiles_by_iid = {}
        self.image_tree.delete(*self.image_tree.get_children())
        self.start_btn.config(state=tk.DISABLED)
        self.status_var.set("目标交换机已变更,请重新检查最新版本")

    def _device_management_allowed(self):
        if self.running:
            messagebox.showwarning(
                "任务运行中", "升级任务运行期间不能修改目标交换机", parent=self.win
            )
            return False
        if self.schedule_active:
            messagebox.showwarning(
                "定时已启用", "请先停用定时升级,再修改目标交换机列表", parent=self.win
            )
            return False
        return True

    def _add_device(self):
        if not self._device_management_allowed():
            return
        self._open_device_editor()

    def _edit_device(self):
        if not self._device_management_allowed():
            return
        selected = self.device_tree.selection()
        if len(selected) != 1:
            messagebox.showinfo("修改交换机", "请只选中一台交换机", parent=self.win)
            return
        self._open_device_editor(selected[0])

    def _delete_devices(self):
        if not self._device_management_allowed():
            return
        selected = self.device_tree.selection()
        if not selected:
            messagebox.showinfo("删除交换机", "请先选择要删除的交换机", parent=self.win)
            return
        names = [str(self.device_tree.item(iid, "values")[0]) for iid in selected]
        if not messagebox.askyesno(
            "确认删除", f"确定删除以下{len(names)}台交换机?\n\n" + ", ".join(names),
            parent=self.win,
        ):
            return
        for iid in selected:
            self.device_tree.delete(iid)
        self._persist_devices()
        self._append_log(f"已删除目标交换机:{', '.join(names)}")

    def _open_device_editor(self, iid=None):
        editing = iid is not None
        default_pattern = (
            self.pattern_var.get().strip() or self.default_image_pattern
        )
        current = (
            self.device_tree.item(iid, "values")
            if editing
            else ("", "", "未设置", default_pattern, "", "")
        )
        default_name = f"DUT{len(self.device_tree.get_children()) + 1}"
        dialog = tk.Toplevel(self.win)
        dialog.title("修改目标交换机" if editing else "添加目标交换机")
        dialog.resizable(False, False)
        dialog.transient(self.win)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)

        name_var = tk.StringVar(value=current[0] if editing else default_name)
        ip_var = tk.StringVar(value=current[1] if editing else "")
        image_arch_var = tk.StringVar(
            value=current[2] if editing and current[2] in {"x86", "x86h"} else ""
        )
        image_pattern_var = tk.StringVar(value=current[3] or default_pattern)
        console_host_var = tk.StringVar(value=current[4] if editing else "")
        console_port_var = tk.StringVar(value=current[5] if editing else "")
        fields = (
            (0, "交换机名称:", name_var),
            (1, "管理IP:", ip_var),
            (3, "镜像过滤:", image_pattern_var),
            (4, "串口服务器IP:", console_host_var),
            (5, "串口TCP端口:", console_port_var),
        )
        for row, label, variable in fields:
            ttk.Label(frame, text=label, width=14).grid(
                row=row, column=0, sticky="e", padx=5, pady=5
            )
            ttk.Entry(frame, textvariable=variable, width=28).grid(
                row=row, column=1, padx=5, pady=5
            )
        ttk.Label(frame, text="镜像类型:", width=14).grid(
            row=2, column=0, sticky="e", padx=5, pady=5
        )
        ttk.Combobox(
            frame, textvariable=image_arch_var, values=("x86", "x86h"),
            state="readonly", width=25,
        ).grid(row=2, column=1, padx=5, pady=5)
        ttk.Label(
            frame,
            text=(
                "镜像类型和过滤条件必填;过滤条件不含路径且以.bin结尾;"
                "串口信息可留空"
            ),
            foreground=theme.color("muted"),
        ).grid(row=6, column=0, columnspan=2, pady=(2, 8))

        def save():
            name = name_var.get().strip()
            management_ip = ip_var.get().strip()
            image_arch = image_arch_var.get().strip().lower()
            image_pattern = image_pattern_var.get().strip()
            console_host = console_host_var.get().strip()
            console_port_text = console_port_var.get().strip()
            if not name or not management_ip:
                messagebox.showwarning(
                    "输入不完整", "交换机名称和管理IP为必填项", parent=dialog
                )
                return
            if image_arch not in {"x86", "x86h"}:
                messagebox.showwarning(
                    "镜像类型未设置", "请选择x86或x86h镜像类型", parent=dialog
                )
                return
            if (
                not image_pattern
                or not image_pattern.lower().endswith(".bin")
                or "/" in image_pattern
                or "\\" in image_pattern
            ):
                messagebox.showwarning(
                    "镜像过滤错误",
                    "镜像过滤条件必须非空、不含路径且以.bin结尾",
                    parent=dialog,
                )
                return
            try:
                ipaddress.ip_address(management_ip)
            except ValueError:
                messagebox.showwarning(
                    "IP错误", "请输入有效的交换机管理IP", parent=dialog
                )
                return
            if bool(console_host) != bool(console_port_text):
                messagebox.showwarning(
                    "串口信息不完整", "串口服务器IP和TCP端口必须同时填写或同时留空",
                    parent=dialog,
                )
                return
            console_port = 0
            if console_host:
                try:
                    ipaddress.ip_address(console_host)
                    console_port = int(console_port_text)
                    if not 1 <= console_port <= 65535:
                        raise ValueError
                except ValueError:
                    messagebox.showwarning(
                        "串口参数错误", "请输入有效的串口服务器IP和1-65535端口",
                        parent=dialog,
                    )
                    return
            for other_iid in self.device_tree.get_children():
                if editing and other_iid == iid:
                    continue
                other_name, other_ip, *_ = self.device_tree.item(
                    other_iid, "values"
                )
                if str(other_name).casefold() == name.casefold():
                    messagebox.showwarning(
                        "名称重复", f"交换机名称{name}已存在", parent=dialog
                    )
                    return
                if str(other_ip) == management_ip:
                    messagebox.showwarning(
                        "IP重复", f"管理IP{management_ip}已存在", parent=dialog
                    )
                    return
            values = (
                name, management_ip, image_arch, image_pattern,
                console_host, console_port or "",
            )
            target_iid = iid if editing else self._next_device_iid()
            if editing:
                self.device_tree.item(target_iid, values=values)
            else:
                self.device_tree.insert("", "end", iid=target_iid, values=values)
            self.device_tree.selection_set(target_iid)
            self.device_tree.focus(target_iid)
            self.device_tree.see(target_iid)
            self._persist_devices()
            action = "修改" if editing else "添加"
            self._append_log(f"已{action}目标交换机:{name}({management_ip})")
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=2, pady=(8, 0))
        ttk.Button(buttons, text="保存", command=save).pack(side="left", padx=5)
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(
            side="left", padx=5
        )
        dialog.bind("<Return>", lambda _event: save())
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

    def _discover_for_profiles(self, repository, profiles):
        artifacts_by_profile = {}
        for image_arch, image_pattern in sorted(profiles):
            directory = build_arch_directory(
                repository["directory"], image_arch
            )
            artifacts = discover_images(
                repository["host"],
                repository["user"],
                repository["password"],
                directory=directory,
                pattern=image_pattern,
                expected_arch=image_arch,
            )
            if not artifacts:
                raise RuntimeError(
                    f"{image_arch}目录未找到匹配镜像:{directory} / "
                    f"{image_pattern}"
                )
            artifacts_by_profile[(image_arch, image_pattern)] = artifacts
        return artifacts_by_profile

    def _discover(self):
        if self.running:
            return
        try:
            self._validate_repository()
            targets = self._selected_targets()
            profiles = {
                (target.image_arch, target.image_pattern)
                for target in targets
            }
            base_directory = repository_base_directory(
                self.directory_var.get().strip()
            )
        except ValueError as exc:
            messagebox.showwarning("输入不完整", str(exc), parent=self.win)
            return
        self.directory_var.set(base_directory)
        self.discover_btn.config(state=tk.DISABLED)
        self.start_btn.config(state=tk.DISABLED)
        self.artifacts_by_profile = {}
        self.artifacts_by_iid = {}
        self.artifact_profiles_by_iid = {}
        self.image_tree.delete(*self.image_tree.get_children())
        self.status_var.set("正在按设备架构和过滤条件读取镜像仓库...")
        repository = {
            "host": self.server_var.get().strip(),
            "user": self.server_user_var.get().strip(),
            "password": self.server_pass_var.get(),
            "directory": base_directory,
            "pattern": self.pattern_var.get().strip(),
        }
        for image_arch, image_pattern in sorted(profiles):
            self._append_log(
                f"检查{image_arch}:"
                f"{build_arch_directory(base_directory, image_arch)}"
                f" / {image_pattern}"
            )
        threading.Thread(
            target=self._discover_worker,
            args=(repository, profiles), daemon=True,
        ).start()

    def _discover_worker(self, repository, profiles):
        try:
            artifacts_by_profile = self._discover_for_profiles(
                repository, profiles
            )
            self._safe_after(
                lambda items=artifacts_by_profile: self._show_artifacts(items)
            )
        except Exception as exc:
            error = str(exc)
            self._safe_after(
                lambda msg=error: self._on_error("镜像检查失败", msg)
            )

    def _show_artifacts(self, artifacts_by_profile):
        self.discover_btn.config(
            state=tk.NORMAL if not self.running else tk.DISABLED
        )
        self.artifacts_by_profile = artifacts_by_profile
        self.artifacts_by_iid = {}
        self.artifact_profiles_by_iid = {}
        self.image_tree.delete(*self.image_tree.get_children())
        latest_iids = []
        for profile_index, (profile, artifacts) in enumerate(
            sorted(artifacts_by_profile.items())
        ):
            image_arch, image_pattern = profile
            for artifact_index, artifact in enumerate(artifacts):
                iid = f"profile_{profile_index}_artifact_{artifact_index}"
                self.artifacts_by_iid[iid] = artifact
                self.artifact_profiles_by_iid[iid] = profile
                self.image_tree.insert(
                    "", "end", iid=iid,
                    values=(
                        image_arch,
                        image_pattern,
                        artifact.name,
                        artifact.version_label or "-",
                        f"{artifact.size / 1048576:.1f}",
                        artifact.modified_text,
                        "有" if artifact.md5 else "无",
                    ),
                )
                if artifact_index == 0:
                    latest_iids.append(iid)
        if not self.artifacts_by_iid:
            self.status_var.set("没有找到匹配的.bin镜像")
            self._append_log("未找到匹配镜像,请检查基础目录和设备过滤条件")
            return
        self.image_tree.selection_set(latest_iids)
        self.start_btn.config(
            state=tk.NORMAL if not self.running else tk.DISABLED
        )
        latest_text = ", ".join(
            f"{image_arch}/{image_pattern}:{items[0].name}"
            for (image_arch, image_pattern), items
            in sorted(artifacts_by_profile.items())
        )
        self.status_var.set(f"各profile最新镜像:{latest_text}")
        self._append_log(f"已按架构和过滤条件发现镜像,{latest_text}")

    def _selected_artifacts(self, required_profiles):
        selected_by_profile = {}
        for iid in self.image_tree.selection():
            artifact = self.artifacts_by_iid.get(iid)
            profile = self.artifact_profiles_by_iid.get(iid)
            if not artifact or profile not in required_profiles:
                continue
            if profile in selected_by_profile:
                image_arch, image_pattern = profile
                raise ValueError(
                    f"{image_arch}/{image_pattern}只能选择一个候选镜像"
                )
            selected_by_profile[profile] = artifact
        missing = sorted(set(required_profiles) - set(selected_by_profile))
        if missing:
            missing_text = ", ".join(
                f"{image_arch}/{image_pattern}"
                for image_arch, image_pattern in missing
            )
            raise ValueError(f"请为以下profile各选择一个镜像:{missing_text}")
        return selected_by_profile

    def _start(self):
        if self.running:
            return
        try:
            targets, options, _repository = self._snapshot_runtime()
            required_profiles = {
                (target.image_arch, target.image_pattern)
                for target in targets
            }
            artifacts_by_profile = self._selected_artifacts(
                required_profiles
            )
        except (ValueError, TypeError) as exc:
            messagebox.showwarning("选项错误", str(exc), parent=self.win)
            return
        assignments = "\n".join(
            f"{target.role}({target.host}) -> 架构:{target.image_arch} -> "
            f"过滤:{target.image_pattern} -> 镜像:"
            f"{artifacts_by_profile[(target.image_arch, target.image_pattern)].name}"
            for target in targets
        )
        detail = (
            f"设备与镜像映射:\n{assignments}\n\n"
            f"方式:{options.mode}\n"
            f"通道:{'串口' if options.access_mode == 'console' else 'SSH'}\n"
            f"日志:{'保存到' + options.log_directory if options.log_enabled else '不保存'}"
            "\n\n升级会导致业务中断和设备重启.确认继续吗?"
        )
        if not messagebox.askyesno(
            "确认立即升级", detail, icon="warning", parent=self.win
        ):
            return
        self._save_settings()
        self._begin_upgrade(
            targets, artifacts_by_profile, options, "立即任务"
        )

    def _begin_upgrade(self, targets, artifacts_by_profile, options, source):
        self.cancel_event.clear()
        self.running = True
        self.current_cancellable = True
        self.progress.config(value=0)
        self.start_btn.config(state=tk.DISABLED)
        self.discover_btn.config(state=tk.DISABLED)
        mappings = ", ".join(
            f"{image_arch}/{image_pattern}:{artifact.name}"
            for (image_arch, image_pattern), artifact
            in sorted(artifacts_by_profile.items())
        )
        self._append_log(
            f"{source}:开始串行升级{len(targets)}台设备,{mappings}"
        )
        threading.Thread(
            target=self._upgrade_worker,
            args=(targets, artifacts_by_profile, options), daemon=True,
        ).start()

    def _upgrade_worker(self, targets, artifacts_by_profile, options):
        results = []
        for target in targets:
            if self.cancel_event.is_set():
                break
            profile = (target.image_arch, target.image_pattern)
            artifact = artifacts_by_profile[profile]
            self._safe_after(
                lambda t=target, a=artifact: self._append_log(
                    f"{t.role}({t.host})使用{t.image_arch}/"
                    f"{t.image_pattern}镜像:{a.name}"
                )
            )

            def progress(stage, message, percent, cancellable, current=target):
                self.current_cancellable = cancellable
                self._safe_after(
                    lambda s=stage, m=message, p=percent, c=cancellable, t=current:
                    self._on_progress(t, s, m, p, c)
                )

            result = upgrade_device(
                target, artifact, options, progress=progress,
                cancel_event=self.cancel_event,
            )
            results.append(result)
            if not result.success:
                break
        self._safe_after(
            lambda completed=results, total=len(targets):
            self._on_finished(completed, total)
        )

    def _toggle_schedule(self):
        if self.schedule_active:
            self._disable_schedule("用户停用")
            return
        try:
            schedule_time = self._parse_schedule_time()
            targets, options, repository = self._snapshot_runtime()
        except (ValueError, TypeError) as exc:
            messagebox.showwarning("定时设置错误", str(exc), parent=self.win)
            return
        target_summary = ", ".join(
            f"{item.role}[{item.image_arch}/{item.image_pattern}]"
            for item in targets
        )
        detail = (
            f"每天{schedule_time.strftime('%H:%M')}重新查找最新镜像并自动升级.\n"
            f"设备:{target_summary}\n"
            f"通道:{'串口' if options.access_mode == 'console' else 'SSH'}\n"
            f"日志:{'保存到' + options.log_directory if options.log_enabled else '不保存'}\n"
            f"错过后补跑:{'是' if self.catch_up_var.get() else '否'}\n\n"
            "定时期间必须保持Monitor Tool和本窗口运行.确认启用吗?"
        )
        if not messagebox.askyesno("启用定时升级", detail, icon="warning", parent=self.win):
            return
        self.schedule_snapshot = {
            "time": schedule_time,
            "catch_up": self.catch_up_var.get(),
            "targets": targets,
            "options": options,
            "repository": repository,
        }
        self.schedule_active = True
        self.last_trigger_date = None
        self.schedule_btn.config(text="停用定时")
        self.schedule_status_var.set(f"已启用,每天{schedule_time.strftime('%H:%M')}")
        self._save_settings(schedule_enabled=True)
        self._append_log(f"已启用每日定时升级:{schedule_time.strftime('%H:%M')}")
        self._schedule_tick()

    def _schedule_tick(self):
        if self.closed or not self.schedule_active or not self.schedule_snapshot:
            return
        now = datetime.now()
        scheduled = datetime.combine(now.date(), self.schedule_snapshot["time"])
        same_minute = now.strftime("%H:%M") == scheduled.strftime("%H:%M")
        due = now >= scheduled if self.schedule_snapshot["catch_up"] else same_minute
        if due and self.last_trigger_date != now.date():
            self.last_trigger_date = now.date()
            if self.running:
                self._append_log("定时点已有任务运行,今日定时升级跳过")
            else:
                self.running = True
                self.current_cancellable = True
                self.start_btn.config(state=tk.DISABLED)
                self.discover_btn.config(state=tk.DISABLED)
                self.status_var.set("定时任务触发,正在重新查找最新镜像...")
                snapshot = self.schedule_snapshot
                threading.Thread(
                    target=self._scheduled_cycle_worker,
                    args=(snapshot,), daemon=True,
                ).start()
        try:
            self.schedule_after_id = self.win.after(15000, self._schedule_tick)
        except (tk.TclError, RuntimeError):
            self.schedule_after_id = None

    def _scheduled_cycle_worker(self, snapshot):
        repository = snapshot["repository"]
        try:
            profiles = {
                (target.image_arch, target.image_pattern)
                for target in snapshot["targets"]
            }
            discovered = self._discover_for_profiles(
                repository, profiles
            )
            latest_by_profile = {
                profile: artifacts[0]
                for profile, artifacts in discovered.items()
            }
            self._safe_after(
                lambda items=discovered:
                self._show_scheduled_artifacts(items)
            )
            self._upgrade_worker(
                snapshot["targets"], latest_by_profile, snapshot["options"]
            )
        except Exception as exc:
            error = str(exc)
            self._safe_after(lambda msg=error: self._scheduled_failed(msg))

    def _show_scheduled_artifacts(self, artifacts_by_profile):
        self._show_artifacts(artifacts_by_profile)
        mapping = ", ".join(
            f"{image_arch}/{image_pattern}:{artifacts[0].name}"
            for (image_arch, image_pattern), artifacts
            in sorted(artifacts_by_profile.items())
        )
        self._append_log(
            f"定时任务按架构和过滤条件发现最新镜像:{mapping}"
        )

    def _scheduled_failed(self, message):
        self.running = False
        self.current_cancellable = True
        self.discover_btn.config(state=tk.NORMAL)
        self.start_btn.config(
            state=tk.NORMAL if self.artifacts_by_iid else tk.DISABLED
        )
        self.status_var.set(f"定时任务失败:{message[:100]}")
        self._append_log(f"定时任务失败:{message}")

    def _disable_schedule(self, reason):
        self.schedule_active = False
        self.schedule_snapshot = None
        if self.schedule_after_id:
            try:
                self.win.after_cancel(self.schedule_after_id)
            except (tk.TclError, RuntimeError):
                pass
            self.schedule_after_id = None
        self.schedule_btn.config(text="启用定时")
        self.schedule_status_var.set("未启用(需保持Monitor Tool运行)")
        self._save_settings(schedule_enabled=False)
        self._append_log(f"定时升级已停用:{reason}")

    def _on_progress(self, target, stage, message, percent, cancellable):
        self.current_cancellable = cancellable
        self.progress.config(value=percent)
        suffix = "" if cancellable else "(不可中断阶段)"
        self.status_var.set(f"{target.role} {stage}:{message} {suffix}")
        self._append_log(f"{target.role}({target.host}) [{stage}] {message}")

    def _on_finished(self, results, total):
        self.running = False
        self.current_cancellable = True
        self.discover_btn.config(state=tk.NORMAL)
        self.start_btn.config(
            state=tk.NORMAL if self.artifacts_by_iid else tk.DISABLED
        )
        passed = sum(1 for item in results if item.success)
        for result in results:
            if result.log_path:
                self._append_log(f"{result.target.role}原始日志:{result.log_path}")
                self._append_log(f"{result.target.role}事件日志:{result.events_path}")
        failed = next((item for item in results if not item.success), None)
        if failed:
            self.status_var.set(f"升级停止:{failed.target.role}失败")
            messagebox.showerror(
                "升级失败", f"{failed.target.role}({failed.target.host}):\n{failed.message}",
                parent=self.win,
            )
        elif self.cancel_event.is_set() and len(results) < total:
            self.status_var.set(f"已取消,完成{passed}/{total}台")
        else:
            self.status_var.set(f"全部升级完成:{passed}/{total}台成功")
            messagebox.showinfo("升级完成", f"{passed}/{total}台交换机升级成功", parent=self.win)

    def _on_error(self, title, message):
        self.discover_btn.config(state=tk.NORMAL)
        self.start_btn.config(
            state=tk.NORMAL if self.artifacts_by_iid else tk.DISABLED
        )
        self.status_var.set(f"{title}:{message[:100]}")
        self._append_log(f"{title}:{message}")
        messagebox.showerror(title, message, parent=self.win)

    def _cancel(self):
        if not self.running:
            self.status_var.set("当前没有运行中的升级任务")
            return
        self.cancel_event.set()
        if self.current_cancellable:
            self.status_var.set("正在取消当前任务...")
        else:
            self.status_var.set("当前为写盘/重启阶段,将在安全阶段结束后停止后续设备")
        self._append_log("用户请求取消当前任务")

    def shutdown(self, prompt=False):
        """停止调度并安全关闭;不可中断阶段返回False阻止主窗口退出."""
        if self.running and not self.current_cancellable:
            if prompt:
                messagebox.showwarning(
                    "暂时不能退出",
                    "交换机正在写盘或重启.为避免升级中断,请等待当前设备完成.",
                    parent=self.win,
                )
            return False
        if self.running and prompt and not messagebox.askyesno(
            "关闭窗口", "升级任务仍在可取消阶段.停止任务和定时计划并关闭吗?",
            parent=self.win,
        ):
            return False
        self._persist_log_directory()
        if self.schedule_active:
            self._disable_schedule("窗口关闭")
        self.cancel_event.set()
        self.closed = True
        try:
            self.win.destroy()
        except (tk.TclError, RuntimeError):
            pass
        return True

    def _close(self):
        self.shutdown(prompt=True)
