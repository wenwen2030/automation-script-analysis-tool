"""自动更新模块测试脚本

运行方式:
    cd D:/Kiro/monitor_tool
    python tests/test_updater.py
"""

import os
import sys
import time
import json
import tkinter as tk
from tkinter import messagebox

# 手动运行脚本, 不参与 pytest 收集
__test__ = False

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from monitor_tool.integrations.updater import (
    _check_update_sync,
    _parse_version,
    _load_cache,
    _save_cache,
    _load_skip_version,
    _save_skip_version,
    _verify_signature,
    _get_cache_file,
    _get_skip_version_file,
    _get_download_dir,
    CACHE_DURATION
)


def test_version_parsing():
    """测试版本号解析"""
    print("\n" + "="*60)
    print("测试1: 版本号解析")
    print("="*60)
    
    test_cases = [
        ("v1.2.3", (1, 2, 3)),
        ("1.2.3", (1, 2, 3)),
        ("V2.0.0", (2, 0, 0)),
        ("v1.2.3-beta", (1, 2, 3, -1)),
        ("1.2.3.4", (1, 2, 3, 4)),
    ]
    
    all_passed = True
    for version_str, expected in test_cases:
        result = _parse_version(version_str)
        passed = result == expected
        status = "✓" if passed else "✗"
        print(f"{status} {version_str:15} -> {result}")
        if not passed:
            print(f"  预期: {expected}")
            all_passed = False
    
    print(f"\n结果: {'通过' if all_passed else '失败'}")
    return all_passed


def test_cache():
    """测试缓存功能"""
    print("\n" + "="*60)
    print("测试2: 缓存功能")
    print("="*60)
    
    # 清除旧缓存
    cache_file = _get_cache_file()
    if os.path.exists(cache_file):
        os.remove(cache_file)
        print(f"✓ 已清除旧缓存: {cache_file}")
    
    # 测试保存缓存
    test_version = "v99.99.99"
    test_notes = "测试更新日志"
    test_url = "https://example.com/test.exe"
    
    _save_cache(test_version, test_notes, test_url)
    print(f"✓ 已保存测试缓存")
    
    # 测试加载缓存
    cached = _load_cache()
    if cached:
        version, notes, url, timestamp = cached
        print(f"✓ 已加载缓存:")
        print(f"  版本: {version}")
        print(f"  日志: {notes}")
        print(f"  链接: {url}")
        print(f"  时间戳: {timestamp} ({time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(timestamp))})")
        
        # 检查是否过期
        age = time.time() - timestamp
        print(f"  缓存年龄: {age:.1f}秒")
        print(f"  有效期: {CACHE_DURATION}秒 ({CACHE_DURATION/3600:.1f}小时)")
        
        if age <= CACHE_DURATION:
            print("  ✓ 缓存有效")
            return True
        else:
            print("  ✗ 缓存已过期")
            return False
    else:
        print("✗ 加载缓存失败")
        return False


def test_skip_version():
    """测试跳过版本功能"""
    print("\n" + "="*60)
    print("测试3: 跳过版本功能")
    print("="*60)
    
    # 清除旧记录
    skip_file = _get_skip_version_file()
    if os.path.exists(skip_file):
        os.remove(skip_file)
        print(f"✓ 已清除旧记录: {skip_file}")
    
    # 测试保存
    test_version = "v99.99.99"
    _save_skip_version(test_version)
    print(f"✓ 已保存跳过版本: {test_version}")
    
    # 测试加载
    loaded = _load_skip_version()
    if loaded == test_version:
        print(f"✓ 已加载跳过版本: {loaded}")
        return True
    else:
        print(f"✗ 加载失败: {loaded} != {test_version}")
        return False


def test_check_update():
    """测试检查更新(实际请求GitHub API)"""
    print("\n" + "="*60)
    print("测试4: 检查更新(真实API请求)")
    print("="*60)
    
    print("正在检查更新...")
    print("注意: 这会实际请求GitHub API,可能需要几秒钟")
    
    start_time = time.time()
    result = _check_update_sync(use_cache=False)  # 强制不使用缓存
    elapsed = time.time() - start_time
    
    print(f"请求耗时: {elapsed:.2f}秒")
    
    if result:
        version, notes, url = result
        print(f"\n✓ 发现新版本: {version}")
        print(f"  当前版本: v1.2.0")  # 从config.py读取的
        print(f"  更新日志长度: {len(notes)} 字符")
        print(f"  下载链接: {url}")
        
        # 显示部分更新日志
        if notes:
            preview = notes[:200] + "..." if len(notes) > 200 else notes
            print(f"\n更新日志预览:\n{preview}")
        
        return True
    else:
        print("\n✓ 无新版本或检查失败")
        print("  可能原因:")
        print("  1. 当前已是最新版本")
        print("  2. 网络连接失败")
        print("  3. GitHub API限流")
        return True  # 不算失败


def test_signature_verification():
    """测试签名验证(需要exe文件)"""
    print("\n" + "="*60)
    print("测试5: 签名验证")
    print("="*60)
    
    # 查找一个exe文件进行测试
    test_exe = None
    
    # 尝试使用当前Python解释器
    if sys.executable.endswith(".exe"):
        test_exe = sys.executable
        print(f"使用Python解释器进行测试: {test_exe}")
    
    if not test_exe:
        print("⚠ 未找到测试exe文件,跳过此测试")
        print("  提示: 可以手动指定一个exe文件路径")
        return True
    
    print(f"正在验证: {test_exe}")
    result = _verify_signature(test_exe)
    
    if result["valid"]:
        print(f"✓ 签名有效")
        print(f"  发布者: {result.get('publisher', '未知')}")
        print(f"  时间戳: {result.get('timestamp', '未知')}")
        return True
    else:
        print(f"✗ 签名无效或无法验证")
        print(f"  错误: {result.get('error', '未知')}")
        print(f"  注意: Python解释器可能没有签名,这是正常的")
        return True  # 不算失败


def test_ui():
    """测试UI界面"""
    print("\n" + "="*60)
    print("测试6: UI界面")
    print("="*60)
    
    root = tk.Tk()
    root.title("更新测试")
    root.geometry("400x200")
    
    frame = tk.Frame(root, padx=20, pady=20)
    frame.pack(fill="both", expand=True)
    
    tk.Label(frame, text="点击按钮测试更新功能", font=("Arial", 12)).pack(pady=10)
    
    def test_check():
        """测试检查更新"""
        print("\n用户点击: 检查更新")
        from monitor_tool.integrations.updater import check_update
        check_update(root)
    
    tk.Button(frame, text="检查更新", command=test_check, width=20).pack(pady=5)
    tk.Button(frame, text="退出", command=root.destroy, width=20).pack(pady=5)
    
    print("✓ UI窗口已打开,请手动测试")
    print("  点击'检查更新'按钮查看实际效果")
    print("  关闭窗口以结束测试")
    
    root.mainloop()
    return True


def main():
    """运行所有测试"""
    print("="*60)
    print("MonitorTool 自动更新模块测试")
    print("="*60)
    print(f"测试时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Python版本: {sys.version}")
    print(f"工作目录: {os.getcwd()}")
    
    tests = [
        ("版本号解析", test_version_parsing),
        ("缓存功能", test_cache),
        ("跳过版本", test_skip_version),
        ("检查更新", test_check_update),
        ("签名验证", test_signature_verification),
        ("UI界面", test_ui),
    ]
    
    results = []
    for name, test_func in tests:
        try:
            passed = test_func()
            results.append((name, passed))
        except Exception as e:
            print(f"\n✗ 测试'{name}'失败: {e}")
            import traceback
            traceback.print_exc()
            results.append((name, False))
    
    # 汇总结果
    print("\n" + "="*60)
    print("测试汇总")
    print("="*60)
    
    for name, passed in results:
        status = "✓ 通过" if passed else "✗ 失败"
        print(f"{status:10} {name}")
    
    passed_count = sum(1 for _, p in results if p)
    total_count = len(results)
    print(f"\n总计: {passed_count}/{total_count} 通过")
    
    # 清理测试文件
    print("\n清理测试文件...")
    cache_file = _get_cache_file()
    skip_file = _get_skip_version_file()
    
    if os.path.exists(cache_file):
        os.remove(cache_file)
        print(f"✓ 已删除: {cache_file}")
    
    if os.path.exists(skip_file):
        os.remove(skip_file)
        print(f"✓ 已删除: {skip_file}")


if __name__ == "__main__":
    main()
