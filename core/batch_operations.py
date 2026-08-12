"""批量执行操作逻辑 - 从batch_panel.py拆分出来的核心业务逻辑"""

import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import paramiko

from ..ssh_utils import get_ssh_client


class BatchExecutor:
    """批量执行器 - 封装批量执行脚本的核心逻辑"""
    
    def __init__(self, host, user, password, monitor_dir, automation_cmd, dut_name):
        self.host = host
        self.user = user
        self.password = password
        self.monitor_dir = monitor_dir
        self.automation_cmd = automation_cmd
        self.dut_name = dut_name
    
    def execute_script(self, script_name, log_callback=None):
        """执行单个脚本
        
        Args:
            script_name: 脚本名
            log_callback: 日志回调函数
            
        Returns:
            (success: bool, result: str, duration: float)
        """
        start_time = time.time()
        try:
            client = get_ssh_client(self.host, self.user, self.password)
            
            # 构建执行命令
            cmd = f"cd {self.monitor_dir} && {self.automation_cmd} {self.dut_name} {script_name}"
            
            if log_callback:
                log_callback(f"执行命令: {cmd}", "info")
            
            # 异步执行,不等待命令完成
            client.exec_command(cmd)
            
            # 等待日志文件出现
            log_file = f"{self.monitor_dir}/{script_name}.txt"
            max_wait = 30
            for i in range(max_wait):
                time.sleep(1)
                _, stdout, _ = client.exec_command(f"test -f {log_file} && echo exists")
                if "exists" in stdout.read().decode():
                    if log_callback:
                        log_callback(f"日志文件已创建: {log_file}", "success")
                    break
            
            duration = time.time() - start_time
            return True, "started", duration
            
        except Exception as e:
            duration = time.time() - start_time
            if log_callback:
                log_callback(f"执行失败: {e}", "error")
            return False, str(e), duration
    
    def kill_remote_process(self, script_name, log_callback=None):
        """终止远程脚本进程
        
        Args:
            script_name: 脚本名
            log_callback: 日志回调函数
        """
        try:
            client = get_ssh_client(self.host, self.user, self.password)
            
            # 先尝试优雅终止
            kill_cmd = f"pkill -f '{self.dut_name} {script_name}'"
            client.exec_command(kill_cmd)
            time.sleep(1)
            
            # 强制终止
            kill_cmd2 = f"pkill -9 -f '{self.dut_name} {script_name}'"
            client.exec_command(kill_cmd2)
            
            if log_callback:
                log_callback(f"已终止远程进程: {script_name}", "highlight")
                
        except Exception as e:
            if log_callback:
                log_callback(f"终止远程进程失败: {e}", "error")
    
    def restore_device_config(self, dut_devices, dut_user, dut_pass, log_callback=None):
        """恢复交换机配置
        
        Args:
            dut_devices: 设备列表 [{'role': 'DUT1', 'ip': '10.0.0.1'}, ...]
            dut_user: SSH用户名
            dut_pass: SSH密码
            log_callback: 日志回调函数
        """
        if not dut_devices:
            if log_callback:
                log_callback("未配置 DUT 设备，跳过交换机配置恢复")
            return
        
        def _restore_one(dev):
            """恢复单台设备配置"""
            role = dev.get("role", "DUT")
            ip = dev.get("ip", "")
            label = f"{role}({ip})"
            
            try:
                if log_callback:
                    log_callback(f"正在连接 {label} 恢复配置...", "highlight")
                
                dut_client = get_ssh_client(ip, dut_user, dut_pass, timeout=15)
                shell = dut_client.invoke_shell(width=200, height=50)
                time.sleep(1)
                
                if shell.recv_ready():
                    shell.recv(65535)
                
                shell.send("configure\n")
                time.sleep(2)
                shell.send("load override /cftmp/pica_startup.boot\n")
                time.sleep(5)
                shell.send("commit\n")
                
                # 轮询等待commit完成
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
                
                # 兜底读取
                time.sleep(1)
                while shell.recv_ready():
                    output += shell.recv(65535)
                
                output_str = output.decode('utf-8', errors='replace')
                if log_callback:
                    log_callback(f"{label} 输出: {output_str}")
                
                if commit_ok:
                    if log_callback:
                        log_callback(f"{label} 配置已恢复 ✓", "success")
                else:
                    if log_callback:
                        log_callback(f"{label} commit 可能失败，请手动检查!", "error")
                
                shell.send("exit\n")
                time.sleep(1)
                
                return label, commit_ok
                
            except Exception as e:
                if log_callback:
                    log_callback(f"{label} 配置恢复失败: {e}", "error")
                return label, False
        
        # 过滤有效设备
        valid_devices = [d for d in dut_devices if d.get("ip", "")]
        ok_list = []
        fail_list = []
        
        if len(valid_devices) <= 1:
            # 单设备串行
            for dev in valid_devices:
                label, ok = _restore_one(dev)
                (ok_list if ok else fail_list).append(label)
        else:
            # 多设备并行
            if log_callback:
                log_callback(f"正在并行恢复 {len(valid_devices)} 台设备...", "highlight")
            
            with ThreadPoolExecutor(max_workers=len(valid_devices)) as executor:
                futures = {executor.submit(_restore_one, d): d for d in valid_devices}
                for future in as_completed(futures):
                    label, ok = future.result()
                    (ok_list if ok else fail_list).append(label)
        
        return ok_list, fail_list
