"""排班交接协议接口：迁移回填、原文对照、接班结论与重启接回。

通用资源接口负责列表/登记/签领动作；这里只放旧班表迁移这类跨模块操作。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.services.handover import HandoverService
from app.services.handover_report import HandoverReportService
from app.services.schedule_legacy import ScheduleLegacyService

router = APIRouter(prefix="/api/handover", tags=["排班交接协议"])


@router.post("/legacy/{legacy_id}/migrate")
def migrate_legacy(legacy_id: int) -> dict:
    """把旧班表存量事项回填成可签领的交接号（重复调用幂等）。"""
    summary, message = HandoverService().migrate(legacy_id)
    if summary is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "migration": summary}


@router.get("/legacy/{legacy_id}/briefing")
def legacy_briefing(legacy_id: int) -> dict:
    """给接班人的结论：哪些还可领，哪些只需核验，由谁接续。"""
    briefing = HandoverService().briefing(legacy_id)
    if briefing is None:
        raise HTTPException(status_code=404, detail=f"旧班表 {legacy_id} 不存在或已归档")
    return {"ok": True, "briefing": briefing}


@router.get("/legacy/{legacy_id}/compare")
def legacy_compare(legacy_id: int) -> dict:
    """原文逐行对照：证明结构化回填没有改写旧班表原文。"""
    comparison = ScheduleLegacyService().compare(legacy_id)
    if comparison is None:
        raise HTTPException(status_code=404, detail=f"旧班表 {legacy_id} 不存在或已归档")
    return comparison


@router.post("/resume")
def resume() -> dict:
    """部署重启后接回：补齐所有未完成迁移，应用待处理的旧终端补报。"""
    result = HandoverService().resume()
    return {**result, "message": "已接回未完迁移与旧终端当班处置"}


@router.post("/reports/apply")
def apply_reports() -> dict:
    """消费所有待应用的旧终端补报。"""
    return HandoverReportService().apply()


@router.get("/{entry_id}/conclusion")
def handover_conclusion(entry_id: int) -> dict:
    """单个交接号的接班结论。"""
    ticket = HandoverService().get_entry(entry_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail=f"排班交接 {entry_id} 不存在或已归档")
    return {"ok": True, "conclusion": HandoverService().conclusion(ticket)}
