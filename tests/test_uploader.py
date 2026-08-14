"""上传逻辑测试: 规划 / 远端目标 / mock SFTP 递归上传"""

import os

from monitor_tool.execution import uploader


class FakeSFTP:
    def __init__(self):
        self.dirs = set()
        self.puts = []

    def stat(self, path):
        raise IOError("not exist")  # 模拟目录不存在, 触发 mkdir

    def mkdir(self, path):
        self.dirs.add(path)

    def put(self, local, remote):
        self.puts.append((os.path.normpath(local), remote))

    def close(self):
        pass


class FakeClient:
    def __init__(self):
        self.sftp = FakeSFTP()
        self.cmd = None

    def set_missing_host_key_policy(self, policy):
        pass

    def connect(self, *a, **k):
        pass

    def open_sftp(self):
        return self.sftp

    def exec_command(self, cmd):
        self.cmd = cmd

        class _R:
            def read(self):
                return b"total 1\n-rw-r--r-- 1 root root 10 file.txt\n"

        return None, _R(), None

    def close(self):
        pass


def test_plan_upload_dir(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.txt").write_text("world")
    files, total = uploader.plan_upload(str(tmp_path))
    assert len(files) == 2
    assert total == 10


def test_plan_upload_missing():
    try:
        uploader.plan_upload(r"Z:\no_such_dir_xyz_12345")
        assert False, "应抛 FileNotFoundError"
    except FileNotFoundError:
        pass


def test_build_remote_target(tmp_path):
    assert uploader.build_remote_target(str(tmp_path), "/home/pica8/Log/Ableson.Niu") == \
        "/home/pica8/Log/Ableson.Niu/" + tmp_path.name
    f = tmp_path / "single.log"
    f.write_text("x")
    assert uploader.build_remote_target(str(f), "/home/x") == "/home/x/single.log"


def test_upload_directory_recursive(tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("hello")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.txt").write_text("world")

    fake = FakeClient()
    monkeypatch.setattr(uploader.paramiko, "SSHClient", lambda: fake)

    progress = []
    result = uploader.upload_directory(
        str(tmp_path), "10.0.0.1", "root", "pw", "/home/pica8/Log/Ableson.Niu",
        progress_cb=lambda i, n, p, s: progress.append((i, n)),
        verify=True,
    )
    base = tmp_path.name
    remotes = {r for _, r in fake.sftp.puts}
    assert remotes == {f"/home/pica8/Log/Ableson.Niu/{base}/a.txt",
                       f"/home/pica8/Log/Ableson.Niu/{base}/sub/b.txt"}
    assert f"/home/pica8/Log/Ableson.Niu/{base}/sub" in fake.sftp.dirs
    assert result["uploaded"] == 2
    assert result["bytes"] == 10
    assert "file.txt" in result["remote_ls"]
    assert fake.cmd.startswith("ls -l")
    assert len(progress) == 2


def test_upload_directory_single_file(tmp_path, monkeypatch):
    f = tmp_path / "single.log"
    f.write_text("x")
    fake = FakeClient()
    monkeypatch.setattr(uploader.paramiko, "SSHClient", lambda: fake)
    result = uploader.upload_directory(str(f), "h", "u", "p", "/home/x")
    assert fake.sftp.puts[0][1] == "/home/x/single.log"
    assert result["uploaded"] == 1
