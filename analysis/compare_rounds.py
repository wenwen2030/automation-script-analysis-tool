"""跨轮次比对：根据上轮/本轮飞书表格结果，生成本轮重跑清单与人工/AI清单

规则（用户确认）：
- 失败状态集合 F = fail, errScriptAborted, errScriptCrashed,
  errDeviceDied, errServerDied
- 本轮 STATUS 属于 F 时：
  - 上轮 STATUS == pass            -> 重跑（上轮PASS回归复跑）
  - 上轮 STATUS 属于 F 且 H=其他问题 且 I 含"重跑"（不区分大小写）
                                    -> 重跑（上轮重跑PASS稳定性复跑）
  - 其余情况                        -> 人工/AI
- 本轮 pass -> 不处理；本轮 unsupported/undefined/空/其他 -> 人工/AI
- 上轮有、本轮无 -> 单独列出（本轮未运行）
"""

FAILURE_STATUSES = {
    "fail",
    "errscriptaborted",
    "errscriptcrashed",
    "errdevicedied",
    "errserverdied",
}

RERUN_REASON_PREV_PASS = "上轮PASS回归复跑"
RERUN_REASON_PREV_RERUN_PASS = "上轮重跑PASS稳定性复跑"


def norm_status(status):
    """状态归一化：统一小写、去空白"""
    return (status or "").strip().lower()


def is_failure(status):
    """是否属于失败状态集合"""
    return norm_status(status) in FAILURE_STATUSES


def _manual_reason(prev):
    """根据上轮记录生成人工/AI清单原因"""
    if not prev:
        return "本轮新增，上轮无记录"
    prev_status = norm_status(prev.get("status"))
    if is_failure(prev_status):
        category = (prev.get("category") or "").strip()
        if category == "已知问题":
            return "上轮已知问题"
        return "上轮持续失败"
    if prev_status in ("unsupported", "undefined"):
        return f"上轮状态 {prev_status or '空'}，无通过参照"
    return f"上轮状态 {prev_status or '空'}"


def compare_rounds(prev_rows, cur_rows):
    """比对两轮飞书表格结果

    Args:
        prev_rows: 上轮 read_result_rows 返回值（已分析文档）
        cur_rows: 本轮 read_result_rows 返回值（待分析文档）

    Returns:
        {
          "rerun": [{"script", "reason"}, ...],        # 本轮重跑清单
          "manual": [{"script", "cur_status", "reason"}, ...],  # 人工/AI
          "not_run_prev": [{"script", "prev_status", "reason"}, ...],  # 上轮有本轮无
        }
    """
    prev_map = {}
    for r in prev_rows or []:
        tid = (r.get("test_id") or "").strip()
        if tid:
            prev_map[tid.lower()] = r

    rerun = []
    manual = []
    cur_seen = set()

    for r in cur_rows or []:
        tid = (r.get("test_id") or "").strip()
        if not tid:
            continue
        cur_seen.add(tid.lower())
        cur_status = norm_status(r.get("status"))

        if cur_status == "pass":
            continue

        if is_failure(cur_status):
            prev = prev_map.get(tid.lower())
            if prev is None:
                manual.append({
                    "script": tid,
                    "cur_status": cur_status,
                    "reason": _manual_reason(None),
                })
            elif norm_status(prev.get("status")) == "pass":
                rerun.append({
                    "script": tid,
                    "reason": RERUN_REASON_PREV_PASS,
                })
            elif (is_failure(prev.get("status"))
                  and (prev.get("category") or "").strip() == "其他问题"
                  and "重跑" in (prev.get("reason") or "")):
                rerun.append({
                    "script": tid,
                    "reason": RERUN_REASON_PREV_RERUN_PASS,
                })
            else:
                manual.append({
                    "script": tid,
                    "cur_status": cur_status,
                    "reason": _manual_reason(prev),
                })
        else:
            # unsupported / undefined / 空 / 其他状态
            manual.append({
                "script": tid,
                "cur_status": cur_status or "空",
                "reason": f"本轮状态 {cur_status or '空'}，交人工处理",
            })

    not_run_prev = []
    for tid_lower, prev in prev_map.items():
        if tid_lower not in cur_seen:
            not_run_prev.append({
                "script": prev.get("test_id") or tid_lower,
                "prev_status": norm_status(prev.get("status")) or "空",
                "reason": "本轮未运行",
            })

    return {
        "rerun": rerun,
        "manual": manual,
        "not_run_prev": not_run_prev,
    }
