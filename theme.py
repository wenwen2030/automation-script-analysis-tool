"""Sun Valley ttk 主题封装 + 语义色系统（参考 VS Code 语义色键）

设计：
- 语义色键（bg/surface/card_bg/border/fg/muted/accent/...）作为唯一取色入口，
  各界面不再硬编码 hex，统一调用 theme.color("key")。
- 3 套内置主题：dark_pro（暗色专业）、light_fresh（浅色清爽）、deep_blue（深蓝科技）。
- 兼容旧 API：set_current/get_current/palette/apply 用法不变；
  palette() 返回当前主题的语义色字典（含旧键 bg/fg/select_bg/select_fg/border）。
"""

import sv_ttk

# 主题名（新）与旧名（light/dark）的兼容映射
THEME_NAMES = ("dark_pro", "light_fresh", "deep_blue")

THEME_LABELS = {
    "dark_pro": "暗色专业",
    "light_fresh": "浅色清爽",
    "deep_blue": "深蓝科技",
}

# sv-ttk 亮/暗模式映射
_SV_MODE = {
    "dark_pro": "dark",
    "light_fresh": "light",
    "deep_blue": "dark",
}

# 当前主题
_current = "dark_pro"


def _canonical(name):
    """旧值 light/dark 映射到新主题名，其余原样返回"""
    if name == "light":
        return "light_fresh"
    if name == "dark":
        return "dark_pro"
    return name if name in THEME_NAMES else "dark_pro"


def set_current(name):
    global _current
    _current = _canonical(name)


def get_current():
    return _current


def get_label(name=None):
    return THEME_LABELS.get(_canonical(name) if name else _current, _current)


def apply(root):
    """应用主题到给定 Tk 根窗口（必须在 Tk() 创建之后调用）"""
    try:
        sv_ttk.set_theme(_SV_MODE[_current], root)
    except TypeError:
        # 老版本 sv_ttk 不接受 root 参数
        sv_ttk.set_theme(_SV_MODE[_current])


# 语义色键 -> 各主题色值
COLORS = {
    "dark_pro": {
        "bg": "#1e1e1e",
        "surface": "#252526",
        "card_bg": "#2d2d30",
        "border": "#3c3c3c",
        "fg": "#e8e8e8",
        "muted": "#9d9d9d",
        "accent": "#0078d4",
        "accent_fg": "#ffffff",
        "success": "#4ec9b0",
        "warning": "#d9822b",
        "danger": "#f14c4c",
        "selection": "#1e90ff",
        "selection_fg": "#ffffff",
        "select_bg": "#1e90ff",
        "select_fg": "#ffffff",
        "input_bg": "#333333",
        "terminal_bg": "#1e1e1e",
        "hover": "#3a3d41",
    },
    "light_fresh": {
        "bg": "#fafafa",
        "surface": "#ffffff",
        "card_bg": "#ffffff",
        "border": "#d8d8d8",
        "fg": "#1f1f1f",
        "muted": "#6f6f6f",
        "accent": "#107c41",
        "accent_fg": "#ffffff",
        "success": "#1aaa55",
        "warning": "#d9822b",
        "danger": "#d93025",
        "selection": "#d0e8d8",
        "selection_fg": "#0f3d20",
        "select_bg": "#107c41",
        "select_fg": "#ffffff",
        "input_bg": "#ffffff",
        "terminal_bg": "#1e1e1e",
        "hover": "#eef4ef",
    },
    "deep_blue": {
        "bg": "#0f1b2d",
        "surface": "#16263d",
        "card_bg": "#1c2f4a",
        "border": "#2c4060",
        "fg": "#e6f0ff",
        "muted": "#8fa8c8",
        "accent": "#38bdf8",
        "accent_fg": "#08131f",
        "success": "#34d399",
        "warning": "#fbbf24",
        "danger": "#f87171",
        "selection": "#1d4ed8",
        "selection_fg": "#ffffff",
        "select_bg": "#2563eb",
        "select_fg": "#ffffff",
        "input_bg": "#101f36",
        "terminal_bg": "#0a1420",
        "hover": "#24405f",
    },
}


def color(key, default="#888888"):
    """取当前主题的语义色值；键不存在时返回默认值"""
    return COLORS.get(_current, {}).get(key, default)


def palette():
    """返回当前主题的语义色字典（兼容旧调用方）"""
    return COLORS.get(_current, COLORS["dark_pro"])
