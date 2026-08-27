"""PicOS镜像发现、SSH/串口升级和原始日志记录."""

from __future__ import annotations

import fnmatch
import posixpath
import re
import select
import shlex
import socket
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import paramiko


ProgressCallback = Callable[[str, str, int, bool], None]
_PROMPT_RE = re.compile(
    r"(?:admin@[^\r\n]+[>#$]|[\w.-]+@[^\r\n:]+:[^\r\n$#]*[$#])\s*$"
)
_SHELL_PROMPT_RE = re.compile(
    r"[\w.-]+@[^\r\n:]+:[^\r\n]*[$#]\s*$"
)
_LOGIN_PROMPT_RE = re.compile(
    r"(?:^|\n)\s*(?!(?:last|failed|previous)\s+login:)"
    r"(?:[A-Za-z0-9_.-]+\s+)?login:\s*$",
    re.IGNORECASE,
)
_PASSWORD_PROMPT_RE = re.compile(
    r"(?:^|\n)\s*Password:\s*$", re.IGNORECASE
)
_VERSION_RE = re.compile(r"Software\s+Version\s*:\s*([^\r\n]+)", re.IGNORECASE)
_MODEL_RE = re.compile(r"Model\s*:\s*([^\r\n]+)", re.IGNORECASE)
_IMAGE_METADATA_RE = re.compile(
    r"^picos[-_](?P<version>[0-9]+\.[0-9]+\.[0-9]+[A-Za-z]*"
    r"(?:-[A-Za-z][A-Za-z0-9]*)*)-(?P<build>[0-9a-f]{7,40})(?=-.*\.bin$)",
    re.IGNORECASE,
)
_IMAGE_VERSION_RE = re.compile(
    r"(?:PicOS[-_]|picos[-_])([0-9]+\.[0-9]+\.[0-9]+[A-Za-z]*)",
    re.IGNORECASE,
)
_IMAGE_ARCH_RE = re.compile(r"-(x86h|x86)\.bin$", re.IGNORECASE)
VALID_IMAGE_ARCHES = frozenset({"x86", "x86h"})
_FALLBACK_DEVICE_PASSWORDS = ("pica8", "admin123")
_FAILURE_RE = re.compile(
    r"(?:\[FAILED\]|no such file|not found|permission denied|license has expired|"
    r"upgrade failed|installation failed|checksum.*(?:failed|mismatch))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ImageArtifact:
    """镜像仓库中的候选PicOS镜像."""

    name: str
    remote_path: str
    size: int
    modified: float
    version: str = ""
    build_id: str = ""
    md5: str = ""
    image_arch: str = ""

    @property
    def version_label(self) -> str:
        """返回用于展示和比较的版本/构建号."""
        if self.version and self.build_id:
            return f"{self.version}/{self.build_id}"
        return self.version or self.build_id

    @property
    def modified_text(self) -> str:
        return datetime.fromtimestamp(self.modified).strftime("%Y-%m-%d %H:%M:%S")


@dataclass(frozen=True)
class DeviceTarget:
    """待升级交换机及可选网络串口信息."""

    role: str
    host: str
    user: str
    password: str
    port: int = 22
    console_host: str = ""
    console_port: int = 0
    image_arch: str = ""
    image_pattern: str = "*.bin"


@dataclass(frozen=True)
class UpgradeOptions:
    """单台交换机升级选项."""

    server_host: str
    server_user: str
    server_password: str
    mode: str = "upgrade2"
    temp_dir: str = "/cftmp"
    management_vrf: bool = False
    access_mode: str = "ssh"
    log_enabled: bool = True
    log_directory: str = r"D:\Kiro\test_logs"
    connect_timeout: int = 20
    command_timeout: int = 2400
    reboot_timeout: int = 1800


@dataclass(frozen=True)
class UpgradeResult:
    """单台交换机升级结果."""

    target: DeviceTarget
    success: bool
    old_version: str = ""
    new_version: str = ""
    message: str = ""
    log_path: str = ""
    events_path: str = ""


class _UpgradeRecorder:
    """分别保存原始终端字节流和阶段事件."""

    def __init__(self, target: DeviceTarget, enabled: bool, directory: str):
        self.raw_path = ""
        self.events_path = ""
        self._raw = None
        self._events = None
        if not enabled:
            return
        now = datetime.now()
        folder = Path(directory).expanduser()
        if not str(directory).strip():
            raise ValueError("升级日志目录不能为空")
        folder.mkdir(parents=True, exist_ok=True)
        safe_role = re.sub(r"[^A-Za-z0-9_.-]+", "_", target.role)
        safe_host = re.sub(r"[^A-Za-z0-9_.-]+", "_", target.host)
        stem = f"PicOS_upgrade_{safe_role}_{safe_host}_{now.strftime('%Y%m%d_%H%M%S')}"
        raw_path = folder / f"{stem}.txt"
        events_path = folder / f"{stem}_summary.txt"
        self.raw_path = str(raw_path)
        self.events_path = str(events_path)
        self._raw = raw_path.open("ab", buffering=0)
        self._events = events_path.open("a", encoding="utf-8", buffering=1)

    def raw(self, data: bytes) -> None:
        if self._raw and data:
            self._raw.write(data)

    def event(self, stage: str, message: str) -> None:
        if self._events:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._events.write(f"[{timestamp}] [{stage}] {message}\n")

    def close(self) -> None:
        for stream in (self._raw, self._events):
            if stream:
                try:
                    stream.flush()
                    stream.close()
                except OSError:
                    pass
        self._raw = None
        self._events = None


def _new_client() -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    return client


def _read_md5(sftp: paramiko.SFTPClient, path: str) -> str:
    try:
        with sftp.open(path, "r") as stream:
            value = stream.read(256)
        if isinstance(value, bytes):
            value = value.decode("ascii", errors="ignore")
        match = re.search(r"\b([0-9a-fA-F]{32})\b", value)
        return match.group(1).lower() if match else ""
    except (OSError, IOError):
        return ""


def normalize_image_arch(value: str) -> str:
    """规范化并校验PicOS镜像架构."""
    image_arch = str(value or "").strip().lower()
    if image_arch not in VALID_IMAGE_ARCHES:
        raise ValueError("镜像类型必须是x86或x86h")
    return image_arch


def parse_image_arch(filename: str) -> str:
    """从镜像文件名末尾严格提取x86或x86h架构."""
    match = _IMAGE_ARCH_RE.search(posixpath.basename(filename.strip()))
    return match.group(1).lower() if match else ""


def repository_base_directory(directory: str) -> str:
    """把旧的架构目录转换为可同时服务x86/x86h的基础目录."""
    base_directory = posixpath.normpath(directory.strip())
    if not base_directory.startswith("/"):
        raise ValueError("镜像仓库基础目录必须是绝对路径")
    if posixpath.basename(base_directory).lower() in VALID_IMAGE_ARCHES:
        base_directory = posixpath.dirname(base_directory)
    return base_directory


def build_arch_directory(base_directory: str, image_arch: str) -> str:
    """根据仓库基础目录和受控架构生成远端镜像目录."""
    return posixpath.join(
        repository_base_directory(base_directory),
        normalize_image_arch(image_arch),
    )


def _parse_image_metadata(filename: str) -> tuple[str, str]:
    """从镜像名提取完整版本分支和构建号."""
    match = _IMAGE_METADATA_RE.search(filename)
    if match:
        return match.group("version"), match.group("build").lower()
    fallback = _IMAGE_VERSION_RE.search(filename)
    return (fallback.group(1), "") if fallback else ("", "")


def discover_images(
    host: str,
    user: str,
    password: str,
    directory: str,
    pattern: str = "*.bin",
    limit: int = 20,
    expected_arch: str = "",
) -> list[ImageArtifact]:
    """通过SFTP列出目录并按修改时间返回最新匹配镜像."""
    directory = posixpath.normpath(directory.strip())
    if not directory.startswith("/"):
        raise ValueError("镜像目录必须是绝对路径,例如/tftp/build/daily/x86h")
    normalized_arch = normalize_image_arch(expected_arch) if expected_arch else ""
    pattern = pattern.strip() or "*.bin"
    client = _new_client()
    try:
        client.connect(
            host,
            username=user,
            password=password,
            timeout=15,
            banner_timeout=15,
            auth_timeout=15,
            look_for_keys=False,
            allow_agent=False,
        )
        sftp = client.open_sftp()
        try:
            artifacts = []
            for entry in sftp.listdir_attr(directory):
                if not fnmatch.fnmatch(entry.filename.lower(), pattern.lower()):
                    continue
                if not entry.filename.lower().endswith(".bin"):
                    continue
                image_arch = parse_image_arch(entry.filename)
                if not image_arch or (
                    normalized_arch and image_arch != normalized_arch
                ):
                    continue
                remote_path = posixpath.join(directory, entry.filename)
                version, build_id = _parse_image_metadata(entry.filename)
                artifacts.append(
                    ImageArtifact(
                        name=entry.filename,
                        remote_path=remote_path,
                        size=int(entry.st_size),
                        modified=float(entry.st_mtime),
                        version=version,
                        build_id=build_id,
                        md5=_read_md5(sftp, remote_path + ".md5"),
                        image_arch=image_arch,
                    )
                )
            artifacts.sort(key=lambda item: (item.modified, item.name), reverse=True)
            return artifacts[: max(1, limit)]
        finally:
            sftp.close()
    finally:
        client.close()


def _clean_terminal(text: str) -> str:
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    return text.replace("\r", "")


def _password_candidates(primary: str) -> tuple[str, ...]:
    """按优先级返回去重后的交换机登录密码候选值."""
    candidates = []
    for password in (primary, *_FALLBACK_DEVICE_PASSWORDS):
        if password and password not in candidates:
            candidates.append(password)
    return tuple(candidates)


class _ShellSession:
    """Paramiko交互式SSH会话."""

    def __init__(self, target: DeviceTarget, timeout: int,
                 recorder: _UpgradeRecorder):
        self.target = target
        self.auth_password = target.password
        self.recorder = recorder
        self.disconnected = False
        self.client = _new_client()
        try:
            self.client.connect(
                target.host,
                port=target.port,
                username=target.user,
                password=target.password,
                timeout=timeout,
                banner_timeout=timeout,
                auth_timeout=timeout,
                look_for_keys=False,
                allow_agent=False,
            )
        except Exception:
            self.client.close()
            raise
        self.channel = self.client.invoke_shell(width=220, height=60)
        self.channel.settimeout(0.2)
        time.sleep(0.8)
        self._drain()

    def close(self) -> None:
        try:
            self.channel.close()
        finally:
            self.client.close()

    def _drain(self) -> str:
        chunks = []
        while self.channel.recv_ready():
            data = self.channel.recv(65535)
            if not data:
                break
            self.recorder.raw(data)
            chunks.append(data.decode("utf-8", errors="replace"))
        return "".join(chunks)

    def run(
        self,
        command: str,
        timeout: int = 60,
        responders: Optional[list[tuple[str, str]]] = None,
        disconnect_ok: bool = False,
        cancel_event: Optional[threading.Event] = None,
        cancellable: bool = True,
    ) -> str:
        self.channel.send(command + "\n")
        output = ""
        deadline = time.monotonic() + timeout
        last_data = time.monotonic()
        used: set[int] = set()
        responders = responders or []
        while time.monotonic() < deadline:
            if cancellable and cancel_event and cancel_event.is_set():
                raise InterruptedError("操作已取消")
            if self.channel.recv_ready():
                chunk = self.channel.recv(65535)
                if not chunk:
                    self.disconnected = True
                    if disconnect_ok:
                        return _clean_terminal(output)
                    raise ConnectionError("SSH通道已关闭")
                self.recorder.raw(chunk)
                output += chunk.decode("utf-8", errors="replace")
                last_data = time.monotonic()
                clean = _clean_terminal(output)
                for index, (pattern, response) in enumerate(responders):
                    if index not in used and re.search(pattern, clean, re.IGNORECASE):
                        self.channel.send(response + "\n")
                        used.add(index)
                        last_data = time.monotonic()
                continue
            transport = self.client.get_transport()
            if self.channel.closed or not transport or not transport.is_active():
                self.disconnected = True
                if disconnect_ok:
                    return _clean_terminal(output)
                raise ConnectionError("SSH连接已断开")
            clean = _clean_terminal(output)
            if time.monotonic() - last_data >= 1.0 and _PROMPT_RE.search(clean):
                return clean
            time.sleep(0.1)
        if disconnect_ok:
            return _clean_terminal(output)
        raise TimeoutError(f"命令执行超时({timeout}秒):{command}")


class _ConsoleSession:
    """网络串口服务器的原始TCP会话."""

    def __init__(self, target: DeviceTarget, timeout: int,
                 recorder: _UpgradeRecorder):
        if not target.console_host or not target.console_port:
            raise ValueError(f"{target.role}未配置串口服务器IP或TCP端口")
        self.target = target
        self.password_candidates = _password_candidates(target.password)
        self.auth_password = self.password_candidates[0]
        self.recorder = recorder
        self.disconnected = False
        self.sock = socket.create_connection(
            (target.console_host, target.console_port), timeout=timeout
        )
        self.sock.setblocking(False)
        self._activate_and_login(timeout)

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    def _send(self, text: str) -> None:
        self.sock.sendall((text + "\r\n").encode("utf-8"))

    def _recv(self) -> bytes:
        ready, _, _ = select.select([self.sock], [], [], 0)
        if not ready:
            return b""
        data = self.sock.recv(65535)
        if not data:
            self.disconnected = True
            raise ConnectionError("串口连接已断开")
        self.recorder.raw(data)
        return data

    def _activate_and_login(self, timeout: int) -> None:
        self._send("")
        output = ""
        deadline = time.monotonic() + timeout
        login_state = "WAIT_LOGIN_OR_PROMPT"
        password_index = 0
        pending_password = ""
        last_activity = time.monotonic()
        while time.monotonic() < deadline:
            try:
                chunk = self._recv()
            except BlockingIOError:
                chunk = b""
            if chunk:
                output += chunk.decode("utf-8", errors="replace")
                last_activity = time.monotonic()
                clean = _clean_terminal(output)
                if _PROMPT_RE.search(clean):
                    if pending_password:
                        self.auth_password = pending_password
                    return
                if (
                    login_state in {"WAIT_LOGIN_OR_PROMPT", "WAIT_PROMPT"}
                    and _LOGIN_PROMPT_RE.search(clean)
                ):
                    if login_state == "WAIT_PROMPT":
                        password_index += 1
                    if password_index >= len(self.password_candidates):
                        raise RuntimeError("交换机候选密码均登录失败")
                    self._send(self.target.user)
                    login_state = "WAIT_PASSWORD"
                    output = ""
                    continue
                if (
                    login_state in {"WAIT_LOGIN_OR_PROMPT", "WAIT_PASSWORD"}
                    and _PASSWORD_PROMPT_RE.search(clean)
                ):
                    if password_index >= len(self.password_candidates):
                        raise RuntimeError("交换机候选密码均登录失败")
                    pending_password = self.password_candidates[password_index]
                    self._send(pending_password)
                    login_state = "WAIT_PROMPT"
                    output = ""
                    continue
            elif time.monotonic() - last_activity >= 2:
                self._send("")
                last_activity = time.monotonic()
            time.sleep(0.05)
        raise TimeoutError("串口已连接,但等待登录提示符超时")

    def run(
        self,
        command: str,
        timeout: int = 60,
        responders: Optional[list[tuple[str, str]]] = None,
        disconnect_ok: bool = False,
        cancel_event: Optional[threading.Event] = None,
        cancellable: bool = True,
    ) -> str:
        self._send(command)
        output = ""
        deadline = time.monotonic() + timeout
        last_data = time.monotonic()
        used: set[int] = set()
        responders = responders or []
        while time.monotonic() < deadline:
            if cancellable and cancel_event and cancel_event.is_set():
                raise InterruptedError("操作已取消")
            try:
                chunk = self._recv()
            except (ConnectionError, OSError):
                self.disconnected = True
                if disconnect_ok:
                    return _clean_terminal(output)
                raise
            if chunk:
                output += chunk.decode("utf-8", errors="replace")
                last_data = time.monotonic()
                clean = _clean_terminal(output)
                for index, (pattern, response) in enumerate(responders):
                    if index not in used and re.search(pattern, clean, re.IGNORECASE):
                        self._send(response)
                        used.add(index)
                        last_data = time.monotonic()
                continue
            clean = _clean_terminal(output)
            if time.monotonic() - last_data >= 1.0 and _PROMPT_RE.search(clean):
                return clean
            time.sleep(0.1)
        if disconnect_ok:
            return _clean_terminal(output)
        tail = _clean_terminal(output)[-1000:]
        raise TimeoutError(
            f"串口命令执行超时({timeout}秒):{command}\n最后回显:\n{tail}"
        )

    def run_upgrade_and_wait_for_login(
        self,
        command: str,
        timeout: int,
        install_responders: list[tuple[str, str]],
        report: Callable[[str, str, int, bool], None],
    ) -> str:
        """执行升级并持续监控串口,直到重启后重新登录PicOS."""
        self._send(command)
        output = ""
        deadline = time.monotonic() + timeout
        used: set[int] = set()
        login_state = "WAIT_LOGIN"
        login_attempts = 0
        password_candidates = _password_candidates(self.auth_password)
        password_index = 0
        pending_password = ""
        last_status = time.monotonic()

        report("REBOOTING", "串口持续采集启动日志,等待login:提示符", 70, False)
        while time.monotonic() < deadline:
            try:
                chunk = self._recv()
            except (ConnectionError, OSError):
                self.disconnected = True
                raise
            if not chunk:
                if time.monotonic() - last_status >= 30:
                    remaining = max(0, int(deadline - time.monotonic()))
                    report(
                        "REBOOTING", f"仍在等待login:提示符,剩余{remaining}秒",
                        75, False,
                    )
                    last_status = time.monotonic()
                time.sleep(0.1)
                continue

            output += chunk.decode("utf-8", errors="replace")
            if len(output) > 2 * 1024 * 1024:
                output = output[-1024 * 1024:]
            clean = _clean_terminal(output)

            for index, (pattern, response) in enumerate(install_responders):
                if index not in used and re.search(pattern, clean, re.IGNORECASE):
                    self._send(response)
                    used.add(index)

            if (
                login_state in {"WAIT_LOGIN", "WAIT_PROMPT"}
                and _LOGIN_PROMPT_RE.search(clean)
            ):
                if login_state == "WAIT_PROMPT":
                    password_index += 1
                if (
                    login_attempts >= 3
                    or password_index >= len(password_candidates)
                ):
                    raise RuntimeError(
                        "检测到login:提示符,但候选密码均登录失败"
                    )
                login_attempts += 1
                report(
                    "LOGIN",
                    f"检测到login:提示符,发送用户名(第{login_attempts}次)",
                    82,
                    False,
                )
                self._send(self.target.user)
                login_state = "WAIT_PASSWORD"
                output = ""
                continue

            if login_state == "WAIT_PASSWORD" and _PASSWORD_PROMPT_RE.search(clean):
                report(
                    "LOGIN",
                    "检测到Password:,发送候选密码并等待系统提示符",
                    86,
                    False,
                )
                pending_password = password_candidates[password_index]
                self._send(pending_password)
                login_state = "WAIT_PROMPT"
                output = ""
                continue

            if login_state == "WAIT_PROMPT" and _PROMPT_RE.search(clean):
                if pending_password:
                    self.auth_password = pending_password
                report("LOGIN", "串口登录PicOS成功", 90, False)
                return clean

            if login_state == "WAIT_LOGIN" and _FAILURE_RE.search(clean):
                raise RuntimeError(f"升级程序报告失败:\n{clean[-1500:]}")

        tail = _clean_terminal(output)[-1500:]
        raise TimeoutError(
            f"设备重启后等待login:提示符并登录超时({timeout}秒)\n最后回显:\n{tail}"
        )


def _create_session(target: DeviceTarget, options: UpgradeOptions,
                    recorder: _UpgradeRecorder):
    if options.access_mode == "console":
        return _ConsoleSession(target, options.connect_timeout, recorder)
    last_error = None
    for password in _password_candidates(target.password):
        candidate = replace(target, password=password)
        try:
            return _ShellSession(candidate, options.connect_timeout, recorder)
        except paramiko.AuthenticationException as exc:
            last_error = exc
    raise paramiko.AuthenticationException(
        f"{target.role}的交换机候选密码均认证失败"
    ) from last_error


def _parse_facts(output: str) -> tuple[str, str, str]:
    """从version回显提取版本分支、构建号和设备型号."""
    version_match = _VERSION_RE.search(output)
    model_match = _MODEL_RE.search(output)
    version_value = version_match.group(1).strip() if version_match else ""
    if "/" in version_value:
        version, build_id = (
            part.strip() for part in version_value.split("/", 1)
        )
    else:
        version, build_id = version_value, ""
    model = model_match.group(1).strip() if model_match else ""
    return version, build_id.lower(), model


def _version_label(version: str, build_id: str) -> str:
    """组合设备版本分支和构建号,空值时保持可读."""
    if version and build_id:
        return f"{version}/{build_id}"
    return version or build_id


def _connect_with_retry(
    target: DeviceTarget,
    options: UpgradeOptions,
    recorder: _UpgradeRecorder,
    report: Callable[[str, str, int, bool], None],
):
    deadline = time.monotonic() + options.reboot_timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            return _create_session(target, options, recorder)
        except (OSError, socket.error, paramiko.SSHException, TimeoutError) as exc:
            last_error = str(exc)
            remaining = max(0, int(deadline - time.monotonic()))
            report("RECONNECTING", f"等待设备恢复连接,剩余{remaining}秒", 85, False)
            time.sleep(10)
    raise TimeoutError(f"设备重启后连接未恢复:{last_error}")


def _enter_shell(session, cancel_event: threading.Event,
                 cancellable: bool = True) -> None:
    probe = session.run(
        "", timeout=15, cancel_event=cancel_event, cancellable=cancellable,
    )
    clean_probe = _clean_terminal(probe)
    if _SHELL_PROMPT_RE.search(clean_probe):
        return
    command = "run start shell sh" if re.search(r"admin@[^\r\n]+#\s*$", clean_probe) else "start shell sh"
    output = session.run(
        command, timeout=60, cancel_event=cancel_event,
        cancellable=cancellable,
    )
    clean_output = _clean_terminal(output)
    if not _SHELL_PROMPT_RE.search(clean_output):
        raise RuntimeError(
            f"进入Shell失败,当前提示符或回显不符合预期:\n{clean_output[-1000:]}"
        )


def upgrade_device(
    target: DeviceTarget,
    artifact: ImageArtifact,
    options: UpgradeOptions,
    progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> UpgradeResult:
    """下载指定镜像、执行升级、持续记录终端并复核版本."""
    if options.mode not in {"upgrade", "upgrade2"}:
        raise ValueError("升级方式仅支持upgrade或upgrade2")
    if options.access_mode not in {"ssh", "console"}:
        raise ValueError("连接方式仅支持ssh或console")
    cancel_event = cancel_event or threading.Event()
    recorder = _UpgradeRecorder(
        target, options.log_enabled, options.log_directory
    )
    session = None
    old_version = ""
    old_build_id = ""
    old_version_label = ""

    def report(stage: str, message: str, percent: int,
               cancellable: bool = True) -> None:
        recorder.event(stage, message)
        if progress:
            progress(stage, message, percent, cancellable)

    try:
        target_arch = normalize_image_arch(target.image_arch)
        filename_arch = parse_image_arch(artifact.name)
        if not filename_arch:
            raise ValueError(
                f"镜像文件名无法识别x86/x86h架构:{artifact.name}"
            )
        if artifact.image_arch and (
            normalize_image_arch(artifact.image_arch) != filename_arch
        ):
            raise ValueError(
                f"镜像架构元数据与文件名不一致:{artifact.name}"
            )
        remote_parent = posixpath.basename(
            posixpath.dirname(artifact.remote_path)
        ).lower()
        if remote_parent in VALID_IMAGE_ARCHES and remote_parent != filename_arch:
            raise ValueError(
                f"镜像目录架构{remote_parent}与文件名架构"
                f"{filename_arch}不一致:{artifact.remote_path}"
            )
        if filename_arch != target_arch:
            raise ValueError(
                f"镜像架构不匹配,{target.role}要求{target_arch},"
                f"实际{filename_arch}:{artifact.name}"
            )
        report(
            "PRECHECK",
            f"架构校验通过:{target.role}使用{target_arch}镜像{artifact.name}",
            2,
        )
        channel_name = "串口" if options.access_mode == "console" else "SSH"
        report("PRECHECK", f"通过{channel_name}连接{target.role}({target.host})", 5)
        session = _create_session(target, options, recorder)
        device_password = session.auth_password
        _enter_shell(session, cancel_event)
        facts = session.run("version", timeout=30, cancel_event=cancel_event)
        old_version, old_build_id, model = _parse_facts(facts)
        old_version_label = _version_label(old_version, old_build_id)
        report(
            "PRECHECK",
            f"当前型号:{model or '未知'},版本:{old_version_label or '未知'}",
            12,
        )
        target_metadata_complete = bool(artifact.version and artifact.build_id)
        already_target = (
            target_metadata_complete
            and old_version.lower() == artifact.version.lower()
            and old_build_id.lower() == artifact.build_id.lower()
        )
        if already_target:
            raise ValueError(
                f"设备已运行目标版本{artifact.version_label},拒绝重复升级"
            )

        temp_dir = posixpath.normpath(options.temp_dir)
        if not temp_dir.startswith("/"):
            raise ValueError("交换机临时目录必须是绝对路径")
        local_path = posixpath.join(temp_dir, artifact.name)
        session.run(f"mkdir -p {shlex.quote(temp_dir)}", timeout=20,
                    cancel_event=cancel_event)
        df_output = session.run(f"df -Pk {shlex.quote(temp_dir)}", timeout=20,
                                cancel_event=cancel_event)
        available_kb = None
        for line in reversed(df_output.splitlines()):
            columns = line.split()
            if len(columns) >= 6 and columns[-2].endswith("%"):
                try:
                    available_kb = int(columns[-3])
                    break
                except ValueError:
                    continue
        required_kb = (artifact.size + 1023) // 1024 + 128 * 1024
        if available_kb is not None and available_kb < required_kb:
            raise RuntimeError(
                f"/cftmp空间不足,可用{available_kb // 1024}MB,"
                f"至少需要{required_kb // 1024}MB"
            )

        report("DOWNLOADING", f"下载{artifact.name}", 25)
        vrf_prefix = "sudo ip vrf exec mgmt-vrf " if options.management_vrf else "sudo "
        source = f"{options.server_user}@{options.server_host}:{artifact.remote_path}"
        scp_command = (
            f"{vrf_prefix}scp -o StrictHostKeyChecking=no "
            f"-o UserKnownHostsFile=/dev/null {shlex.quote(source)} "
            f"{shlex.quote(temp_dir)}"
        )
        responders = [
            (r"are you sure you want to continue connecting", "yes"),
            (r"\[sudo\].*password.*:", device_password),
            (rf"{re.escape(options.server_user)}@.*password\s*:",
             options.server_password),
        ]
        download_output = session.run(
            scp_command,
            timeout=options.command_timeout,
            responders=responders,
            cancel_event=cancel_event,
        )
        if _FAILURE_RE.search(download_output):
            raise RuntimeError(f"镜像下载失败:\n{download_output[-1000:]}")

        report("VERIFYING", "核对镜像大小和校验值", 45)
        size_output = session.run(
            f"stat -c %s {shlex.quote(local_path)}", timeout=30,
            cancel_event=cancel_event,
        )
        sizes = re.findall(r"(?m)^\s*(\d+)\s*$", size_output)
        if not sizes or int(sizes[-1]) != artifact.size:
            got = sizes[-1] if sizes else "无法读取"
            raise RuntimeError(f"镜像大小不一致,仓库={artifact.size},设备={got}")
        if artifact.md5:
            md5_output = session.run(
                f"md5sum {shlex.quote(local_path)}", timeout=180,
                cancel_event=cancel_event,
            )
            if artifact.md5 not in md5_output.lower():
                raise RuntimeError("镜像MD5校验失败,已停止升级")

        report("INSTALLING", f"执行sudo {options.mode},此阶段不可取消", 55, False)
        session.run("sync", timeout=30, cancellable=False)
        install_responders = [
            (r"\[sudo\].*password.*:", device_password),
            (r"installing new image.*\[Y/n\]", "y"),
            (r"determined to upgrade", "Y"),
            (r"(?:continue|proceed).*\[(?:Y/n|y/N)\]", "y"),
        ]
        install_command = (
            f"cd {shlex.quote(temp_dir)} && sudo {options.mode} "
            f"{shlex.quote(artifact.name)}"
        )
        if options.access_mode == "console":
            install_timeout = max(options.command_timeout, options.reboot_timeout + 600)
            try:
                install_output = session.run_upgrade_and_wait_for_login(
                    install_command,
                    timeout=install_timeout,
                    install_responders=install_responders,
                    report=report,
                )
            except (ConnectionError, OSError):
                report(
                    "RECONNECTING",
                    "升级重启时串口连接断开,正在重新连接并等待login:提示符",
                    78,
                    False,
                )
                try:
                    session.close()
                except OSError:
                    pass
                session = None
                session = _connect_with_retry(target, options, recorder, report)
                install_output = ""
        else:
            install_output = session.run(
                install_command,
                timeout=options.command_timeout,
                responders=install_responders,
                disconnect_ok=True,
                cancellable=False,
            )
        if _FAILURE_RE.search(install_output):
            raise RuntimeError(f"升级程序报告失败:\n{install_output[-1500:]}")

        if options.access_mode == "ssh":
            report("REBOOTING", "升级已启动,等待设备重启并恢复SSH", 75, False)
            try:
                session.close()
            except OSError:
                pass
            session = None
            time.sleep(20)
            session = _connect_with_retry(target, options, recorder, report)

        report("VERIFYING", "设备已重新登录,进入Shell检查系统版本", 92, False)
        _enter_shell(session, cancel_event, cancellable=False)
        verify_output = session.run("version", timeout=60, cancellable=False)
        new_version, new_build_id, _ = _parse_facts(verify_output)
        new_version_label = _version_label(new_version, new_build_id)
        version_mismatch = bool(
            artifact.version
            and artifact.version.lower() != new_version.lower()
        )
        build_mismatch = bool(
            artifact.build_id
            and artifact.build_id.lower() != new_build_id.lower()
        )
        if version_mismatch or build_mismatch:
            raise RuntimeError(
                f"升级后版本不符,期望{artifact.version_label or '未知'},"
                f"实际{new_version_label or '未知'}"
            )
        old_metadata = (old_version.lower(), old_build_id.lower())
        new_metadata = (new_version.lower(), new_build_id.lower())
        if all(old_metadata) and old_metadata == new_metadata:
            raise RuntimeError(f"升级后版本未变化,仍为{new_version_label}")
        report(
            "SUCCESS",
            f"升级成功,当前版本{new_version_label or '未知'}",
            100,
            False,
        )
        return UpgradeResult(
            target, True, old_version_label, new_version_label, "升级成功",
            recorder.raw_path, recorder.events_path,
        )
    except Exception as exc:
        report("FAILED", str(exc), 100, False)
        return UpgradeResult(
            target, False, old_version_label, "", str(exc),
            recorder.raw_path, recorder.events_path,
        )
    finally:
        if session:
            try:
                session.close()
            except Exception:
                pass
        recorder.close()
