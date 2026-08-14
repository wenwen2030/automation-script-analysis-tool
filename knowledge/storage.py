"""知识库存储：支持多后端（199服务器 / 飞书多维表格 / 本地）"""

import json
import os
import sys
import time
from .models import KBEntry
from ..utils import get_data_dir

# 内存缓存(按表格 ID 区分,避免 TCL/Python 表切换后串数据)
_kb_cache = {}
_kb_ttl = 60  # 缓存有效期(秒)
from ..config import (
    KB_STORAGE_BACKEND as STORAGE_BACKEND,
    KB_REMOTE_HOST as REMOTE_KB_HOST,
    KB_REMOTE_USER as REMOTE_KB_USER,
    KB_REMOTE_PASS as REMOTE_KB_PASS,
    KB_REMOTE_DIR as REMOTE_KB_DIR,
    FEISHU_APP_ID, FEISHU_APP_SECRET,
    FEISHU_BITABLE_TOKEN, FEISHU_TABLE_ID,
    FEISHU_TCL_TABLE_ID, FEISHU_PYTHON_TABLE_ID,
)

# 当前使用的表格ID(根据脚本类型切换)
_current_table_id = FEISHU_TCL_TABLE_ID  # 默认TCL表格

REMOTE_KB_PATH = f"{REMOTE_KB_DIR}/knowledge_base.json"

_ssh_info = {"host": REMOTE_KB_HOST, "user": REMOTE_KB_USER, "password": REMOTE_KB_PASS}


def set_ssh_info(host=None, user=None, password=None):
    """覆盖默认连接信息（可选）"""
    if host:
        _ssh_info["host"] = host
    if user:
        _ssh_info["user"] = user
    if password:
        _ssh_info["password"] = password


def _local_kb_path():
    return os.path.join(str(get_data_dir()), "knowledge_base.json")


def _get_client():
    try:
        import paramiko
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(_ssh_info["host"], username=_ssh_info["user"],
                       password=_ssh_info["password"], timeout=5,
                       look_for_keys=False, allow_agent=False)
        return client
    except Exception:
        return None


def _read_remote():
    client = _get_client()
    if not client:
        return None
    try:
        _, stdout, _ = client.exec_command(f"cat {REMOTE_KB_PATH} 2>/dev/null")
        data = stdout.read().decode("utf-8", errors="replace").strip()
        client.close()
        if data:
            raw = json.loads(data)
            if isinstance(raw, list):
                return [KBEntry.from_dict(d) for d in raw]
    except Exception:
        pass
    return None


def _write_remote(entries):
    client = _get_client()
    if not client:
        return False
    try:
        client.exec_command(f"mkdir -p {REMOTE_KB_DIR}")
        content = json.dumps([e.to_dict() for e in entries], ensure_ascii=False, indent=2)
        sftp = client.open_sftp()
        try:
            with sftp.file(REMOTE_KB_PATH, "w") as f:
                f.write(content.encode("utf-8"))
        finally:
            sftp.close()
        client.close()
        return True
    except Exception:
        return False


def _load_local():
    path = _local_kb_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                return [KBEntry.from_dict(d) for d in raw]
        except Exception:
            pass
    return []


def _save_local(entries):
    path = _local_kb_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump([e.to_dict() for e in entries], f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _merge(local, remote):
    """合并本地和远程条目（按 pattern+cause 去重，保留 hit_count 较大的）"""
    seen = {}
    for e in remote:
        key = (e.pattern, e.cause)
        seen[key] = e
    for e in local:
        key = (e.pattern, e.cause)
        if key not in seen:
            seen[key] = e
        else:
            # 保留 hit_count 较大的
            if e.hit_count > seen[key].hit_count:
                seen[key].hit_count = e.hit_count
    return list(seen.values())


def load_kb(use_cache=True):
    """加载知识库：根据后端配置选择数据源
    
    Args:
        use_cache: 是否使用内存缓存(默认True),强制刷新时传False
    """
    global _kb_cache
    key = _current_table_id
    
    # 检查缓存
    cached = _kb_cache.get(key)
    if use_cache and cached and time.time() - cached["timestamp"] < _kb_ttl:
        return cached["entries"]
    
    entries = None
    
    if STORAGE_BACKEND == "feishu":
        remote = _feishu_read()
        if remote is not None:
            _save_local(remote)
            entries = remote
        else:
            entries = _load_local()
    elif STORAGE_BACKEND == "ssh":
        remote = _read_remote()
        local = _load_local()
        if remote is not None:
            merged = _merge(local, remote)
            _save_local(merged)
            entries = merged
        else:
            entries = local
    else:
        entries = _load_local()
    
    # 更新缓存
    if entries is not None:
        _kb_cache[key] = {"entries": entries, "timestamp": time.time()}
    
    return entries if entries else []


def save_kb(entries):
    """保存：根据后端配置选择存储方式
    
    注意: 飞书后端不再调用全量写入(_feishu_write),避免并发覆盖问题
    增量操作由 add_entry/delete_entry/update_entry 分别处理飞书同步
    """
    global _kb_cache
    
    if STORAGE_BACKEND == "feishu":
        # 飞书后端: 只写本地,不触发全量同步(增量操作已由add/delete/update处理)
        _save_local(entries)
    elif STORAGE_BACKEND == "ssh":
        remote = _read_remote()
        if remote is not None:
            entries = _merge(entries, remote)
        _save_local(entries)
        _write_remote(entries)
    else:
        _save_local(entries)
    
    # 更新缓存
    _kb_cache[_current_table_id] = {"entries": entries, "timestamp": time.time()}


def add_entry(entry):
    """添加一条（KBEntry 对象）"""
    entries = load_kb()
    entries.insert(0, entry)
    
    # 飞书增量添加
    if STORAGE_BACKEND == "feishu":
        record_id = _feishu_add_entry(entry)
        if record_id:
            entry._record_id = record_id
    
    save_kb(entries)
    return entries


def delete_entry(index):
    entries = load_kb()
    if 0 <= index < len(entries):
        deleted = entries.pop(index)
        
        # 飞书增量删除
        if STORAGE_BACKEND == "feishu":
            record_id = getattr(deleted, "_record_id", "")
            if record_id:
                _feishu_delete_entry(record_id)
        
        save_kb(entries)
    return entries


def update_entry(index, entry):
    entries = load_kb()
    if 0 <= index < len(entries):
        # 保留原有record_id
        old_record_id = getattr(entries[index], "_record_id", "")
        
        entries[index] = entry
        
        # 飞书增量更新
        if STORAGE_BACKEND == "feishu" and old_record_id:
            _feishu_update_entry(old_record_id, entry)
            entry._record_id = old_record_id
        
        save_kb(entries)
    return entries


def increment_hit(entry):
    """增加命中计数（单条，保留兼容）"""
    batch_increment_hits([entry])


def batch_increment_hits(matched_entries):
    """批量增加命中计数 — 只更新本地缓存,不触发飞书全量写入"""
    entries = load_kb()
    matched_keys = {(e.pattern, e.cause) for e in matched_entries}
    changed = False
    for e in entries:
        if (e.pattern, e.cause) in matched_keys:
            e.hit_count += 1
            changed = True
            # 飞书后端: 增量同步命中次数(仅更新该字段,避免全量覆盖)
            if STORAGE_BACKEND == "feishu":
                _feishu_update_hit_count(e)
    if changed:
        _save_local(entries)  # 只写本地,不触发飞书全量重写


# ======== 飞书多维表格后端 ========


def _feishu_get_tenant_token():
    """获取飞书 tenant_access_token(引用公共模块)"""
    from ..integrations.feishu_client import get_tenant_token
    return get_tenant_token()


def _feishu_request(method, path, body=None, table_id=None):
    """发送飞书 API 请求(复用 integrations.feishu_client 公共请求层)
    
    Args:
        method: HTTP方法
        path: API路径
        body: 请求体
        table_id: 表格ID(不指定则使用当前表格)
    """
    from ..integrations.feishu_client import feishu_request as _feishu_api_request
    use_table_id = table_id or _current_table_id
    url = f"https://open.feishu.cn/open-apis/bitable/v1/apps/{FEISHU_BITABLE_TOKEN}/tables/{use_table_id}{path}"
    return _feishu_api_request(method, url, body)


def set_kb_table(script_type="TCL"):
    """切换知识库表格
    
    Args:
        script_type: "TCL" 或 "Python"
    """
    global _current_table_id
    if script_type == "Python":
        _current_table_id = FEISHU_PYTHON_TABLE_ID
    else:
        _current_table_id = FEISHU_TCL_TABLE_ID


def _feishu_record_to_entry(record):
    """飞书记录转 KBEntry"""
    fields = record.get("fields", {})
    return KBEntry(
        pattern=_feishu_get_text(fields.get("匹配模式", "")),
        cause=_feishu_get_text(fields.get("问题原因", fields.get("失败原因", ""))),
        solution=_feishu_get_text(fields.get("解决方法", "")),
        category=_feishu_get_text(fields.get("分类", "其他")),
        script_name=_feishu_get_text(
            fields.get("脚本名(示例日志链接)", fields.get("脚本名", ""))),
        step_info=_feishu_get_text(fields.get("所属Step", "")),
        added_by=_feishu_get_text(fields.get("提交人", "")),
        added_at=_feishu_get_text(fields.get("添加时间", fields.get("修改时间", ""))),
        hit_count=int(fields.get("命中次数", 0) or 0),
        topo_type=_feishu_get_text(fields.get("拓扑类型", "")),
        evidence=_feishu_get_text(fields.get("辅证", "")),
        model=_feishu_get_text(fields.get("测试机型", "")),
        chip=_feishu_get_text(fields.get("芯片类型", "")),
        version=_feishu_get_text(fields.get("测试版本", "")),
        report=_feishu_get_link(fields.get("所在的自动化测试报告", "")),
        modified_at=_feishu_get_text(fields.get("修改时间", "")),
    )


def _feishu_get_text(val):
    """从飞书字段值提取纯文本（处理富文本格式）"""
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        # 富文本格式: [{"text": "xxx"}]
        return "".join(item.get("text", "") for item in val if isinstance(item, dict))
    return str(val) if val else ""


def _feishu_get_link(val):
    """从飞书链接/富文本字段提取 URL 或文本"""
    if isinstance(val, str):
        return val
    if isinstance(val, dict):
        return val.get("link") or val.get("text") or ""
    if isinstance(val, list):
        parts = []
        for item in val:
            if isinstance(item, dict):
                parts.append(item.get("link") or item.get("text") or "")
        return " ".join(parts).strip()
    return ""


def _feishu_entry_to_fields(entry):
    """KBEntry 转飞书字段"""
    fields = {
        "匹配模式": entry.pattern,
        "问题原因": entry.cause,
        "分类": entry.category,
        "脚本名(示例日志链接)": entry.script_name,
        "所属Step": entry.step_info,
        "提交人": entry.added_by,
        "命中次数": entry.hit_count,
    }
    # 注意: 当前飞书表结构没有"解决方法/添加时间"列,写入会报字段不存在错误,故不写入。
    # 若后续在飞书侧新增"解决方法"列,可在下方补回 entry.solution。
    if entry.topo_type:
        fields["拓扑类型"] = entry.topo_type
    if entry.evidence:
        fields["辅证"] = entry.evidence
    if entry.model:
        fields["测试机型"] = entry.model
    if entry.chip:
        fields["芯片类型"] = entry.chip
    if entry.version:
        fields["测试版本"] = entry.version
    if entry.report:
        r = str(entry.report).strip()
        if r.lower().startswith("http"):
            fields["所在的自动化测试报告"] = {"link": r, "text": r}
        else:
            fields["所在的自动化测试报告"] = r
    return fields


def _feishu_update_hit_count(entry):
    """飞书增量更新单条记录的命中次数(仅更新该字段,不触发全量覆盖)"""
    record_id = getattr(entry, "_record_id", "")
    if not record_id:
        return
    try:
        _feishu_request("PUT", f"/records/{record_id}", {"fields": {"命中次数": entry.hit_count}})
    except Exception:
        pass


def _feishu_read():
    """从飞书多维表格读取所有知识库条目"""
    if not FEISHU_APP_ID or not FEISHU_BITABLE_TOKEN:
        return None

    entries = []
    page_token = ""
    while True:
        path = f"/records?page_size=500"
        if page_token:
            path += f"&page_token={page_token}"
        result = _feishu_request("GET", path)
        if not result or result.get("code") != 0:
            return None if not entries else entries
        data = result.get("data", {})
        items = data.get("items", [])
        for item in items:
            entry = _feishu_record_to_entry(item)
            # 把 record_id 存起来用于后续更新
            entry._record_id = item.get("record_id", "")
            entries.append(entry)
        if not data.get("has_more"):
            break
        page_token = data.get("page_token", "")

    return entries


def _feishu_write(entries):
    """全量写入飞书多维表格（清空后重写）"""
    if not FEISHU_APP_ID or not FEISHU_BITABLE_TOKEN:
        return

    # 先删除所有现有记录
    existing = _feishu_read()
    if existing:
        record_ids = [getattr(e, "_record_id", "") for e in existing if getattr(e, "_record_id", "")]
        # 批量删除(每次最多500条)
        for i in range(0, len(record_ids), 500):
            batch = record_ids[i:i+500]
            _feishu_request("POST", "/records/batch_delete", {"records": batch})

    # 批量新增(每次最多500条)
    for i in range(0, len(entries), 500):
        batch = entries[i:i+500]
        records = [{"fields": _feishu_entry_to_fields(e)} for e in batch]
        _feishu_request("POST", "/records/batch_create", {"records": records})


def _feishu_add_entry(entry):
    """飞书添加单条记录(增量)"""
    if not FEISHU_APP_ID or not FEISHU_BITABLE_TOKEN:
        return None
    
    body = {"fields": _feishu_entry_to_fields(entry)}
    result = _feishu_request("POST", "/records", body)
    
    if result and result.get("code") == 0:
        # 返回新创建的record_id
        data = result.get("data", {})
        record = data.get("record", {})
        return record.get("record_id")
    return None


def _feishu_delete_entry(record_id):
    """飞书删除单条记录(增量)"""
    if not FEISHU_APP_ID or not FEISHU_BITABLE_TOKEN:
        return False
    
    result = _feishu_request("DELETE", f"/records/{record_id}")
    return result and result.get("code") == 0


def _feishu_update_entry(record_id, entry):
    """飞书更新单条记录(增量)"""
    if not FEISHU_APP_ID or not FEISHU_BITABLE_TOKEN:
        return False
    
    body = {"fields": _feishu_entry_to_fields(entry)}
    result = _feishu_request("PUT", f"/records/{record_id}", body)
    return result and result.get("code") == 0
