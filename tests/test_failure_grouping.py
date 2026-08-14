"""失败点同根因分组 + Step 描述兜底测试"""

from monitor_tool.analysis.analyzer import (
    find_step_desc_in_script,
    group_fail_contexts,
)


def _fc(line_no, step_no=None, expected=None, got=None):
    fc = {"line_no": line_no}
    if step_no:
        fc["step"] = {"step_no": step_no, "step_desc": f"desc {step_no}"}
    if expected:
        fc["expected"] = expected
    if got:
        fc["got"] = got
    return fc


def test_group_by_step():
    fcs = [_fc(93, 5), _fc(97, 5), _fc(120, 7), _fc(150)]
    groups = group_fail_contexts(fcs)
    assert [len(g) for g in groups] == [2, 1, 1]
    assert groups[0][0]["line_no"] == 93
    assert groups[1][0]["line_no"] == 120


def test_sorted_by_line_no():
    fcs = [_fc(120, 7), _fc(93, 5)]
    groups = group_fail_contexts(fcs)
    assert [g[0]["line_no"] for g in groups] == [93, 120]


def test_find_step_desc_in_script(tmp_path):
    script = tmp_path / "Demo.tcl"
    script.write_text(
        'pInfo "::Step 2  Port1 send the packets"\n'
        'pInfo "::Step 5  Check table"\n',
        encoding="utf-8",
    )
    assert find_step_desc_in_script(str(script), "2") == "Port1 send the packets"
    assert find_step_desc_in_script(str(script), "5") == "Check table"
    assert find_step_desc_in_script(str(script), "9") == ""
    assert find_step_desc_in_script("", "2") == ""


def test_empty_and_none():
    assert group_fail_contexts([]) == []
    assert group_fail_contexts(None) == []


def test_same_step_separated_by_other_step_stays_separate():
    fcs = [_fc(93, 5), _fc(97, 6), _fc(120, 5)]
    groups = group_fail_contexts(fcs)
    assert [len(g) for g in groups] == [1, 1, 1]
