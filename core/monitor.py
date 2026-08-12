"""监控核心函数: 日志轮询、文件查找、监控模式主循环"""

import os
import time
import paramiko

from ..config import FINISH_PATTERN, POLL_INTERVAL, IGNORE_FILES, STALL_TIMEOUT, ERROR_PATTERNS
from ..utils import show_popup


def find_latest_log(client, monitor_dir):
    """自动查找用户目录下最新的 .txt 日志文件
    
    Args:
        client: 已建立的SSH连接(paramiko.SSHClient)
        monitor_dir: 监控目录路径
    """
    cmd = (
        f"find {monitor_dir} -maxdepth 2 -name '*.txt' "
        f"-newer {monitor_dir} -mmin -60 -type f "
        f"2>/dev/null | xargs ls -t 2>/dev/null | head -5"
    )
    stdin, stdout, stderr = client.exec_command(cmd)
    files = stdout.read().decode().strip().split('\n')
    files = [f for f in files if f.strip()]

    if not files:
        cmd2 = f"find {monitor_dir} -maxdepth 2 -name '*.txt' -type f 2>/dev/null | xargs ls -t 2>/dev/null | head -5"
        stdin, stdout, stderr = client.exec_command(cmd2)
        files = stdout.read().decode().strip().split('\n')
        files = [f for f in files if f.strip()]

    files = [f for f in files if os.path.basename(f) not in IGNORE_FILES]
    return files


class SSHConnectionManager:
    """SSH连接管理器: 确保异常路径下正确关闭连接
    
    用法:
        with SSHConnectionManager(host, user, password) as client:
            client.exec_command(...)
    """
    
    def __init__(self, host, user, password, timeout=10):
        self.host = host
        self.user = user
        self.password = password
        self.timeout = timeout
        self.client = None
    
    def __enter__(self):
        """建立连接"""
        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.client.connect(
            self.host, 
            username=self.user, 
            password=self.password,
            timeout=self.timeout,
            look_for_keys=False,
            allow_agent=False,
            banner_timeout=10
        )
        return self.client
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """确保连接被关闭(无论是否异常)"""
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
        return False  # 不吞掉异常


def monitor(log_file, host, user, password, stop_event=None, log_fn=None,
            process_keyword=None):
    """轮询监控指定日志文件,返回结果字符串或 None。
    
    Args:
        log_file: 日志文件路径
        host: SSH主机地址
        user: SSH用户名
        password: SSH密码
        stop_event: 停止事件(多线程控制)
        log_fn: 日志输出回调,签名 log_fn(msg, tag="info")。默认用 print。
        process_keyword: 用于 pgrep 检测进程是否存活的关键词。
    
    Returns:
        结果字符串("pass"/"fail"/"errScript"/"stall"/...)或 None(被中断)
    """
    if log_fn is None:
        log_fn = lambda msg, tag="info": print(msg)

    log_fn(f"连接 {host} ...")
    
    # 使用连接管理器确保异常路径下连接被关闭
    try:
        with SSHConnectionManager(host, user, password) as client:
            log_fn(f"已连接,监控文件: {log_file}")
            log_fn(f"每 {POLL_INTERVAL} 秒检查一次")
            
            return _monitor_loop(
                client, log_file, stop_event, log_fn, process_keyword
            )
    except paramiko.SSHException as e:
        log_fn(f"SSH连接异常: {e}", "error")
        return "errConnect"
    except OSError as e:
        log_fn(f"网络连接异常: {e}", "error")
        return "errConnect"
    except Exception as e:
        log_fn(f"未知异常: {e}", "error")
        return "errUnknown"


def _monitor_loop(client, log_file, stop_event, log_fn, process_keyword):
    """监控主循环(内部函数,由monitor调用)
    
    Args:
        client: 已建立的SSH连接
        log_file: 日志文件路径
        stop_event: 停止事件
        log_fn: 日志输出回调
        process_keyword: 进程关键词
    
    Returns:
        结果字符串或 None
    """
    last_line_count = 0
    waiting_for_file = True
    last_change_time = time.time()
    process_dead_since = None  # 进程消失的时间点
    
    while True:
        if stop_event and stop_event.is_set():
            log_fn("收到停止信号", "error")
            return None

        # 检查文件是否存在
        _, stdout_check, _ = client.exec_command(f"test -f '{log_file}' && echo EXISTS || echo MISSING")
        file_status = stdout_check.read().decode().strip()

        if file_status != "EXISTS":
            if waiting_for_file:
                log_fn(f"  [{time.strftime('%H:%M:%S')}] 等待日志文件创建...")
            time.sleep(POLL_INTERVAL)
            continue

        if waiting_for_file:
            log_fn(f"  [{time.strftime('%H:%M:%S')}] 日志文件已创建,开始追踪...", "highlight")
            waiting_for_file = False
            last_change_time = time.time()

        # 获取当前行数
        _, stdout_wc, _ = client.exec_command(
            f"wc -l < '{log_file}' 2>/dev/null"
        )
        wc_str = stdout_wc.read().decode().strip()
        cur_lines = int(wc_str) if wc_str.isdigit() else 0
        log_changed = False

        # 新一轮执行可能会截断或重建同名日志。行数下降时必须
        # 重置基线,否则新日志超过旧日志行数前都会被误判为无变化。
        if cur_lines < last_line_count:
            log_fn(
                f"  [{time.strftime('%H:%M:%S')}] 检测到日志被截断/重建: "
                f"{last_line_count} -> {cur_lines} 行,重置监控基线",
                "highlight",
            )
            last_line_count = 0
            last_change_time = time.time()
            process_dead_since = None
            log_changed = True

        if cur_lines > last_line_count:
            new_count = cur_lines - last_line_count
            _, stdout_new, _ = client.exec_command(
                f"tail -n {new_count} '{log_file}' 2>/dev/null"
            )
            new_output = stdout_new.read().decode("utf-8", errors="replace")
            if new_output.strip():
                for line in new_output.splitlines():
                    log_fn(f"  | {line}")

                # 检测致命错误关键词
                for pattern in ERROR_PATTERNS:
                    if pattern in new_output:
                        log_fn(f">>> 检测到致命错误: {pattern}", "error")
                        return "errScript"

            last_line_count = cur_lines
            last_change_time = time.time()
            process_dead_since = None
            log_changed = True
        elif not log_changed:
            stall_secs = int(time.time() - last_change_time)
            log_fn(
                f"  [{time.strftime('%H:%M:%S')}] ({cur_lines} 行) "
                f"脚本运行中... (无变化 {stall_secs}s)"
            )

        # 先检查结束标志,再判断进程或日志是否卡住。
        _, stdout_tail, _ = client.exec_command(
            f"tail -n 5 '{log_file}' 2>/dev/null"
        )
        tail_output = stdout_tail.read().decode("utf-8", errors="replace")
        match = FINISH_PATTERN.search(tail_output)
        if match:
            result = match.group(1)
            result_lower = result.lower()
            if result_lower == "pass":
                tag = "success"
            elif result_lower in ("undefined", "unsupported"):
                tag = "highlight"
            else:
                tag = "error"
            log_fn(f">>> 脚本执行完毕,结果: {result.upper()}", tag)
            return result

        if not log_changed:
            stall_secs = int(time.time() - last_change_time)
            process_alive = None

            # 有任务关键词时,以远程进程状态为准。日志长时间静默
            # 只能告警,不能覆盖"进程仍存活"的事实。
            if process_keyword and stall_secs >= 30:
                _, stdout_pg, _ = client.exec_command(
                    f"pgrep -f '{process_keyword}' 2>/dev/null"
                )
                pids = stdout_pg.read().decode().strip()
                process_alive = bool(pids)
                if not process_alive:
                    if process_dead_since is None:
                        process_dead_since = time.time()
                        log_fn(
                            f"  [{time.strftime('%H:%M:%S')}] "
                            "远程进程已消失,等待确认...",
                            "error",
                        )
                    elif time.time() - process_dead_since >= 30:
                        log_fn(
                            ">>> 远程进程已不存在且日志无结束标志,"
                            "判定异常",
                            "error",
                        )
                        return "stall"
                else:
                    process_dead_since = None

            if stall_secs >= STALL_TIMEOUT:
                if process_keyword and process_alive:
                    log_fn(
                        f">>> 日志已静默 {STALL_TIMEOUT} 秒,但远程进程"
                        "仍在运行,继续等待",
                        "highlight",
                    )
                    # 避免每个轮询周期重复输出同一条告警。
                    last_change_time = time.time()
                elif not process_keyword:
                    log_fn(
                        f">>> 日志无变化超过 {STALL_TIMEOUT} 秒,"
                        "判定异常(兜底)",
                        "error",
                    )
                    return "stall"

        time.sleep(POLL_INTERVAL)


def find_new_log(client, finished_logs, monitor_dir):
    """查找最新的、还没监控过且尚未完成的日志文件
    
    Args:
        client: 已建立的SSH连接
        finished_logs: 已完成的日志文件集合
        monitor_dir: 监控目录路径
    
    Returns:
        日志文件路径或 None
    """
    files = find_latest_log(client, monitor_dir)
    for f in files:
        if f in finished_logs:
            continue
        _, stdout, _ = client.exec_command(f"tail -n 5 '{f}' 2>/dev/null")
        tail_output = stdout.read().decode("utf-8", errors="replace")
        if FINISH_PATTERN.search(tail_output):
            finished_logs.add(f)
            continue
        return f
    return None


def main_monitor(host, user, password, monitor_dir, popup_enabled):
    """监控模式主循环(命令行版本)
    
    Args:
        host: SSH主机地址
        user: SSH用户名
        password: SSH密码
        monitor_dir: 监控目录路径
        popup_enabled: 是否启用弹窗通知
    """
    finished_logs = set()
    print(f"=== 测试脚本监控工具 (监控模式) ===")
    print(f"服务器: {host}")
    print(f"持续运行中,Ctrl+C 退出\n")

    while True:
        try:
            # 使用连接管理器确保连接关闭
            with SSHConnectionManager(host, user, password) as client:
                log_file = find_new_log(client, finished_logs, monitor_dir)
            
            if not log_file:
                print(f"  [{time.strftime('%H:%M:%S')}] 等待新的测试脚本启动...")
                time.sleep(POLL_INTERVAL)
                continue

            print(f"\n发现新日志: {log_file}")
            result = monitor(log_file, host, user, password)

            if result:
                if popup_enabled:
                    show_popup(result)
                finished_logs.add(log_file)
                print(f"\n继续监控下一个脚本...\n")
            else:
                break

        except KeyboardInterrupt:
            print("\n手动退出监控")
            break
        except paramiko.SSHException as e:
            print(f"  SSH连接异常: {e},10秒后重试...")
            time.sleep(10)
        except OSError as e:
            print(f"  网络连接异常: {e},10秒后重试...")
            time.sleep(10)
        except Exception as e:
            print(f"  未知异常: {e},10秒后重试...")
            time.sleep(10)
