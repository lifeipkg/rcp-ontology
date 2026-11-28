"""policy-as-code 执行规格的 Python 侧结构契约。

真源仍是 ``ontology/policy/redlines.ttl``；这里只描述各 ``spec.type`` 的必填字段，
供元检查与执行器共用，避免非法规格先报错、随后又在扫描器中触发 ``KeyError``。
"""

from __future__ import annotations

RULE_SPEC_TYPES: dict[str, dict[str, tuple[str, ...]]] = {
    "registry-assert": {"required": ("via",)},
    "file-scan": {"required": ("include", "match", "message")},
    "registry-scan": {"required": ("include", "extract", "deny_values", "allow_kinds", "message")},
    "upstream-scan": {
        "required": (
            "include",
            "scan_prefix",
            "match",
            "message",
            "message_expired",
            "message_excepted",
        )
    },
}
