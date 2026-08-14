"""知识库匹配逻辑：归一化正则匹配 + 失败签名 + 模糊兜底 + 加权排序"""

import re
import math
from .storage import load_kb, batch_increment_hits
from .models import KBEntry, normalize_log_text

# 模糊检索时参与建索引的条目字段
_FUZZY_FIELDS = ("pattern", "cause", "evidence", "solution",
                 "script_name", "step_info", "category", "model", "chip")

# 模糊兜底最多返回的候选数
FUZZY_TOP_N = 3

# 模糊检索停用词(日志/测试框架里的通用 token, 无区分度)
_FUZZY_STOPWORDS = {
    "fail", "failed", "the", "a", "an", "and", "or", "of", "to", "in",
    "for", "on", "at", "by", "is", "are", "was", "were", "not", "as",
    "result", "expected", "below", "line", "proc", "pica8checktext",
    "checktext", "vs", "succeed", "success",
}


def match_knowledge(text, script_name="", step_info="", fail_contexts=None,
                    same_script_first=True):
    """匹配失败日志，返回命中的条目列表（按加权分数降序）

    Args:
        text: 日志全文
        script_name: 当前脚本名（用于加权匹配）
        step_info: 当前Step信息（用于加权匹配）
        fail_contexts: analyzer 提取的失败上下文列表, 每项含 line/expected/got/step/phenomenon;
            用于构造"失败签名"查询, 提升模糊检索质量
        same_script_first: 为 True 时优先返回与当前脚本名相同的条目；
            若当前脚本无同名条目，则兜底返回全量候选（其他脚本的相似条目）

    返回条目列表, 每条带运行时属性:
        _match_type: "pattern"（规则层命中）或 "fuzzy"（模糊候选, 需人工确认）
        _match_score: 匹配/排序分数
    """
    # 根据脚本类型切换知识库表格
    from .storage import set_kb_table
    script_type = infer_script_type(script_name)
    set_kb_table(script_type)
    
    entries = load_kb()
    norm_text = normalize_log_text(text or "")
    query = _build_query_text(text, fail_contexts, script_name, step_info)
    matched, fuzzy = [], []
    fuzzy_index = None
    
    # 1) 规则层: 归一化后的正则/文本匹配
    for entry in entries:
        if entry.matches(norm_text, normalized=True):
            entry._match_type = "pattern"
            matched.append(entry)
        else:
            if fuzzy_index is None:
                fuzzy_index = _build_fuzzy_index(entries)
                query_tokens = _tokenize(query)
                idf = _compute_idf(fuzzy_index)
            score = _fuzzy_score(query_tokens, _entry_text(entry), idf)
            if score > 0:
                entry._match_type = "fuzzy"
                entry._match_score = score
                fuzzy.append(entry)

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
            if (step_info.lower() in entry.step_info.lower()
                    or entry.step_info.lower() in step_info.lower()):
                score += 30
        # 规则层命中显著优先于模糊候选
        if entry._match_type == "pattern":
            score += 50
        return score

    for e in matched:
        e._match_score = _score(e)
    matched.sort(key=lambda e: e._match_score, reverse=True)

    fuzzy.sort(key=lambda e: e._match_score, reverse=True)
    fuzzy = fuzzy[:FUZZY_TOP_N]

    # 批量增加命中计数，一次性保存
    if matched:
        batch_increment_hits(matched)

    result = matched + fuzzy

    # 同脚本优先：有同脚本条目时只返回同脚本；没有则兜底全量候选
    if same_script_first and script_name:
        target = script_name.strip().lower()
        same = [e for e in result
                if (e.script_name or "").strip().lower() == target]
        if same:
            return same

    return result


def _build_query_text(text, fail_contexts, script_name, step_info):
    """构造"失败签名"查询文本: 优先用结构化失败上下文, 否则退化为从全文提取 Fail/错误行"""
    parts = []
    if fail_contexts:
        for fc in list(fail_contexts)[:8]:
            if isinstance(fc, dict):
                line = fc.get("line")
                if not line and fc.get("context"):
                    line = "\n".join(str(l) for _, l in list(fc["context"])[:5])
            else:
                line = None
            if line:
                parts.append(str(line))
            exp = fc.get("expected") if isinstance(fc, dict) else None
            got = fc.get("got") if isinstance(fc, dict) else None
            if exp:
                parts.append("expected %s" % exp)
            if got:
                parts.append("got %s" % got)
            phen = fc.get("phenomenon") if isinstance(fc, dict) else None
            if phen:
                parts.append(str(phen))
            step = fc.get("step") if isinstance(fc, dict) else None
            if step:
                parts.append("step %s %s" % (step.get("step_no", ""), step.get("step_desc", "")))
    else:
        # 从全文提取 Fail / #Err / errExe 行及前后上下文作为查询
        lines = (text or "").splitlines()
        hit_idx = [i for i, ln in enumerate(lines)
                   if re.search(r"Fail|#Err|errExe", ln, re.I)]
        seen = set()
        for i in hit_idx[:10]:
            for j in range(max(0, i - 2), min(len(lines), i + 8)):
                if j not in seen:
                    seen.add(j)
                    parts.append(lines[j])
    if script_name:
        parts.append(script_name)
    if step_info:
        parts.append(step_info)
    return normalize_log_text("\n".join(parts))


def _tokenize(text):
    """轻量分词: 英文/数字词 + 中文连续串按二元组切分(无需外部分词库)"""
    text = (text or "").lower()
    tokens = re.findall(r"[a-z0-9_]+", text)
    for seq in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(seq) == 1:
            tokens.append(seq)
        else:
            tokens.extend(seq[i:i + 2] for i in range(len(seq) - 1))
    return tokens


def _entry_text(entry):
    """条目参与模糊检索的合并文本"""
    return " ".join(str(getattr(entry, f, "") or "") for f in _FUZZY_FIELDS)


def _build_fuzzy_index(entries):
    """预计算所有条目的分词结果(每个条目只算一次)"""
    return [(_tokenize(_entry_text(e)), e) for e in entries]


def _compute_idf(fuzzy_index):
    """基于当前知识库语料计算 token 的 IDF 权重, 抑制 fail/failed 等泛化 token"""
    n_docs = max(len(fuzzy_index), 1)
    df = {}
    for toks, _ in fuzzy_index:
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    return {t: math.log((n_docs + 1) / (c + 1)) + 1.0 for t, c in df.items()}


def _fuzzy_score(query_tokens, doc_text, idf):
    """基于 token 重叠 + IDF 权重的近似检索分数(无需外部依赖)"""
    if not query_tokens:
        return 0.0
    d_tokens = _tokenize(doc_text)
    if not d_tokens:
        return 0.0
    q_set = {t for t in query_tokens if t not in _FUZZY_STOPWORDS}
    d_set = {t for t in d_tokens if t not in _FUZZY_STOPWORDS}
    if not q_set or not d_set:
        return 0.0
    overlap = q_set & d_set
    if not overlap:
        return 0.0
    d_counts = {}
    for t in d_tokens:
        d_counts[t] = d_counts.get(t, 0) + 1
    score = 0.0
    for t in overlap:
        w = idf.get(t, 1.0) if idf else 1.0
        score += w * (1.0 + 0.5 * min(d_counts.get(t, 1), 3))
    score = score / (len(q_set) ** 0.6 + len(d_set) ** 0.4)
    return round(score, 4)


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
