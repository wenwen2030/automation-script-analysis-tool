"""analyze() 知识库匹配开关: PASS 日志不做失败匹配, FAIL 日志照常"""

from monitor_tool.analysis.analyzer import analyze, extract_script_line, normalize_log_lines
from monitor_tool.knowledge import storage, models


def _patch_kb(monkeypatch):
    storage._kb_cache = {}
    monkeypatch.setattr(storage, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(storage, "_load_local", lambda: [
        models.KBEntry(pattern="pica8CheckText.*Failed, the result is not expected as below",
                       cause="c-pbr", script_name="PBR_01_14", category="功能bug"),
        models.KBEntry(pattern="", cause="脚本正则只允许VLAN的Name/Group列为default或空字符串,但设备实际输出为default/-",
                       script_name="NAC_01_25", category="脚本问题"),
    ])
    monkeypatch.setattr(storage, "_save_local", lambda e: None)
    monkeypatch.setattr(storage, "_feishu_update_hit_count", lambda e: None)


def test_pass_log_has_no_kb_matches(monkeypatch):
    _patch_kb(monkeypatch)
    log = (
        "12:40:10 [line:1] #Proc -- script file: TACACS+_02_04.tcl\n"
        "12:40:12 [line:108] #Proc -- script finished: pass\n"
    )
    result = analyze(log, script_name="TACACS+_02_04")
    assert result["result"] == "pass"
    assert result["kb_matches"] == []
    assert "已知问题" not in result["summary"]


def test_fail_log_still_matches_kb(monkeypatch):
    _patch_kb(monkeypatch)
    log = (
        "12:40:10 [line:93] #Proc -- Fail: {pica8CheckText <default/- vs default> Failed}\n"
        "脚本正则只允许VLAN的Name/Group列为default或空字符串,但设备实际输出为default/-.\n"
        "12:40:12 [line:108] #Proc -- script finished: fail\n"
    )
    result = analyze(log, script_name="NAC_01_25")
    assert result["result"] == "fail"
    assert result["kb_matches"], "FAIL 日志应返回知识库候选"
    assert "已知问题" in result["summary"]


def test_pass_log_with_fail_word_has_no_failure_points():
    # PASS 日志里步骤描述含 "login fail"（负向用例），不应产生失败点
    log = (
        "12:40:10 [line:59] #Proc -- ::::::Step 1.2: Login ldap user,login fail\n"
        "12:40:12 [line:108] #Proc -- script finished: pass\n"
    )
    result = analyze(log, script_name="LDAP_01_08")
    assert result["result"] == "pass"
    assert result["failures"] == []
    assert result["fail_contexts"] == []


def test_fail_log_requires_proc_fail_marker():
    # 只有 "script finished: fail"，但没有 #Proc -- Fail: 判定行 → 不产生失败点
    log = (
        "12:40:10 [line:59] #Proc -- ::::::Step 1.2: Login ldap user,login fail\n"
        "12:40:12 [line:108] #Proc -- script finished: fail\n"
    )
    result = analyze(log, script_name="X_01")
    assert result["result"] == "fail"
    assert result["failures"] == []
    assert result["fail_contexts"] == []


def test_fail_log_proc_fail_marker_creates_failure_points():
    log = (
        "13:06:28 [line:178] #Proc -- Fail: {Fail to check -userDefinedStat1 of Port: <1,10,3>, Expect: <10 ~ 10> Got: <0>}\n"
        "13:06:30 [line:212] #Proc -- fail\n"
        "13:06:30 [line:456] #Proc -- ZMessage to harness: script finished: fail \"\"\n"
    )
    result = analyze(log, script_name="DhcpRelay_01_04")
    assert result["result"] == "fail"
    assert len(result["failures"]) == 1
    assert result["fail_contexts"]
    assert "Fail to check" in result["fail_contexts"][0]["phenomenon"]


def test_normalize_log_lines():
    # CRLF 与单独 CR 都应归一化为 LF, 保证 Tk 行号与 analyzer 行号一致
    assert normalize_log_lines("a\r\nb\rc\nd") == "a\nb\nc\nd"
    assert normalize_log_lines("") == ""
    assert normalize_log_lines(None) is None


def test_extract_script_line():
    assert extract_script_line("13:02:43 [line:169] #Proc -- 00 00 00") == "169"
    assert extract_script_line("13:02:43 [line:1690] #Proc -- x") == "1690"
    assert extract_script_line("no marker here") is None
    assert extract_script_line("") is None
    assert extract_script_line(None) is None
