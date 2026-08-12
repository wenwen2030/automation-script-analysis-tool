"""版本更新检测 — 通过 GitHub Releases API 检查新版本

功能:
- 自动检查更新(支持缓存,减少API调用)
- 自动下载exe文件(带进度显示)
- 数字签名验证(确保文件安全)
- 跳过版本功能
"""

import hashlib
import json
import os
import socket
import ssl
import sys
import threading
import time
import webbrowser
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

from ..config import APP_VERSION, GITHUB_REPO


# ============================================================================
# 配置常量
# ============================================================================

CACHE_DURATION = 24 * 3600  # 缓存有效期:24小时
MAX_RETRIES = 3  # 最大重试次数
RETRY_DELAY = 2  # 重试间隔(秒)
REQUEST_TIMEOUT = 10  # HTTP请求超时(秒)
NOTES_MAX_LENGTH = 2000  # 更新日志最大长度


# ============================================================================
# 文件路径工具
# ============================================================================

def _get_app_dir():
    """获取应用目录(用于存储缓存、配置等)"""
    if getattr(sys, 'frozen', False):
        # PyInstaller打包环境,exe所在目录
        return os.path.dirname(sys.executable)
    else:
        # Python解释器环境,项目根目录
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _get_cache_file():
    """获取缓存文件路径"""
    return os.path.join(_get_app_dir(), ".update_cache")


def _get_skip_version_file():
    """获取跳过版本记录文件路径"""
    return os.path.join(_get_app_dir(), ".skip_version")


def _get_download_dir():
    """获取下载目录"""
    download_dir = os.path.join(_get_app_dir(), "downloads")
    if not os.path.exists(download_dir):
        try:
            os.makedirs(download_dir)
        except:
            pass
    return download_dir


# ============================================================================
# 缓存管理
# ============================================================================

def _load_cache():
    """加载缓存,返回 (new_version, release_notes, download_url, timestamp) 或 None"""
    try:
        with open(_get_cache_file(), "r", encoding="utf-8") as f:
            data = json.load(f)
        timestamp = data.get("timestamp", 0)
        # 检查缓存是否过期
        if time.time() - timestamp > CACHE_DURATION:
            return None
        return (
            data.get("version"),
            data.get("notes"),
            data.get("download_url"),
            timestamp
        )
    except:
        return None


def _save_cache(version, notes, download_url):
    """保存缓存"""
    try:
        data = {
            "version": version,
            "notes": notes,
            "download_url": download_url,
            "timestamp": time.time()
        }
        with open(_get_cache_file(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except:
        pass


# ============================================================================
# 版本管理
# ============================================================================

def _load_skip_version():
    """加载用户跳过的版本号"""
    try:
        with open(_get_skip_version_file(), "r", encoding="utf-8") as f:
            return f.read().strip()
    except:
        return None


def _save_skip_version(version):
    """保存用户跳过的版本号"""
    try:
        with open(_get_skip_version_file(), "w", encoding="utf-8") as f:
            f.write(version)
    except:
        pass


def _parse_version(v):
    """将版本字符串解析为可比较的元组,支持 'v1.2.3' 或 '1.2.3'"""
    v = v.lstrip("vV")
    parts = []
    for p in v.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            # 非数字部分(如beta, rc)用负数标记,确保正式版大于预发布版
            parts.append(-1)
    return tuple(parts)


# ============================================================================
# GitHub API检查更新
# ============================================================================

def _check_update_sync(max_retries=MAX_RETRIES, use_cache=True):
    """同步检查更新,返回 (new_version, release_notes, download_url) 或 None
    
    Args:
        max_retries: 最大重试次数
        use_cache: 是否使用缓存
    """
    # 1. 尝试从缓存加载
    if use_cache:
        cached = _load_cache()
        if cached:
            version, notes, url, timestamp = cached
            # 检查是否跳过
            skip_ver = _load_skip_version()
            if not (skip_ver and _parse_version(skip_ver) >= _parse_version(version)):
                return version, notes, url
    
    # 2. 从GitHub API获取
    url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    req = Request(url, headers={
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": "MonitorTool-UpdateChecker",
    })

    data = None
    
    for attempt in range(max_retries):
        try:
            with urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                # 检查GitHub API限流
                rate_limit = resp.headers.get("X-RateLimit-Remaining")
                if rate_limit and int(rate_limit) <= 5:
                    # 剩余次数不足,记录日志但不阻塞
                    print(f"GitHub API rate limit low: {rate_limit} remaining")
                
                data = json.loads(resp.read().decode("utf-8"))
                break  # 成功获取数据,跳出重试循环
                
        except (URLError, HTTPError, OSError, socket.timeout, ssl.SSLError, json.JSONDecodeError) as e:
            if attempt < max_retries - 1:
                time.sleep(RETRY_DELAY)
            else:
                # 最后一次重试也失败
                return None
    
    # 成功获取数据后的处理
    if not data:
        return None

    tag = data.get("tag_name", "")
    if not tag:
        return None

    remote_ver = _parse_version(tag)
    local_ver = _parse_version(APP_VERSION)

    if remote_ver <= local_ver:
        return None

    # 检查用户是否跳过了此版本
    skip_ver = _load_skip_version()
    if skip_ver and _parse_version(skip_ver) >= remote_ver:
        return None

    # 获取下载链接(优先 .exe asset,其次 release 页面)
    download_url = data.get("html_url", "")
    assets = data.get("assets", [])
    for asset in assets:
        name = asset.get("name", "").lower()
        if name.endswith(".exe"):
            download_url = asset.get("browser_download_url", download_url)
            break

    release_notes = data.get("body", "") or ""
    
    # 截断过长的更新日志
    if len(release_notes) > NOTES_MAX_LENGTH:
        release_notes = release_notes[:NOTES_MAX_LENGTH] + "\n\n... (更新内容过长,完整信息请访问GitHub Release页面)"
    
    # 保存到缓存
    _save_cache(tag, release_notes, download_url)
    
    return tag, release_notes, download_url


# ============================================================================
# 自动下载功能
# ============================================================================

def _download_file(url, dest_path, progress_callback=None):
    """下载文件,支持进度回调
    
    Args:
        url: 下载链接
        dest_path: 目标文件路径
        progress_callback: 进度回调函数 (downloaded_bytes, total_bytes) -> None
    
    Returns:
        bool: 下载成功返回True,否则False
    """
    try:
        req = Request(url, headers={
            "User-Agent": "MonitorTool-Downloader",
        })
        
        with urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            total_size = int(resp.headers.get("Content-Length", 0))
            downloaded = 0
            chunk_size = 8192
            
            with open(dest_path, "wb") as f:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    
                    f.write(chunk)
                    downloaded += len(chunk)
                    
                    if progress_callback:
                        progress_callback(downloaded, total_size)
        
        return True
    except Exception:
        # 下载失败,删除不完整的文件
        try:
            if os.path.exists(dest_path):
                os.remove(dest_path)
        except:
            pass
        return False


# ============================================================================
# 数字签名验证
# ============================================================================

def _verify_signature(exe_path):
    """验证exe文件的数字签名
    
    Args:
        exe_path: exe文件路径
    
    Returns:
        dict: {
            "valid": bool,  # 签名是否有效
            "publisher": str,  # 发布者名称(如果有效)
            "timestamp": str,  # 签名时间戳(如果有效)
            "error": str  # 错误信息(如果无效)
        }
    """
    try:
        # Windows平台使用PowerShell验证签名
        import subprocess
        
        # 获取签名信息
        result = subprocess.run(
            ["powershell", "-Command", 
             f"Get-AuthenticodeSignature '{exe_path}' | ConvertTo-Json"],
            capture_output=True,
            text=True,
            timeout=10
        )
        
        if result.returncode != 0:
            return {
                "valid": False,
                "error": "无法验证签名"
            }
        
        # 解析JSON输出
        sig_info = json.loads(result.stdout)
        status = sig_info.get("Status", "")
        
        if status == "Valid":
            # 提取发布者信息
            publisher = sig_info.get("SignerCertificate", {}).get("Subject", "未知")
            # 提取时间戳
            timestamp = sig_info.get("TimeStamperCertificate", {}).get("NotBefore", "")
            
            return {
                "valid": True,
                "publisher": publisher,
                "timestamp": timestamp
            }
        else:
            return {
                "valid": False,
                "error": f"签名状态: {status}"
            }
    
    except Exception as e:
        return {
            "valid": False,
            "error": str(e)
        }


# ============================================================================
# UI组件
# ============================================================================

def check_update(parent_window=None, root_window=None):
    """后台线程检查更新,有新版时弹窗提示

    Args:
        parent_window: Tk Toplevel 窗口,用于弹窗定位
        root_window: Tk root 窗口,用于调度after()
    """
    # 保存结果到闭包变量
    update_result = {"data": None}
    
    def _worker():
        result = _check_update_sync()
        update_result["data"] = result
    
    threading.Thread(target=_worker, daemon=True).start()
    
    # 使用定时器轮询结果(每100ms检查一次,最多检查50次=5秒)
    def _poll_result(attempt=0):
        if attempt > 50:  # 超时
            return
        
        if update_result["data"]:
            # 有结果了,显示对话框
            tag, notes, url = update_result["data"]
            _show_update_dialog_safe(parent_window, tag, notes, url)
        else:
            # 还没结果,继续轮询
            scheduler = root_window if root_window else parent_window
            if scheduler:
                scheduler.after(100, lambda: _poll_result(attempt + 1))
    
    # 开始轮询
    _poll_result()


def _show_update_dialog_safe(parent, version, notes, download_url):
    """安全的显示更新对话框(在主线程中调用,会检查窗口是否存在)"""
    try:
        # 在主线程中检查窗口是否存在
        if not parent.winfo_exists():
            print("[DEBUG] Parent window no longer exists")
            return
        _show_update_dialog(parent, version, notes, download_url)
    except Exception as e:
        print("[DEBUG] Failed to show dialog:", e)


def _show_update_dialog(parent, version, notes, download_url):
    """弹出更新提示对话框"""
    import tkinter as tk
    import tkinter.ttk as ttk

    dialog = tk.Toplevel(parent)
    dialog.title("发现新版本")
    dialog.geometry("500x400")
    dialog.resizable(True, True)
    dialog.transient(parent)
    dialog.grab_set()

    # 居中显示
    dialog.update_idletasks()
    try:
        x = parent.winfo_x() + (parent.winfo_width() - 500) // 2
        y = parent.winfo_y() + (parent.winfo_height() - 400) // 2
        dialog.geometry(f"+{x}+{y}")
    except:
        pass  # 窗口位置计算失败时使用默认位置

    frame = ttk.Frame(dialog, padding=16)
    frame.pack(fill="both", expand=True)

    # 标题
    ttk.Label(frame, text=f"🎉 新版本可用: {version}",
              font=("Segoe UI", 12, "bold")).pack(anchor="w")
    ttk.Label(frame, text=f"当前版本: v{APP_VERSION}",
              foreground="#888888").pack(anchor="w", pady=(2, 10))

    # 更新日志
    ttk.Label(frame, text="更新内容:", font=("Segoe UI", 9, "bold")).pack(anchor="w")
    notes_text = tk.Text(
        frame, wrap=tk.WORD, height=14,
        font=("Consolas", 9),
        borderwidth=1, relief="solid", highlightthickness=0,
    )
    notes_text.pack(fill="both", expand=True, pady=(4, 10))
    notes_text.insert(tk.END, notes if notes else "(无更新说明)")
    notes_text.config(state=tk.DISABLED)

    # 按钮
    btn_frame = ttk.Frame(frame)
    btn_frame.pack(fill="x")

    def _download():
        """自动下载exe"""
        _start_download(dialog, version, download_url)

    def _open_browser():
        """打开浏览器下载"""
        try:
            webbrowser.open(download_url)
        except Exception:
            # 浏览器启动失败,尝试复制链接到剪贴板
            try:
                dialog.clipboard_clear()
                dialog.clipboard_append(download_url)
                from tkinter import messagebox
                messagebox.showinfo("提示", "浏览器启动失败,下载链接已复制到剪贴板", parent=dialog)
            except:
                pass
        finally:
            dialog.destroy()

    def _skip():
        """跳过此版本"""
        _save_skip_version(version)
        dialog.destroy()

    ttk.Button(btn_frame, text="自动下载", command=_download).pack(side="left", padx=(0, 8))
    ttk.Button(btn_frame, text="浏览器下载", command=_open_browser).pack(side="left", padx=(0, 8))
    ttk.Button(btn_frame, text="跳过此版本", command=_skip).pack(side="left")
    ttk.Button(btn_frame, text="稍后再说", command=dialog.destroy).pack(side="right")


def _start_download(parent_dialog, version, download_url):
    """开始下载更新"""
    import tkinter as tk
    import tkinter.ttk as ttk
    from tkinter import messagebox
    
    # 关闭更新提示对话框
    parent_dialog.destroy()
    
    # 创建下载进度对话框
    download_dialog = tk.Toplevel()
    download_dialog.title("下载更新")
    download_dialog.geometry("450x180")
    download_dialog.resizable(False, False)
    download_dialog.transient()
    download_dialog.grab_set()
    
    frame = ttk.Frame(download_dialog, padding=20)
    frame.pack(fill="both", expand=True)
    
    ttk.Label(frame, text=f"正在下载 {version}...", 
              font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 10))
    
    # 进度条
    progress = ttk.Progressbar(frame, mode='determinate', length=400)
    progress.pack(fill="x", pady=(0, 5))
    
    # 状态标签
    status_var = tk.StringVar(value="准备下载...")
    ttk.Label(frame, textvariable=status_var).pack(anchor="w", pady=(0, 10))
    
    # 下载状态(线程间通信)
    download_state = {
        "cancelled": False,
        "progress": (0, 0),
        "result": None,
    }
    
    def _progress_callback(downloaded, total):
        """下载进度回调"""
        download_state["progress"] = (downloaded, total)
    
    def _cancel():
        download_state["cancelled"] = True
        download_dialog.destroy()
    
    cancel_btn = ttk.Button(frame, text="取消", command=_cancel)
    cancel_btn.pack(side="right")
    
    def _download_worker():
        """下载工作线程"""
        exe_name = f"MonitorTool-{version}.exe"
        dest_path = os.path.join(_get_download_dir(), exe_name)
        
        success = _download_file(download_url, dest_path, _progress_callback)
        
        if download_state["cancelled"]:
            return
        
        if success:
            sig_result = _verify_signature(dest_path)
            download_state["result"] = ("success", sig_result, dest_path)
        else:
            download_state["result"] = "failed"
    
    # 启动下载线程
    threading.Thread(target=_download_worker, daemon=True).start()
    
    # 轮询下载状态
    def _poll_download():
        if download_state["cancelled"]:
            return
        
        downloaded, total = download_state["progress"]
        if total > 0:
            percent = (downloaded / total) * 100
            progress['value'] = percent
            status_var.set(f"已下载: {downloaded // 1024} KB / {total // 1024} KB ({percent:.1f}%)")
        elif downloaded > 0:
            status_var.set(f"已下载: {downloaded // 1024} KB")
        
        result = download_state["result"]
        if result:
            if result == "failed":
                _on_download_failed(download_dialog)
            else:
                _, sig_result, dest_path = result
                _on_download_complete(download_dialog, dest_path, sig_result, version)
        else:
            download_dialog.after(100, _poll_download)
    
    download_dialog.after(100, _poll_download)
    
    def _on_close():
        download_state["cancelled"] = True
    
    download_dialog.protocol("WM_DELETE_WINDOW", _on_close)


def _on_download_complete(dialog, exe_path, sig_result, version):
    """下载完成处理"""
    from tkinter import messagebox
    import tkinter.ttk as ttk
    
    dialog.destroy()
    
    if sig_result["valid"]:
        # 签名有效
        msg = f"下载完成!\n\n"
        msg += f"版本: {version}\n"
        msg += f"发布者: {sig_result.get('publisher', '未知')}\n"
        msg += f"文件: {exe_path}\n\n"
        msg += "是否立即安装新版本?"
        
        if messagebox.askyesno("下载完成", msg):
            # 创建更新脚本(用于替换exe并重启)
            _perform_update(exe_path)
    else:
        # 签名无效或无签名
        if "NotSigned" in str(sig_result.get('error', '')):
            # 无签名,显示警告但允许安装
            msg = f"⚠️ 此文件未经数字签名\n\n"
            msg += f"版本: {version}\n"
            msg += f"文件: {exe_path}\n\n"
            msg += "无法验证文件来源,是否仍要安装?"
            
            if messagebox.askyesno("安全警告", msg):
                _perform_update(exe_path)
        else:
            # 签名无效,建议删除
            msg = f"❌ 签名验证失败!\n\n"
            msg += f"文件: {exe_path}\n"
            msg += f"错误: {sig_result.get('error', '未知错误')}\n\n"
            msg += "文件可能被篡改,建议删除。\n是否删除此文件?"
            
            if messagebox.askyesno("安全警告", msg):
                try:
                    os.remove(exe_path)
                except:
                    pass


def _perform_update(new_exe_path):
    """执行更新(替换exe并重启)
    
    Args:
        new_exe_path: 新版本exe路径
    """
    import subprocess
    import sys
    from tkinter import messagebox
    
    # 获取当前exe路径
    current_exe = sys.executable
    
    # 创建更新批处理脚本
    update_script = os.path.join(os.path.dirname(new_exe_path), "update.bat")
    
    with open(update_script, "w") as f:
        f.write(f"""@echo off
echo 正在更新 MonitorTool...

REM 等待当前进程退出
timeout /t 2 /nobreak >nul

REM 备份旧版本
if exist "{current_exe}.old" del "{current_exe}.old"
if exist "{current_exe}" move "{current_exe}" "{current_exe}.old"

REM 安装新版本
move "{new_exe_path}" "{current_exe}"

REM 启动新版本
start "" "{current_exe}"

REM 删除更新脚本
(goto) 2>nul & del "%~f0"
""")
    
    # 运行更新脚本
    subprocess.Popen(["cmd", "/c", update_script], shell=True)
    
    # 退出当前应用
    messagebox.showinfo("更新", "更新程序已启动,应用将关闭...")
    sys.exit(0)


def _on_download_failed(dialog):
    """下载失败处理"""
    from tkinter import messagebox
    
    dialog.destroy()
    messagebox.showerror("下载失败", "下载更新失败,请检查网络连接或稍后重试")
