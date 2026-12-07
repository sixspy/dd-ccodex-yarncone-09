"""裁切：入成品缺染色加络筒双戳。

硬闸由成品篮单写路径（``backend.finish_basket.service``）在入篮事务内调用：
缺戳只落影子匣，正式入篮即被本闸拦下。
"""

from __future__ import annotations

from typing import Any

RULE_LABEL = "入成品缺染色加络筒双戳"


def check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = context or {}
    eligible = bool(ctx.get("eligible"))
    return {
        "status": "ok" if eligible else "blocked",
        "rule": RULE_LABEL,
        "module": "finished_missing_dual_stamp",
        "eligible": eligible,
        "reason": ctx.get("reason") or RULE_LABEL,
    }


def enforce(context: dict[str, Any]) -> None:
    if not context.get("eligible"):
        raise ValueError(context.get("reason") or RULE_LABEL)
