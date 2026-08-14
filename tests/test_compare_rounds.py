"""跨轮次比对规则回归测试"""

from monitor_tool.analysis.compare_rounds import (
    compare_rounds,
    is_failure,
    norm_status,
)


def _row(test_id, status, category="", reason=""):
    return {
        "test_id": test_id,
        "status": status,
        "category": category,
        "reason": reason,
        "row": 0,
    }


def test_norm_status_lowercase():
    assert norm_status("errScriptAborted") == "errscriptaborted"
    assert norm_status(None) == ""


def test_failure_statuses():
    assert is_failure("fail")
    assert is_failure("errScriptAborted")
    assert is_failure("errscriptcrashed")
    assert is_failure("errDeviceDied")
    assert is_failure("errServerDied")
    assert not is_failure("pass")
    assert not is_failure("unsupported")
    assert not is_failure("")


def test_prev_pass_cur_fail_rerun():
    prev = [_row("A_01", "pass")]
    cur = [_row("A_01", "fail")]
    r = compare_rounds(prev, cur)
    assert len(r["rerun"]) == 1
    assert r["rerun"][0]["script"] == "A_01"
    assert r["rerun"][0]["reason"] == "上轮PASS回归复跑"
    assert not r["manual"]


def test_prev_rerun_pass_cur_fail_rerun():
    prev = [_row("B_01", "fail", "其他问题", "重跑pass")]
    cur = [_row("B_01", "errScriptAborted")]
    r = compare_rounds(prev, cur)
    assert len(r["rerun"]) == 1
    assert r["rerun"][0]["reason"] == "上轮重跑PASS稳定性复跑"
    assert not r["manual"]


def test_prev_rerun_pass_reason_case_insensitive():
    prev = [_row("B_02", "fail", "其他问题", "重跑PASS")]
    cur = [_row("B_02", "fail")]
    r = compare_rounds(prev, cur)
    assert len(r["rerun"]) == 1


def test_prev_known_issue_cur_fail_manual():
    prev = [_row("C_01", "fail", "已知问题", "Bug 23213")]
    cur = [_row("C_01", "fail")]
    r = compare_rounds(prev, cur)
    assert not r["rerun"]
    assert len(r["manual"]) == 1
    assert r["manual"][0]["reason"] == "上轮已知问题"


def test_prev_fail_normal_cur_fail_manual():
    prev = [_row("C_02", "fail", "功能bug", "端口未起来")]
    cur = [_row("C_02", "fail")]
    r = compare_rounds(prev, cur)
    assert not r["rerun"]
    assert r["manual"][0]["reason"] == "上轮持续失败"


def test_prev_unsupported_cur_fail_manual():
    prev = [_row("D_01", "unsupported")]
    cur = [_row("D_01", "fail")]
    r = compare_rounds(prev, cur)
    assert not r["rerun"]
    assert r["manual"][0]["reason"] == "上轮状态 unsupported，无通过参照"


def test_cur_new_script_manual():
    cur = [_row("E_01", "fail")]
    r = compare_rounds([], cur)
    assert not r["rerun"]
    assert r["manual"][0]["reason"] == "本轮新增，上轮无记录"


def test_cur_pass_ignored():
    prev = [_row("A_01", "fail")]
    cur = [_row("A_01", "pass")]
    r = compare_rounds(prev, cur)
    assert not r["rerun"]
    assert not r["manual"]


def test_cur_unsupported_manual():
    cur = [_row("F_01", "unsupported")]
    r = compare_rounds([], cur)
    assert len(r["manual"]) == 1
    assert r["manual"][0]["reason"].startswith("本轮状态")


def test_cur_empty_status_manual():
    cur = [_row("F_02", "")]
    r = compare_rounds([], cur)
    assert len(r["manual"]) == 1


def test_prev_not_run_this_round():
    prev = [_row("G_01", "pass"), _row("G_02", "fail", "已知问题", "Bug 1")]
    r = compare_rounds(prev, [])
    assert len(r["not_run_prev"]) == 2
    assert r["not_run_prev"][0]["reason"] == "本轮未运行"


def test_match_by_test_id_case_insensitive():
    prev = [_row("abc_01", "pass")]
    cur = [_row("ABC_01", "fail")]
    r = compare_rounds(prev, cur)
    assert len(r["rerun"]) == 1
