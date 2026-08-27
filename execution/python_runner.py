"""远程Python单文件pytest任务的查找、执行和结果解析。"""

from __future__ import annotations

import os
import re
import shlex
import time
import uuid
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Callable

import paramiko


@dataclass
class PytestRunResult:
    """一次远程pytest运行的结构化结果。"""

    status: str
    exit_code: int
    counts: dict[str, int] = field(default_factory=dict)
    output: str = ""
    allure_dir: str = ""


def _connect(host: str, user: str, password: str) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        host,
        username=user,
        password=password,
        timeout=10,
        look_for_keys=False,
        allow_agent=False,
        banner_timeout=10,
    )
    return client


def normalize_script_name(script_name: str) -> str:
    """将用户输入归一化为不含目录的Python脚本文件名。"""
    name = os.path.basename((script_name or "").strip().replace("\\", "/"))
    if name and not name.lower().endswith(".py"):
        name += ".py"
    if not re.fullmatch(r"[A-Za-z0-9_.+-]+\.py", name):
        raise ValueError("脚本名只能包含字母、数字、下划线、点、加号或减号")
    return name


def normalize_json_path(json_file: str) -> str:
    """校验并返回相对于automation_python/data的JSON路径。"""
    value = (json_file or "").strip().replace("\\", "/")
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts:
        raise ValueError("JSON配置必须是data目录下的相对路径")
    return str(path)


def find_remote_python_scripts(
    host: str,
    user: str,
    password: str,
    project_dir: str,
    script_name: str,
    json_file: str,
) -> tuple[list[str], bool]:
    """递归查找同名脚本,并检查data目录下的JSON配置。"""
    name = normalize_script_name(script_name)
    json_path = normalize_json_path(json_file)
    client = _connect(host, user, password)
    try:
        project_q = shlex.quote(project_dir.rstrip("/"))
        name_q = shlex.quote(name)
        command = (
            f"cd {project_q} && "
            f"find tests -type f -name {name_q} -print 2>/dev/null"
        )
        _, stdout, _ = client.exec_command(command)
        matches = [
            line.strip().removeprefix("./")
            for line in stdout.read().decode("utf-8", errors="replace").splitlines()
            if line.strip()
        ]
        config_q = shlex.quote(f"data/{json_path}")
        _, stdout, _ = client.exec_command(
            f"cd {project_q} && test -f {config_q} && echo YES || echo NO"
        )
        config_exists = stdout.read().decode().strip() == "YES"
        return sorted(set(matches)), config_exists
    finally:
        client.close()


def build_pytest_command(script_path: str, json_file: str) -> str:
    """构造用户可读且可安全执行的单文件pytest命令。"""
    json_path = normalize_json_path(json_file)
    return (
        f"pytest {shlex.quote(script_path)} "
        f"--json_file={shlex.quote(json_path)}"
    )


def parse_pytest_summary(output: str) -> dict[str, int]:
    """从pytest末尾汇总行提取各类测试项数量。"""
    counts = {
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "error": 0,
        "xfailed": 0,
        "xpassed": 0,
    }
    tail = "\n".join((output or "").splitlines()[-40:])
    for number, label in re.findall(
        r"(\d+)\s+(passed|failed|skipped|errors?|xfailed|xpassed)",
        tail,
        re.IGNORECASE,
    ):
        key = "error" if label.lower().startswith("error") else label.lower()
        counts[key] = int(number)
    return counts


def run_remote_pytest(
    host: str,
    user: str,
    password: str,
    project_dir: str,
    script_path: str,
    json_file: str,
    stop_event,
    output_cb: Callable[[str], None] | None = None,
    pid_cb: Callable[[int], None] | None = None,
) -> PytestRunResult:
    """通过SSH运行单文件pytest,实时回传输出并返回结构化结果。"""
    task_id = f"monitor_tool_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    allure_rel = f"results/{task_id}"
    command = (
        f"{build_pytest_command(script_path, json_file)} "
        f"--alluredir={shlex.quote(allure_rel)}"
    )
    project_q = shlex.quote(project_dir.rstrip("/"))
    wrapped = (
        f"cd {project_q} && "
        "printf '__MONITOR_TOOL_PID__=%s\\n' \"$$\" && "
        f"exec {command}"
    )

    client = _connect(host, user, password)
    output_parts: list[str] = []
    remote_pid = None
    terminate_sent = False
    try:
        _, stdout, _ = client.exec_command(wrapped, get_pty=True)
        channel = stdout.channel
        pending = ""
        while True:
            if channel.recv_ready():
                chunk = channel.recv(8192).decode("utf-8", errors="replace")
                output_parts.append(chunk)
                pending += chunk
                lines = pending.splitlines(keepends=True)
                if lines and not lines[-1].endswith(("\n", "\r")):
                    pending = lines.pop()
                else:
                    pending = ""
                for line in lines:
                    text = line.rstrip("\r\n")
                    match = re.search(r"__MONITOR_TOOL_PID__=(\d+)", text)
                    if match:
                        remote_pid = int(match.group(1))
                        if pid_cb:
                            pid_cb(remote_pid)
                    elif output_cb and text:
                        output_cb(text)

            if stop_event and stop_event.is_set() and not terminate_sent:
                terminate_sent = True
                if remote_pid:
                    client.exec_command(
                        f"kill -TERM {remote_pid} 2>/dev/null; "
                        f"sleep 2; kill -KILL {remote_pid} 2>/dev/null || true"
                    )
                else:
                    channel.close()

            if channel.exit_status_ready() and not channel.recv_ready():
                break
            time.sleep(0.05)

        if pending and output_cb:
            output_cb(pending.rstrip("\r\n"))
        exit_code = channel.recv_exit_status()
    finally:
        client.close()

    output = "".join(output_parts)
    counts = parse_pytest_summary(output)
    if stop_event and stop_event.is_set():
        status = "STOPPED"
    elif exit_code == 0 and (counts["passed"] + counts["xpassed"]) > 0:
        status = "PASS"
    elif exit_code == 0 and (counts["skipped"] + counts["xfailed"]) > 0:
        status = "SKIPPED"
    elif exit_code == 1:
        status = "FAIL"
    else:
        status = "ERROR"
    return PytestRunResult(
        status=status,
        exit_code=exit_code,
        counts=counts,
        output=output,
        allure_dir=f"{project_dir.rstrip('/')}/{allure_rel}",
    )
