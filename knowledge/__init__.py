"""知识库子包：团队共享的失败模式 → 根因映射"""

from .storage import load_kb, save_kb, add_entry, delete_entry, update_entry, set_kb_table
from .matcher import match_knowledge, infer_topo_type, infer_script_type
from .models import KBEntry, CATEGORIES, TOPO_TYPES
from .storage import set_ssh_info

__all__ = [
    "load_kb", "save_kb", "add_entry", "delete_entry", "update_entry", "set_kb_table",
    "match_knowledge", "infer_topo_type", "infer_script_type", "set_ssh_info",
    "KBEntry", "CATEGORIES", "TOPO_TYPES",
]
