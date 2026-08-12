"""知识库匹配逻辑：正则匹配 + 加权排序"""

import re
from .storage import load_kb, batch_increment_hits
from .models import KBEntry


def match_knowledge(text, script_name="", step_info=""):
    """匹配日志文本，返回命中的条目列表（按加权分数降序）

    Args:
        text: 日志全文
        script_name: 当前脚本名（用于加权匹配）
        step_info: 当前Step信息（用于加权匹配）
    """
    # 根据脚本类型切换知识库表格
    from .storage import set_kb_table
    script_type = infer_script_type(script_name)
    set_kb_table(script_type)
    
    entries = load_kb()
    matched = []
    
    # 使用预编译的正则匹配
    for entry in entries:
        if entry.matches(text):
            matched.append(entry)

    # 加权排序
    def _score(entry):
        score = entry.hit_count * 0.3
        # 脚本名匹配加权
        if script_name and entry.script_name:
            if script_name.lower() == entry.script_name.lower():
                score += 40
            elif _script_base(script_name) == _script_base(entry.script_name):
                # 同系列脚本（如 RateLimit_01_01 和 RateLimit_01_02）
                score += 20
        # Step匹配加权
        if step_info and entry.step_info:
            if step_info.lower() in entry.step_info.lower() or entry.step_info.lower() in step_info.lower():
                score += 30
        return score

    matched.sort(key=_score, reverse=True)

    # 批量增加命中计数，一次性保存
    if matched:
        batch_increment_hits(matched)

    return matched


def _script_base(name):
    """提取脚本名的基础部分（去掉末尾数字编号）
    例: RateLimit_01_02 → RateLimit_01, SnmpWalk_02_05 → SnmpWalk_02
    """
    parts = name.rsplit("_", 1)
    if len(parts) == 2 and parts[1].isdigit():
        return parts[0]
    return name


def infer_topo_type(script_name: str) -> str:
    """从脚本名推断拓扑类型
    
    规则:
    1. 脚本名包含特定关键词(如"topo", "network", "mesh"等) → 组网
    2. 脚本名以特定模式结尾(如"_nn_01", nn表示网络拓扑编号) → 组网
    3. 默认 → 单机
    
    注: 这只是初步推断,用户可在添加时手动修改
    """
    if not script_name:
        return "未知"
    
    name_lower = script_name.lower()
    
    # 组网脚本的关键词
    network_keywords = [
        "topo", "network", "mesh", "ring", "spine", "leaf", 
        "mclag", "mlag", "vrrp", "lacp", "stack",
        "bgp", "ospf", "isis", "vxlan", "evpn", "mvpn",
        "p2p", "dual", "multi", "cluster"
    ]
    
    # 检查关键词
    for kw in network_keywords:
        if kw in name_lower:
            return "组网"
    
    # 检查脚本名模式 (如 *_01_01 最后两位是01通常表示单机)
    # 这需要更复杂的规则,暂时用简单匹配
    parts = script_name.replace('.', '_').split('_')
    if len(parts) >= 3:
        # 检查倒数第二部分是否为数字
        try:
            num = int(parts[-2])
            # 某些编号范围代表组网(如10以上)
            if num >= 10:
                return "组网"
        except ValueError:
            pass
    
    return "单机"


def infer_script_type(script_name: str) -> str:
    """从脚本名推断脚本类型(TCL/Python)
    
    规则:
    1. 以.tcl结尾 → TCL
    2. 以.py结尾或test_开头 → Python
    3. 其他 → 未知
    """
    if not script_name:
        return "未知"
    
    if script_name.lower().endswith('.tcl'):
        return "TCL"
    elif script_name.lower().endswith('.py') or script_name.startswith('test_'):
        return "Python"
    
    return "TCL"  # 默认TCL(兼容旧数据)
