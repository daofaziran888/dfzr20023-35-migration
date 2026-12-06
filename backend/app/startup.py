"""启动接回：进程启动时补齐未完成的班表迁移并应用旧终端补报。

切换期部署重启后，旧终端可能已经补报了当班处置，而新端只完成了一部分回填；
启动时把这两类未完成工作接回来，且重复执行不会新增交接号或二次改写处置。
"""
from __future__ import annotations

import logging

from app.services.handover import HandoverService
from app.store import store

logger = logging.getLogger(__name__)


def resume_handover() -> dict[str, object]:
    if "schedule_legacy" not in store.module_names():
        return {"ok": False, "message": "没有旧班表模块，跳过接回"}
    try:
        result = HandoverService().resume()
    except Exception as exc:  # 启动接回失败不能拖垮整个服务，留日志供排查
        logger.exception("启动接回排班交接失败")
        return {"ok": False, "message": f"接回失败：{exc}"}
    logger.info("启动接回排班交接：%s 份旧班表", result.get("count"))
    return result
