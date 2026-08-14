"""matcher 测试: 归一化规则命中 / 模糊兜底 / step 加权"""

from monitor_tool.knowledge import storage, matcher, models


def _entries():
    return [
        models.KBEntry(pattern="pica8CheckText.*Failed, the result is not expected as below", cause="c-pbr",
                       script_name="PBR_01_14", category="功能bug",
                       step_info="Step 7: send ipv6 packets"),
        models.KBEntry(pattern="", cause="脚本正则只允许VLAN的Name/Group列为default或空字符串,但设备实际输出为default/-",
                       script_name="NAC_01_25", category="脚本问题"),
        models.KBEntry(pattern="", cause="脚本匹配文本逻辑有问题,实际log中有预期的文本,但是脚本没有匹配到",
                       script_name="TACACS+_02_03", category="脚本问题"),
        models.KBEntry(pattern="", cause="数据中心设备buffer默认入端口丢包",
                       script_name="QueueBuffer_02_02", category="其他"),
    ]


def _patch_kb(monkeypatch, entries):
    storage._kb_cache = {}
    monkeypatch.setattr(storage, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(storage, "_load_local", lambda: entries)
    monkeypatch.setattr(storage, "_save_local", lambda e: None)
    monkeypatch.setattr(storage, "_feishu_update_hit_count", lambda e: None)


def test_pattern_hit_with_normalization(monkeypatch):
    _patch_kb(monkeypatch, _entries())
    log = ("12:40:12 #Proc -- Fail: {pica8CheckText <xe-1/1/1 *32768,"
           "64:9d:99:6b:93:3a> Failed, the result is not expected as below}")
    res = matcher.match_knowledge(log, script_name="PBR_01_14")
    assert res and res[0].script_name == "PBR_01_14"
    assert getattr(res[0], "_match_type", "") == "pattern"


def test_fuzzy_fallback(monkeypatch):
    _patch_kb(monkeypatch, _entries())
    log = ("Fail: {pica8CheckText <default/- vs default> Failed}\n"
           "脚本正则只允许VLAN的Name/Group列为default或空字符串,但设备实际输出为default/-.\n"
           "script file: NAC_01_25.tcl")
    res = matcher.match_knowledge(log, script_name="NAC_01_25")
    assert res and res[0].script_name == "NAC_01_25"
    assert getattr(res[0], "_match_type", "") == "fuzzy"


def test_step_weighting(monkeypatch):
    _patch_kb(monkeypatch, [
        models.KBEntry(pattern="demo fail", cause="c1", script_name="Demo_01_01",
                       step_info="Step 5: send packets"),
        models.KBEntry(pattern="demo fail", cause="c2", script_name="Demo_01_01",
                       step_info="Step 9: check table"),
    ])
    res = matcher.match_knowledge("some log demo fail", script_name="Demo_01_01",
                                  step_info="Step 5: send packets")
    assert res and res[0].cause == "c1"


def test_same_script_first_only_same_script(monkeypatch):
    _patch_kb(monkeypatch, _entries())
    log = ("Fail: {pica8CheckText <default/- vs default> Failed}\n"
           "数据中心的设备，现在buffer默认是入端口丢包")
    res = matcher.match_knowledge(log, script_name="QueueBuffer_02_02")
    assert res
    assert all((e.script_name or "").strip().lower() == "queuebuffer_02_02"
               for e in res)


def test_same_script_first_fallback_to_other_script(monkeypatch):
    _patch_kb(monkeypatch, _entries())
    res = matcher.match_knowledge(
        "pica8CheckText.*Failed, the result is not expected as below",
        script_name="Other_01_01")
    # 当前脚本无同名条目 → 兜底返回其他脚本候选（PBR_01_14 pattern 命中）
    assert res
    assert any(e.script_name == "PBR_01_14" for e in res)


def test_same_script_first_disabled_keeps_cross_script(monkeypatch):
    _patch_kb(monkeypatch, _entries())
    res = matcher.match_knowledge(
        "pica8CheckText.*Failed, the result is not expected as below",
        script_name="Other_01_01", same_script_first=False)
    assert res
    assert any(e.script_name == "PBR_01_14" for e in res)
