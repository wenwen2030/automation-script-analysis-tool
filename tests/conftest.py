"""pytest 公共配置: 把项目根目录(含 monitor_tool 包)加入 sys.path"""

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # tests -> monitor_tool -> D:\Kiro
sys.path.insert(0, str(PROJECT_ROOT))
