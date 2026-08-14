"""知识库数据模型"""

import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional

# 分类定义
CATEGORIES = [
    "环境问题",
    "功能bug",
    "时序问题",
    "脚本问题",
    "配置问题",
    "硬件问题",
    "平台不支持",
    "随机性问题",
    "其他",
]

# 拓扑类型定义
TOPO_TYPES = [
    "单机",
    "组网",
    "未知",
]


@dataclass
class KBEntry:
    pattern: str              # 匹配模式（正则或关键词）
    cause: str                # 根因描述
    solution: str = ""        # 解决方法
    category: str = "其他"    # 分类
    script_name: str = ""     # 来源脚本名
    step_info: str = ""       # 来源 Step 信息
    added_by: str = ""        # 添加人
    added_at: str = ""        # 添加时间
    hit_count: int = 0        # 命中次数
    topo_type: str = ""       # 拓扑类型: 单机/组网/未知

    # 飞书新表结构字段(兼容旧数据)
    evidence: str = ""        # 辅证(Expected/Got/关键日志行)
    model: str = ""           # 测试机型
    chip: str = ""            # 芯片类型
    version: str = ""         # 测试版本
    report: str = ""          # 所在的自动化测试报告(链接/标题)
    modified_at: str = ""     # 修改时间
    
    # 多条件匹配
    secondary_patterns: list = field(default_factory=list)  # 辅助匹配条件(全部满足才算命中)
    exclude_patterns: list = field(default_factory=list)    # 排除条件(任一满足则不命中)
    
    # 运行时缓存(不序列化)
    _is_regex: bool = field(init=False, repr=False, default=False)
    _compiled_pattern: re.Pattern = field(init=False, repr=False, default=None)
    _pattern_type: str = field(init=False, repr=False, default="unknown")  # regex/text/empty
    _compiled_secondary: list = field(init=False, repr=False, default_factory=list)
    _compiled_exclude: list = field(init=False, repr=False, default_factory=list)

    def __post_init__(self):
        if not self.added_at:
            self.added_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        # 预编译正则
        self._classify_and_compile_pattern()

    def _classify_and_compile_pattern(self):
        """分类并编译匹配模式"""
        if not self.pattern or not self.pattern.strip():
            self._pattern_type = "empty"
            return
        
        # 尝试作为正则编译
        try:
            self._compiled_pattern = re.compile(self.pattern, re.IGNORECASE)
            self._pattern_type = "regex"
            self._is_regex = True
        except re.error:
            # 不是有效正则,作为纯文本处理
            self._pattern_type = "text"
            self._is_regex = False
        
        # 编译辅助条件
        self._compiled_secondary = []
        for p in (self.secondary_patterns or []):
            try:
                self._compiled_secondary.append(("regex", re.compile(p, re.IGNORECASE)))
            except re.error:
                self._compiled_secondary.append(("text", p))
        
        # 编译排除条件
        self._compiled_exclude = []
        for p in (self.exclude_patterns or []):
            try:
                self._compiled_exclude.append(("regex", re.compile(p, re.IGNORECASE)))
            except re.error:
                self._compiled_exclude.append(("text", p))

    def matches(self, text: str, normalized: bool = False) -> bool:
        """匹配文本,返回是否命中
        
        匹配逻辑:
        1. 主pattern必须匹配
        2. 所有secondary_patterns必须匹配
        3. 任一exclude_patterns匹配则排除

        Args:
            text: 待匹配文本(日志全文或片段)
            normalized: 是否对文本/纯文本模式做归一化(掩码 IP/MAC/数字等易变 token)
        """
        if self._pattern_type == "empty":
            return False

        if normalized:
            text = normalize_log_text(text)
            text_pattern = normalize_log_text(self.pattern)
        else:
            text_pattern = self.pattern
        
        # 1. 主pattern匹配
        if self._pattern_type == "regex":
            try:
                if not self._compiled_pattern.search(text):
                    return False
            except Exception:
                return False
        else:
            if text_pattern.lower() not in text.lower():
                return False
        
        # 2. 辅助条件检查(全部满足)
        for ptype, pobj in self._compiled_secondary:
            if ptype == "regex":
                if not pobj.search(text):
                    return False
            else:
                p = normalize_log_text(pobj) if normalized else pobj
                if p.lower() not in text.lower():
                    return False
        
        # 3. 排除条件检查(任一满足则排除)
        for ptype, pobj in self._compiled_exclude:
            if ptype == "regex":
                if pobj.search(text):
                    return False
            else:
                p = normalize_log_text(pobj) if normalized else pobj
                if p.lower() in text.lower():
                    return False
        
        return True

    def to_dict(self):
        d = {
            "pattern": self.pattern,
            "cause": self.cause,
            "solution": self.solution,
            "category": self.category,
            "script_name": self.script_name,
            "step_info": self.step_info,
            "added_by": self.added_by,
            "added_at": self.added_at,
            "hit_count": self.hit_count,
        }
        # 只在非空时添加新字段(兼容旧数据)
        if self.topo_type:
            d["topo_type"] = self.topo_type
        if self.evidence:
            d["evidence"] = self.evidence
        if self.model:
            d["model"] = self.model
        if self.chip:
            d["chip"] = self.chip
        if self.version:
            d["version"] = self.version
        if self.report:
            d["report"] = self.report
        if self.modified_at:
            d["modified_at"] = self.modified_at
        if self.secondary_patterns:
            d["secondary_patterns"] = self.secondary_patterns
        if self.exclude_patterns:
            d["exclude_patterns"] = self.exclude_patterns
        return d

    @classmethod
    def from_dict(cls, d):
        # 兼容旧格式（没有新字段的条目）
        entry = cls(
            pattern=d.get("pattern", ""),
            cause=d.get("cause", ""),
            solution=d.get("solution", ""),
            category=d.get("category", "其他"),
            script_name=d.get("script_name", ""),
            step_info=d.get("step_info", ""),
            added_by=d.get("added_by", ""),
            added_at=d.get("added_at", ""),
            hit_count=d.get("hit_count", 0),
            topo_type=d.get("topo_type", ""),
            evidence=d.get("evidence", ""),
            model=d.get("model", ""),
            chip=d.get("chip", ""),
            version=d.get("version", ""),
            report=d.get("report", ""),
            modified_at=d.get("modified_at", ""),
            secondary_patterns=d.get("secondary_patterns", []),
            exclude_patterns=d.get("exclude_patterns", []),
        )
        return entry


def normalize_log_text(text):
    """把日志中易变的 token 掩码为占位符,提升匹配鲁棒性

    当前掩码: 时间 HH:MM:SS / IPv4 / MAC / 十六进制 0x...
    """
    if not text:
        return text
    text = re.sub(r"\b\d{1,2}:\d{2}:\d{2}\b", "<TIME>", text)
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<IP>", text)
    text = re.sub(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b", "<MAC>", text)
    text = re.sub(r"\b0[xX][0-9A-Fa-f]+\b", "<HEX>", text)
    return text
