"""旧终端补报领域服务：早班旧终端在实际处置完成后补报结果。

补报本身不改旧班表原文；由排班交接协议在迁移或重启接回时消费，
把「已完成」落成待核验、把交接从待签领中撤出，避免重复签做。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class HandoverReportService(BaseModuleService):
    MODULE = "handover_report"
    ENTITY = "旧终端补报"
    OPERATION_TERM = "登记补报"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "交接号", "旧班表ID", "来源行号", "来源终端", "处置结果",
        "报告人", "报告时间", "报告状态", "应用说明",
    ]
    REQUIRED_FIELDS = ["交接号", "来源终端", "处置结果"]
    STATUS_ORDER = ["待应用", "已应用"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        report = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        report.update({field: values.get(field) for field in self.LIST_FIELDS})
        report.update({
            "报告状态": "待应用",
            "pending": True,
            "abnormal": False,
            "status": "待应用",
        })
        rows.append(report)
        return report, []

    def apply(self) -> dict[str, Any]:
        """把待应用的旧终端补报交给交接协议；迁移与重启都会走这里。"""
        from app.services.handover import HandoverService

        legacy_ids = sorted({
            int(row.get("旧班表ID"))
            for row in store.rows(self.MODULE)
            if row.get("旧班表ID") is not None
        })
        results = []
        for legacy_id in legacy_ids:
            summary, message = HandoverService().migrate(legacy_id)
            if summary is not None:
                results.append({"旧班表ID": legacy_id, "message": message,
                                "应用旧终端补报": summary["应用旧终端补报"]})
        return {"ok": True, "results": results}
