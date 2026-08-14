"""PyInstaller 打包入口: python run_monitor_tool.py 或打包此文件启动应用"""

import os
import sys

# 项目根(monitor_tool 包的上级目录)加入 sys.path, 保证直接运行与打包都能定位包
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from monitor_tool.__main__ import main


if __name__ == "__main__":
    main()
