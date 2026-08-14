"""日志/文件上传: paramiko SFTP 递归上传(等价 scp -r)"""

import os

import paramiko


def plan_upload(local_path):
    """规划上传: 校验本地路径并统计文件清单与总大小

    Args:
        local_path: 本地文件或目录

    Returns:
        (files: list[str], total_bytes: int)

    Raises:
        FileNotFoundError: 本地路径不存在
    """
    local_path = os.path.abspath(local_path)
    if not os.path.exists(local_path):
        raise FileNotFoundError(f"本地路径不存在: {local_path}")

    files = []
    total = 0
    if os.path.isfile(local_path):
        files = [local_path]
        total = os.path.getsize(local_path)
    else:
        for root, _dirs, names in os.walk(local_path):
            for name in names:
                p = os.path.join(root, name)
                files.append(p)
                total += os.path.getsize(p)
    return files, total


def build_remote_target(local_path, remote_dir):
    """构造远端目标路径(等价 scp -r <local> <remote_dir>/ → remote_dir/<basename>)"""
    local_path = os.path.abspath(local_path)
    base = os.path.basename(os.path.normpath(local_path)) or local_path
    remote_dir = (remote_dir or "").strip().rstrip("/")
    return f"{remote_dir}/{base}"


def _ensure_remote_dir(sftp, remote_dir):
    """递归创建远端目录(已存在则跳过)"""
    if not remote_dir or remote_dir == "/":
        return
    parts = [p for p in remote_dir.replace("\\", "/").split("/") if p]
    cur = ""
    for part in parts:
        cur += "/" + part
        try:
            sftp.stat(cur)
        except IOError:
            try:
                sftp.mkdir(cur)
            except IOError:
                pass


def upload_directory(local_path, host, user, password, remote_dir,
                     progress_cb=None, cancel_event=None, timeout=20, verify=True):
    """SFTP 递归上传目录/文件到远端

    Args:
        local_path: 本地文件或目录
        host/user/password: SSH 连接信息
        remote_dir: 远端目标父目录(如 /home/pica8/Log/Ableson.Niu)
        progress_cb: 可选, 每传完一个文件回调 (index, total, local_file, file_size)
        cancel_event: 可选, threading.Event, 置位则停止后续上传
        timeout: 连接超时(秒)
        verify: 上传完成后在远端执行 ls -l 返回回显

    Returns:
        dict: total_files/uploaded/bytes/target_dir/remote_ls/errors/cancelled
    """
    files, _total = plan_upload(local_path)
    local_is_dir = os.path.isdir(os.path.abspath(local_path))
    target_dir = build_remote_target(local_path, remote_dir)

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, username=user, password=password, timeout=timeout,
                   look_for_keys=False, allow_agent=False)
    sftp = client.open_sftp()
    errors = []
    uploaded = 0
    done_bytes = 0
    cancelled = False
    try:
        _ensure_remote_dir(sftp, target_dir if local_is_dir else os.path.dirname(target_dir))
        for i, local_file in enumerate(files, 1):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            if local_is_dir:
                rel = os.path.relpath(local_file, os.path.abspath(local_path)).replace("\\", "/")
                remote_path = f"{target_dir}/{rel}"
            else:
                remote_path = target_dir
            _ensure_remote_dir(sftp, os.path.dirname(remote_path))
            size = os.path.getsize(local_file)
            sftp.put(local_file, remote_path)
            uploaded += 1
            done_bytes += size
            if progress_cb:
                progress_cb(i, len(files), local_file, size)
        remote_ls = ""
        if verify and uploaded and not errors:
            _stdin, stdout, _stderr = client.exec_command(f"ls -l {target_dir}")
            remote_ls = stdout.read().decode("utf-8", errors="replace")
    except Exception as e:
        errors.append(str(e))
    finally:
        try:
            sftp.close()
        except Exception:
            pass
        client.close()

    return {
        "total_files": len(files),
        "uploaded": uploaded,
        "bytes": done_bytes,
        "target_dir": target_dir,
        "remote_ls": remote_ls,
        "errors": errors,
        "cancelled": cancelled,
    }
