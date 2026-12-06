"""旧班表领域服务：原文本只读留存，迁移时供排班交接协议回填结构化事项。

旧班表是切换前的排班文本，原始文本必须原样可读；这里不做任何清洗或改写。
结构化迁移由 HandoverService 负责，本服务只保存原文、记录重复导入与迁移状态。
"""
from __future__ import annotations

import hashlib
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ScheduleLegacyService(BaseModuleService):
    MODULE = "schedule_legacy"
    ENTITY = "旧班表"
    OPERATION_TERM = "迁移交接"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "班表", "班表日期", "班次", "终端", "原班值班人员",
        "状态", "迁移状态", "原始行数", "导入次数", "迁移次数",
    ]
    REQUIRED_FIELDS = ["班表", "原始文本"]
    STATUS_ORDER = ["原样留存", "迁移中", "已迁移"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """重复导入同一份旧班表时返回原记录，不新建第二份原文。"""
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        raw_text = str(values.get("原始文本"))
        fingerprint = _text_fingerprint(raw_text)
        terminal = str(values.get("终端") or values.get("来源终端") or "").strip()
        schedule_date = str(values.get("班表日期") or "").strip()
        rows = store.rows(self.MODULE)
        for row in rows:
            # 原文逐字一致即视为同一份旧班表：重复导入只累计次数，不另建原文或交接号。
            if row.get("原始文本") == raw_text:
                row["导入次数"] = int(row.get("导入次数", 1)) + 1
                row["原文摘要"] = row.get("原文摘要") or fingerprint
                return row, []

        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry.update({
            "原始文本": raw_text,
            "原文摘要": fingerprint,
            "来源终端": values.get("来源终端") or terminal,
            "导入次数": 1,
            "迁移次数": 0,
            "状态": "原样留存",
            "迁移状态": "未迁移",
            "pending": False,
            "abnormal": False,
        })
        entry["原始行数"] = len(raw_text.splitlines())
        rows.append(entry)
        return entry, []

    # 原文本只读。迁移状态由交接协议服务回写，这里不提供手工改写入口。
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return None, f"旧班表为只读原文，动作「{action}」不在可执行范围"

    def raw_text(self, entry_id: int) -> dict[str, Any] | None:
        row = self.get_entry(entry_id)
        if row is None:
            return None
        text = str(row.get("原始文本") or "")
        return {
            "id": row["id"],
            "班表": row.get("班表"),
            "终端": row.get("终端") or row.get("来源终端"),
            "班表日期": row.get("班表日期"),
            "班次": row.get("班次"),
            "原始文本": text,
            "原始行数": len(text.splitlines()),
            "原文摘要": row.get("原文摘要") or _text_fingerprint(text),
            "只读": True,
        }

    def compare(self, entry_id: int) -> dict[str, Any] | None:
        """把原文逐行与迁移结果并排返回，证明原文没有被迁移改写。"""
        from app.services.handover import HandoverService

        row = self.get_entry(entry_id)
        if row is None:
            return None
        text = str(row.get("原始文本") or "")
        current_digest = _text_fingerprint(text)
        handovers = HandoverService().by_legacy(entry_id)
        by_line = {int(item.get("来源行号", 0)): item for item in handovers}
        lines = []
        for index, raw_line in enumerate(text.split("\n"), start=1):
            parsed = HandoverService.parse_legacy_line(index, raw_line)
            handover = by_line.get(parsed.get("线段号") or parsed.get("行号") or index)
            lines.append({
                "序号": index,
                "原始行": raw_line,
                "行号": parsed.get("行号"),
                "区位": parsed.get("区位"),
                "事项": parsed.get("事项"),
                "原文处置状态": parsed.get("原文处置状态"),
                "交接号": handover.get("交接号") if handover else "",
                "移交状态": handover.get("状态") if handover else "无需迁移",
                "归属状态": handover.get("归属状态") if handover else "—",
            })
        expected = row.get("原文摘要")
        return {
            "ok": True,
            "班表": row.get("班表"),
            "终端": row.get("终端") or row.get("来源终端"),
            "原始文本": text,
            "原文摘要": current_digest,
            "登记时原文摘要": expected,
            "原文未改写": expected == current_digest if expected else True,
            "逐行对照": lines,
        }


def _text_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
