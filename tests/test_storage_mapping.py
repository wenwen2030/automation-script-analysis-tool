"""storage 层测试: 飞书字段映射 / 写入字段裁剪 / 缓存按表隔离 / 日志归一化"""

from monitor_tool.knowledge import storage, models


SAMPLE_RECORDS = [
    {
        "record_id": "rec001",
        "fields": {
            "匹配模式": "pica8CheckText.*Failed",
            "问题原因": "期望报文未在指定端口收到",
            "分类": "功能bug",
            "脚本名(示例日志链接)": "PBR_01_14",
            "所属Step": "Step 7: send ipv6 packets",
            "提交人": "Ableson.Niu",
            "命中次数": 17,
            "拓扑类型": "组网",
            "辅证": "Expected 10.1.1.2, got 10.1.1.3",
            "测试机型": "N5630-64C/N8550-64C",
            "芯片类型": "TH2",
            "测试版本": "main",
            "所在的自动化测试报告": [{"link": "https://example.com/report", "text": "报告"}],
            "修改时间": 1786503136000,
        },
    },
    {
        "record_id": "rec002",
        "fields": {
            "问题原因": "th2系列不支持ingress rate-limit",
            "分类": "平台不支持",
            "脚本名(示例日志链接)": "QOSFunc_05_05",
            "命中次数": 0,
            "修改时间": 1786503397000,
        },
    },
]


def test_feishu_record_to_entry_new_schema():
    e = storage._feishu_record_to_entry(SAMPLE_RECORDS[0])
    assert e.cause == "期望报文未在指定端口收到"
    assert e.script_name == "PBR_01_14"
    assert e.hit_count == 17
    assert e.evidence == "Expected 10.1.1.2, got 10.1.1.3"
    assert e.model == "N5630-64C/N8550-64C"
    assert e.chip == "TH2"
    assert e.version == "main"
    assert e.report == "https://example.com/report"
    assert e.category == "功能bug"


def test_feishu_record_to_entry_missing_pattern():
    e = storage._feishu_record_to_entry(SAMPLE_RECORDS[1])
    assert e.pattern == ""
    assert e.category == "平台不支持"
    assert e.cause.startswith("th2")


def test_entry_fields_write_omits_missing_columns():
    e = storage._feishu_record_to_entry(SAMPLE_RECORDS[0])
    fields = storage._feishu_entry_to_fields(e)
    assert fields["问题原因"] == e.cause
    assert "解决方法" not in fields  # 当前飞书表无此列, 不写入
    assert "添加时间" not in fields
    assert fields["所在的自动化测试报告"]["link"] == e.report


def test_normalize_log_text():
    t = "12:38:31 ping 10.28.164.203 mac 64:9d:99:6b:93:39 hex 0x86"
    n = models.normalize_log_text(t)
    assert "<TIME>" in n and "<IP>" in n and "<MAC>" in n and "<HEX>" in n


def test_cache_separated_by_table(monkeypatch):
    storage._kb_cache = {}
    monkeypatch.setattr(storage, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(storage, "_load_local",
                        lambda: [storage._feishu_record_to_entry(r) for r in SAMPLE_RECORDS])
    monkeypatch.setattr(storage, "_save_local", lambda entries: None)
    storage.set_kb_table("TCL")
    storage.load_kb(use_cache=False)
    storage.set_kb_table("Python")
    storage.load_kb(use_cache=False)
    assert len(storage._kb_cache) == 2
