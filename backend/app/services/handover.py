"""排班交接协议：把旧班表文本里的存量交接事项迁成可签领的交接号。

迁移遵守三条底线：
1. 旧班表原文只读，迁移结果另存，不能用「看起来像」的区位替原文猜负责区；
2. 交接号由班表日期与原文行号确定生成，重复导入、重复迁移和重启都只保留一个；
3. 旧终端补报的实际处置具有优先地位，协议切换不能把已完成的处置重置回未完，
   也不能让新终端重复签领已经处置过的事项。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

MODULE = "handover"
REPORT_MODULE = "handover_report"

STATUSES = ["待签领", "已签领", "待核验", "已核验", "已办结", "待原班核查"]
STATUS_ORDER = STATUSES
ACTION_RULES = {
    "签领交接": "已签领",
    "办结交接": "已办结",
    "核验已完处置": "已核验",
    "原班核查": "待签领",
}
NEGATIVE_ACTIONS: list[str] = []

_COMPLETED_WORDS = {"已执行", "已完成", "已办结", "完成"}
_UNFINISHED_WORDS = {"未完成", "未办", "待办", "待处理", "待执行"}
_REFER_WORDS = {"见备注", "待定", "待补充", "待核实", "待核", "见说明"}


class HandoverService(BaseModuleService):
    MODULE = MODULE
    ENTITY = "排班交接"
    OPERATION_TERM = "签领交接"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "交接号", "班表迁移来源", "来源终端", "来源行号", "交接事项",
        "原班值班人员", "原班负责区域", "归属状态", "负责区域",
        "原文处置状态", "实际处置结果", "签领人", "接管方式", "接班指引",
    ]
    REQUIRED_FIELDS = ["交接号", "交接事项"]
    STATUS_ORDER = STATUSES
    ACTION_RULES = ACTION_RULES
    NEGATIVE_ACTIONS = []

    # ------------------------------------------------------------------ 解析

    @staticmethod
    def parse_legacy_line(index: int, raw_line: str) -> dict[str, Any]:
        """按原文行号解析一行旧班表，只取原文里明确写出的区位。

        区位必须整段匹配已登记的海域编号（或「全部区域」）才认作已识别；
        P6、待定这类旧终端内部编号不参与负责区推断，统一留给原班核查。
        """
        line = raw_line.rstrip("\n")
        stripped = line.strip()
        match = re.match(r"^\s*(\d{1,3})\s+(.+)$", line)
        if not match:
            return {
                "行号": index, "原始行": line, "线段号": index, "区位": "",
                "事项": "", "原文处置状态": "无事项",
                "归属状态": "无需迁移", "负责区域": "", "可迁移": False,
            }
        line_no = int(match.group(1))
        tokens = match.group(2).split()
        tokens = [token for token in tokens if token]
        if not tokens:
            return {
                "行号": index, "原始行": line, "线段号": line_no, "区位": "",
                "事项": "", "原文处置状态": "无事项",
                "归属状态": "无需迁移", "负责区域": "", "可迁移": False,
            }

        disposition_word = ""
        if tokens and tokens[-1] in _COMPLETED_WORDS | _UNFINISHED_WORDS | _REFER_WORDS:
            disposition_word = tokens.pop()
        if disposition_word in _COMPLETED_WORDS:
            disposition = "已完成"
        elif disposition_word in _UNFINISHED_WORDS:
            disposition = "未完成"
        elif disposition_word in _REFER_WORDS:
            disposition = "待核实"
        else:
            disposition = "未标注"

        location = tokens[0] if tokens else ""
        item = " ".join(tokens[1:]).strip()
        attribution, zone = _attribute_zone(location)
        return {
            "行号": line_no,
            "原始行": line,
            "线段号": line_no,
            "区位": location,
            "事项": item or location,
            "原文处置状态": disposition,
            "归属状态": attribution,
            "负责区域": zone,
            "可迁移": True,
        }

    # ------------------------------------------------------------------ 查询

    def by_legacy(self, legacy_id: int) -> list[dict[str, Any]]:
        return sorted(
            (row for row in store.rows(self.MODULE)
             if str(row.get("旧班表ID")) == str(legacy_id)),
            key=lambda row: int(row.get("来源行号", 0)),
        )

    def by_number(self, number: str) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows(self.MODULE)
             if str(row.get("交接号")) == str(number)),
            None,
        )

    def ticket_map(self, legacy_id: int) -> dict[int, dict[str, Any]]:
        return {int(row.get("来源行号", 0)): row for row in self.by_legacy(legacy_id)}

    # ------------------------------------------------------------------ 迁移

    def migrate(self, legacy_id: int) -> tuple[dict[str, Any] | None, str]:
        """回填一份旧班表：生成/补齐交接号，应用旧终端补报，同步巡塘待办。

        本方法是幂等的：回填只补缺，补报只应用一次；重复导入或进程重启后再跑，
        同一原文行只会存在一个交接号。
        """
        with store.edit("schedule_legacy", MODULE, REPORT_MODULE, "patrol"):
            return self.migrate_locked(legacy_id)

    def migrate_locked(self, legacy_id: int) -> tuple[dict[str, Any] | None, str]:
        """在调用方已经持有的多模块写事务里执行迁移，避免嵌套事务死锁。"""
        legacy = store.find("schedule_legacy", legacy_id)
        if legacy is None:
            return None, f"旧班表 {legacy_id} 不存在或已归档"
        raw = str(legacy.get("原始文本") or "")
        shift = _original_shift(legacy)
        if not (legacy.get("原班值班人员") or ""):
            legacy["原班值班人员"] = shift.get("值班人员") or ""
        if not (legacy.get("原班负责区域") or ""):
            legacy["原班负责区域"] = shift.get("负责区域") or ""
        created = self._backfill_legacy(legacy, raw)
        applied = self._apply_reports(legacy_id)
        tickets = self.ticket_map(legacy_id)
        self._sync_todos(legacy_id, tickets)

        legacy.update({
            "迁移状态": "已迁移",
            "迁移次数": int(legacy.get("迁移次数", 0)) + 1,
            "结构化事项数": len(tickets),
            "未完结交接数": sum(
                1 for row in tickets.values()
                if row.get("status") in ("待签领", "已签领", "待原班核查")
            ),
            "迁移摘要": f"{len(tickets)} 项已回填，{len(applied)} 条旧终端补报已应用",
            "原文摘要": legacy.get("原文摘要") or _fingerprint(raw),
            "最近迁移时间": _now(),
        })
        # 原文与登记指纹保持不动，迁移只回填结构化字段。
        return {
            "ok": True,
            "legacy_id": legacy_id,
            "班表": legacy.get("班表"),
            "迁移状态": "已迁移",
            "交接号数量": len(tickets),
            "新生成交接号": created,
            "应用旧终端补报": applied,
            "原文未改写": _fingerprint(raw) == legacy.get("原文摘要"),
            "briefing": self._briefing(legacy, tickets),
        }, f"旧班表 {legacy.get('班表')} 已回填 {len(tickets)} 个交接号"

    def _backfill_legacy(self, legacy: dict[str, Any], raw: str) -> list[str]:
        """只补缺，不改已生成交接号的状态；返回本次新建的交接号。"""
        tickets = self.ticket_map(legacy["id"])
        date_part = re.sub(r"\D", "", str(legacy.get("班表日期") or "")) or str(legacy["id"])
        shift = {
            "值班人员": legacy.get("原班值班人员"),
            "负责区域": legacy.get("原班负责区域"),
        }
        created: list[str] = []
        for index, raw_line in enumerate(raw.split("\n"), start=1):
            parsed = self.parse_legacy_line(index, raw_line)
            if not parsed["可迁移"]:
                continue
            line_no = int(parsed["线段号"])
            existing = tickets.get(line_no)
            if existing is not None:
                # 只刷新从原文来的字段；状态、签领、补报结论与负责区不动。
                existing.update({
                    "交接事项": parsed["事项"],
                    "区位": parsed["区位"],
                    "原文处置状态": parsed["原文处置状态"],
                    "班表迁移来源": legacy.get("班表"),
                    "来源终端": legacy.get("终端") or legacy.get("来源终端"),
                })
                continue

            number = _ticket_number(legacy, line_no, date_part)
            if self.by_number(number) is not None:
                # 交接号已被同号的其他旧班表占用时增加旧班表编号，仍保持确定性。
                number = f"{number}-{legacy['id']}"
            status = _initial_status(parsed)
            ticket = {
                "id": _next_id(store.rows(self.MODULE)),
                "交接号": number,
                "旧班表ID": legacy["id"],
                "班表迁移来源": legacy.get("班表"),
                "来源终端": legacy.get("终端") or legacy.get("来源终端") or "",
                "来源行号": line_no,
                "原文行": parsed["原始行"],
                "区位": parsed["区位"],
                "交接事项": parsed["事项"],
                "原班值班人员": shift.get("值班人员") or "",
                "原班负责区域": shift.get("负责区域") or "",
                "归属状态": parsed["归属状态"],
                "负责区域": parsed["负责区域"],
                "原文处置状态": parsed["原文处置状态"],
                "实际处置结果": parsed["原文处置状态"],
                "旧终端完成": parsed["原文处置状态"] == "已完成",
                "签领人": "",
                "接管方式": "",
                "接班指引": "",
                "冲突记录": [],
                "状态": status,
                "status": status,
                "pending": status in ("待签领", "待原班核查", "待核验"),
                "abnormal": parsed["原文处置状态"] == "未完成" and status in ("待签领", "已签领"),
                "迁移批次": int(legacy.get("迁移次数", 0)) + 1,
                "创建时间": _now(),
            }
            ticket["接班指引"] = _guidance(ticket)
            store.rows(self.MODULE).append(ticket)
            tickets[line_no] = ticket
            created.append(number)
        return created

    def _apply_reports(self, legacy_id: int) -> list[dict[str, Any]]:
        applied: list[dict[str, Any]] = []
        for report in store.rows(REPORT_MODULE):
            if str(report.get("旧班表ID")) != str(legacy_id):
                continue
            if report.get("报告状态") == "已应用":
                continue
            ticket = self._resolve_report_ticket(report)
            if ticket is None:
                # 补报先到、班表还没回填时保留为待应用，重启后由 resume 接回。
                report["报告状态"] = "待应用"
                report["应用说明"] = "班表尚未完成回填，等待迁移或重启接回"
                continue
            result = str(report.get("处置结果") or "").strip()
            if result in ("已完成", "已执行", "完成"):
                self._complete_from_terminal(ticket, report)
            elif ticket.get("旧终端完成"):
                # 旧终端已补报过完成，后来的「未完成」补报不能把处置重置回未完。
                report["报告状态"] = "已应用"
                report["应用说明"] = "旧终端此前已补报完成，本次未完成补报不覆盖已完结论"
                report["应用时间"] = _now()
                applied.append({
                    "交接号": ticket.get("交接号"),
                    "来源行号": ticket.get("来源行号"),
                    "处置结果": ticket.get("实际处置结果"),
                    "交接状态": ticket.get("status"),
                    "接班指引": report["应用说明"],
                })
                continue
            else:
                ticket["实际处置结果"] = f"{result or '未完成'}（旧终端补报）"
                ticket["接班指引"] = _guidance(ticket)
            report["报告状态"] = "已应用"
            report["应用说明"] = ticket.get("接班指引")
            report["应用时间"] = _now()
            applied.append({
                "交接号": ticket.get("交接号"),
                "来源行号": ticket.get("来源行号"),
                "处置结果": ticket.get("实际处置结果"),
                "交接状态": ticket.get("status"),
                "接班指引": ticket.get("接班指引"),
            })
        return applied

    def _resolve_report_ticket(self, report: dict[str, Any]) -> dict[str, Any] | None:
        number = str(report.get("交接号") or "").strip()
        if number:
            ticket = self.by_number(number)
            if ticket is not None:
                return ticket
            # 交接号写错或属于别的旧班表时不要按行号错配，留给人工核对。
            return None
        line_no = report.get("来源行号")
        legacy_id = report.get("旧班表ID")
        if line_no is not None and legacy_id is not None:
            try:
                return self.ticket_map(int(legacy_id)).get(int(line_no))
            except (TypeError, ValueError):
                return None
        return None

    def _complete_from_terminal(self, ticket: dict[str, Any], report: dict[str, Any]) -> None:
        """旧终端已实际完成的处置优先，绝不被协议切换重置为未完。"""
        previous = str(ticket.get("status"))
        ticket["实际处置结果"] = "已完成（旧终端补报）"
        ticket["旧终端完成"] = True
        if previous == "已签领":
            # 新端已经签领但还没办结：撤回签领，避免重复签做。
            ticket["冲突记录"] = list(ticket.get("冲突记录") or []) + [
                f"旧终端补报先于新端办结，已撤回 {ticket.get('签领人') or '新端'} 的签领"
            ]
            ticket["签领人"] = ""
            ticket["接管方式"] = "旧终端已完成，新端仅核验"
            _set_status(ticket, "待核验")
        elif previous == "已办结":
            ticket["冲突记录"] = list(ticket.get("冲突记录") or []) + [
                "旧终端补报到达时新端已办结，保留已办结并记录重复处置"
            ]
            ticket["接班指引"] = (
                f"交接号 {ticket['交接号']} 已由新端办结，旧终端同时补报完成；"
                "无需再签领，核对双方处置记录即可"
            )
            return
        elif previous == "已核验":
            pass
        elif previous == "待核验":
            pass
        elif previous in ("待签领", "待原班核查"):
            # 待原班核查的未完事项由旧终端补报完成时，也直接转为只需核验。
            _set_status(ticket, "待核验")
            ticket["接管方式"] = "旧终端已完成，新端仅核验"
        else:
            _set_status(ticket, "待核验")
        ticket["接班指引"] = (
            f"交接号 {ticket['交接号']} 旧终端已补报完成，不能重复签做；"
            f"只需核验已完处置；补报人 {report.get('报告人') or report.get('终端') or '旧终端'}"
        )

    def resume(self) -> dict[str, Any]:
        """部署重启后接回：在一个写事务里补齐所有未完成迁移，并应用待处理补报。"""
        results = []
        with store.edit("schedule_legacy", MODULE, REPORT_MODULE, "patrol"):
            legacy_rows = list(store.rows("schedule_legacy"))
            for legacy in legacy_rows:
                summary, message = self.migrate_locked(legacy["id"])
                if summary:
                    results.append({"legacy_id": legacy["id"], "message": message,
                                    "交接号数量": summary["交接号数量"],
                                    "应用旧终端补报": summary["应用旧终端补报"]})
        return {"ok": True, "resumed": results, "count": len(results)}

    # ------------------------------------------------------------------ 接班动作

    def run_action(self, entry_id: int, action: str, *,
                   operator: str | None = None,
                   remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        action = (action or "").strip()
        with store.edit(MODULE, "patrol", REPORT_MODULE, "schedule_legacy"):
            ticket = store.find(MODULE, entry_id)
            if ticket is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            handler = {
                "签领交接": self._claim,
                "办结交接": self._finish,
                "核验已完处置": self._verify,
                "原班核查": self._original_check,
            }.get(action)
            if handler is None:
                return None, f"动作「{action}」不属于排班交接可执行范围"
            entry, message = handler(ticket, operator=(operator or "").strip(), remark=remark or "")
            if entry is not None:
                self._sync_todos(int(ticket.get("旧班表ID") or 0), {int(ticket.get("来源行号", 0)): ticket})
            return entry, message

    def _claim(self, ticket: dict[str, Any], *, operator: str,
               remark: str) -> tuple[dict[str, Any] | None, str]:
        if ticket.get("status") != "待签领":
            return None, self._not_claimable_message(ticket)
        if ticket.get("旧终端完成") or ticket.get("status") in ("待核验", "已核验"):
            return None, self._completed_message(ticket)
        if not str(ticket.get("交接事项") or "").strip():
            return None, f"交接号 {ticket.get('交接号')} 没有可签领的交接事项"
        if not operator:
            return None, "签领交接需填写签领人"
        claimed_by = str(ticket.get("签领人") or "").strip()
        if claimed_by and claimed_by != operator:
            return None, f"交接号 {ticket.get('交接号')} 已由 {claimed_by} 签领，不能重复签做"
        if ticket.get("归属状态") == "待原班核查":
            original = str(ticket.get("原班值班人员") or "")
            if not original or operator != original:
                return None, (
                    f"交接号 {ticket.get('交接号')} 区位无法辨认，归属待原班核查，"
                    f"只能由原班 {original or '值班人员'} 签领"
                )
        ticket["签领人"] = operator
        ticket["接管方式"] = "新端签领接手"
        ticket["签领时间"] = _now()
        if remark:
            ticket["签领备注"] = remark
        _set_status(ticket, "已签领")
        ticket["接班指引"] = (
            f"交接号 {ticket['交接号']} 已由 {operator} 签领，继续办理「{ticket.get('交接事项')}」；"
            f"原班 {ticket.get('原班值班人员') or '—'} 已交班"
        )
        return ticket, ticket["接班指引"]

    def _finish(self, ticket: dict[str, Any], *, operator: str,
                remark: str) -> tuple[dict[str, Any] | None, str]:
        if ticket.get("status") != "已签领":
            return None, f"交接号 {ticket.get('交接号')} 当前为「{ticket.get('status')}」，只有已签领事项可办结"
        if ticket.get("旧终端完成"):
            return None, self._completed_message(ticket)
        operator = operator or str(ticket.get("签领人") or "")
        if not operator:
            return None, "办结交接需填写办结人"
        ticket["办结人"] = operator
        ticket["办结时间"] = _now()
        ticket["实际处置结果"] = "已完成（新端办结）"
        if remark:
            ticket["办结说明"] = remark
        _set_status(ticket, "已办结")
        ticket["接班指引"] = (
            f"交接号 {ticket['交接号']} 已由 {operator} 办结，"
            f"原班 {ticket.get('原班值班人员') or '—'} 可核对；接班结论已同步巡塘待办"
        )
        return ticket, ticket["接班指引"]

    def _verify(self, ticket: dict[str, Any], *, operator: str,
                remark: str) -> tuple[dict[str, Any] | None, str]:
        if ticket.get("status") != "待核验":
            return None, f"交接号 {ticket.get('交接号')} 当前为「{ticket.get('status')}」，无需核验"
        if not operator:
            return None, "核验已完处置需填写核验人"
        ticket["核验人"] = operator
        ticket["核验时间"] = _now()
        ticket["接管方式"] = "核验旧终端已完处置"
        if remark:
            ticket["核验说明"] = remark
        _set_status(ticket, "已核验")
        ticket["接班指引"] = (
            f"交接号 {ticket['交接号']} 的旧终端已完处置已由 {operator} 核验，"
            "无需签领、无需重复处置；接班结论已同步巡塘待办"
        )
        return ticket, ticket["接班指引"]

    def _original_check(self, ticket: dict[str, Any], *, operator: str,
                        remark: str) -> tuple[dict[str, Any] | None, str]:
        if ticket.get("status") != "待原班核查":
            return None, f"交接号 {ticket.get('交接号')} 当前为「{ticket.get('status')}」，不在原班核查范围"
        original = str(ticket.get("原班值班人员") or "")
        if not operator:
            return None, "原班核查需填写核查人"
        if original and operator != original:
            return None, f"交接号 {ticket.get('交接号')} 只能由原班 {original} 核查"
        if remark:
            ticket["核查备注"] = remark
        zone = _remark_zone(remark)
        if zone:
            ticket["负责区域"] = zone[1]
            ticket["归属状态"] = zone[0]
            ticket["归属来源"] = f"原班 {operator} 核查补录"
        ticket["核查人"] = operator
        ticket["核查时间"] = _now()
        if ticket.get("原文处置状态") == "已完成":
            _set_status(ticket, "待核验")
            ticket["接管方式"] = "原班核查后转核验"
            ticket["接班指引"] = (
                f"交接号 {ticket['交接号']} 原班 {operator} 已核查区位，"
                "原文为已完成，接班人只需核验已完处置"
            )
        elif ticket.get("旧终端完成"):
            _set_status(ticket, "待核验")
            ticket["接管方式"] = "原班核查后转核验（旧终端已补报完成）"
            ticket["接班指引"] = (
                f"交接号 {ticket['交接号']} 原班 {operator} 已核查区位，"
                "旧终端已补报完成，接班人只需核验已完处置，不能重复签做"
            )
        elif ticket.get("原文处置状态") == "待核实":
            # 原文只写「见备注/待定」时，不能替原班判断是否还有未完工作。
            if any(word in remark for word in ("已完", "完成", "无需")):
                _set_status(ticket, "待核验")
                ticket["接管方式"] = "原班核查后确认已完"
                ticket["接班指引"] = (
                    f"交接号 {ticket['交接号']} 原班 {operator} 核查后确认原文事项已完，"
                    "接班人只需核验，不必签领"
                )
            elif any(word in remark for word in ("未完", "待办", "仍需", "需要")):
                _set_status(ticket, "待签领")
                ticket["接管方式"] = "原班核查后待签领"
                ticket["接班指引"] = (
                    f"交接号 {ticket['交接号']} 原班 {operator} 核查后确认仍有未完工作，"
                    f"可签领；原班 {operator} 可继续接手"
                )
            else:
                ticket["接管方式"] = "原班核查后仍待确认"
                ticket["接班指引"] = (
                    f"交接号 {ticket['交接号']} 原班 {operator} 已核查，"
                    "但原文只写「见备注/待定」，请在核查备注写明已完或未完，再决定签领或核验"
                )
        else:
            _set_status(ticket, "待签领")
            ticket["接管方式"] = "原班核查后待签领"
            ticket["接班指引"] = (
                f"交接号 {ticket['交接号']} 原班 {operator} 已核查区位，"
                f"未完事项仍可签领；原班 {operator} 可继续接手"
            )
        return ticket, ticket["接班指引"]

    @staticmethod
    def _not_claimable_message(ticket: dict[str, Any]) -> str:
        status = ticket.get("status")
        if status == "待核验":
            return (
                f"交接号 {ticket.get('交接号')} 的旧终端处置已完成，只需核验，不能重复签领"
            )
        if status == "待原班核查":
            return (
                f"交接号 {ticket.get('交接号')} 区位无法辨认，先由原班 "
                f"{ticket.get('原班值班人员') or '值班人员'} 核查归属"
            )
        if status == "已签领":
            return f"交接号 {ticket.get('交接号')} 已由 {ticket.get('签领人')} 签领，不能重复签做"
        return f"交接号 {ticket.get('交接号')} 当前为「{status}」，不能签领"

    @staticmethod
    def _completed_message(ticket: dict[str, Any]) -> str:
        return (
            f"交接号 {ticket.get('交接号')} 旧终端已实际完成处置，"
            "不能因切换协议重置为未完，也不能被新端重复签做；只需核验"
        )

    # ------------------------------------------------------------------ 巡塘待办

    def _sync_todos(self, legacy_id: int, tickets: dict[int, dict[str, Any]]) -> None:
        """把每个交接号的接班结论同步到巡塘待办，一条交接号只留一条待办。"""
        if not legacy_id:
            return
        patrol_rows = store.rows("patrol")
        for ticket in tickets.values():
            number = str(ticket.get("交接号") or "")
            if not number:
                continue
            current = next(
                (row for row in patrol_rows
                 if row.get("交接号") == number and row.get("待办来源") == "排班交接"),
                None,
            )
            status = str(ticket.get("status"))
            done = status in ("已办结", "已核验")
            if ticket.get("原文处置状态") == "已完成" and status in ("待签领", "已签领"):
                # 原文已完成的事项不会出现在待签领；防御性处理。
                pass
            detail = str(ticket.get("接班指引") or "")
            if current is None:
                current = {
                    "id": _next_id(patrol_rows),
                    "todo_id": f"PT-{number}",
                    "巡塘日期": str(ticket.get("签领时间") or ticket.get("创建时间") or _now())[:10],
                    "巡塘区域": ticket.get("负责区域") or "待原班核查",
                    "异常现象": f"承接交接 {number}：{ticket.get('交接事项')}",
                    "处理措施": detail,
                    "巡塘员": ticket.get("签领人") or ticket.get("原班值班人员") or "",
                    "水温": "—",
                    "备注": f"班表迁移交接号同步；交接状态 {status}",
                    "交接号": number,
                    "交接状态": status,
                    "待办来源": "排班交接",
                    "status": "已确认" if done else "待确认",
                    "pending": not done,
                    "abnormal": False,
                }
                patrol_rows.append(current)
            else:
                current.update({
                    "巡塘区域": ticket.get("负责区域") or current.get("巡塘区域") or "待原班核查",
                    "处理措施": detail,
                    "交接状态": status,
                    "巡塘员": ticket.get("签领人") or ticket.get("核验人") or current.get("巡塘员") or "",
                    "备注": f"班表迁移交接号同步；交接状态 {status}",
                    "status": "已确认" if done else "待确认",
                    "pending": not done,
                })

    def conclusion(self, ticket: dict[str, Any]) -> dict[str, Any]:
        """给接班人的当前结论：还能领未完工作，还是只需核验，由谁接续。"""
        status = str(ticket.get("status"))
        if status == "待签领":
            if ticket.get("归属状态") == "待原班核查":
                action = "可签领未完事项，但只能由原班核查归属后接手"
                follow = str(ticket.get("原班值班人员") or "原班值班人员")
            else:
                action = "可签领未完事项"
                follow = str(ticket.get("原班值班人员") or "接班巡塘员")
        elif status == "已签领":
            action = "新端已接手，继续办理至办结"
            follow = str(ticket.get("签领人") or "")
        elif status == "待核验":
            action = "只需核验已完处置，不能重复签做"
            follow = str(ticket.get("原班值班人员") or "接班巡塘员")
        elif status == "已核验":
            action = "已核验，无需再签领"
            follow = str(ticket.get("核验人") or "")
        elif status == "已办结":
            action = "已办结，无需再签领"
            follow = str(ticket.get("办结人") or ticket.get("原班值班人员") or "")
        else:
            action = "先由原班核查区位与归属"
            follow = str(ticket.get("原班值班人员") or "原班值班人员")
        return {
            "交接号": ticket.get("交接号"),
            "交接事项": ticket.get("交接事项"),
            "当前状态": status,
            "原文处置状态": ticket.get("原文处置状态"),
            "实际处置结果": ticket.get("实际处置结果"),
            "接班结论": action,
            "接续人": follow,
            "归属状态": ticket.get("归属状态"),
            "负责区域": ticket.get("负责区域") or "待原班核查",
            "原班值班人员": ticket.get("原班值班人员"),
        }

    def _briefing(self, legacy: dict[str, Any],
                  tickets: dict[int, dict[str, Any]]) -> dict[str, Any]:
        rows = [self.conclusion(ticket) for ticket in sorted(
            tickets.values(), key=lambda row: int(row.get("来源行号", 0))
        )]
        groups: dict[str, list[dict[str, Any]]] = {
            "可签领未完事项": [], "只需核验已完处置": [],
            "待原班核查": [], "已办结": [], "已核验": [],
        }
        for row in rows:
            status = row["当前状态"]
            if status in ("待签领", "已签领"):
                groups["可签领未完事项"].append(row)
            elif status == "待核验":
                groups["只需核验已完处置"].append(row)
            elif status == "待原班核查":
                groups["待原班核查"].append(row)
            elif status == "已办结":
                groups["已办结"].append(row)
            elif status == "已核验":
                groups["已核验"].append(row)
        return {
            "旧班表ID": legacy.get("id"),
            "班表": legacy.get("班表"),
            "来源终端": legacy.get("终端") or legacy.get("来源终端"),
            "原班值班人员": legacy.get("原班值班人员") or "",
            "原班负责区域": legacy.get("原班负责区域") or "",
            "原文未改写": _fingerprint(str(legacy.get("原始文本") or ""))
            == (legacy.get("原文摘要") or _fingerprint(str(legacy.get("原始文本") or ""))),
            "可签领未完事项": groups["可签领未完事项"],
            "只需核验已完处置": groups["只需核验已完处置"],
            "待原班核查": groups["待原班核查"],
            "已办结": groups["已办结"],
            "已核验": groups["已核验"],
            "交接号": [row["交接号"] for row in rows],
            "结论": _briefing_text(groups),
        }

    def briefing(self, legacy_id: int) -> dict[str, Any] | None:
        legacy = store.find("schedule_legacy", legacy_id)
        if legacy is None:
            return None
        tickets = self.ticket_map(legacy_id)
        return self._briefing(legacy, tickets)


# ---------------------------------------------------------------------- 工具


def _attribute_zone(location: str) -> tuple[str, str]:
    """只有整段能对上已登记海域时才给出负责区，否则留给原班核查。"""
    if not location:
        return "待原班核查", ""
    if location == "全部区域":
        return "已识别", "全部区域"
    match = re.fullmatch(r"AQUA-(\d{3})((?:/(?:AQUA-)?\d{3})*)", location)
    if not match:
        return "待原班核查", ""
    known = {str(row.get("海域编号")) for row in store.rows("aquafarm")}
    zones = {f"AQUA-{match.group(1)}"}
    for part in filter(None, match.group(2).split("/")):
        zones.add(part if part.startswith("AQUA-") else f"AQUA-{part}")
    if zones <= known:
        return "已识别", location
    return "待原班核查", ""


def _initial_status(parsed: dict[str, Any]) -> str:
    if parsed["原文处置状态"] == "已完成":
        return "待核验"
    if parsed["原文处置状态"] == "未完成":
        # 区位无法辨认的未完成事项先交回原班核查，核查后再决定由谁领取。
        return "待原班核查" if parsed["归属状态"] == "待原班核查" else "待签领"
    return "待原班核查"


def _ticket_number(legacy: dict[str, Any], line_no: int, date_part: str) -> str:
    return f"HJ-{date_part}-{int(line_no):02d}"


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _set_status(ticket: dict[str, Any], status: str) -> None:
    ticket["status"] = status
    ticket["状态"] = status
    ticket["pending"] = status in ("待签领", "已签领", "待核验", "待原班核查")
    ticket["abnormal"] = ticket.get("原文处置状态") == "未完成" and status in ("待签领", "已签领")


def _original_shift(legacy: dict[str, Any]) -> dict[str, Any]:
    """按旧班表的日期找到当天的值班记录，只用于原班联系人，不用于推断区位。"""
    date = str(legacy.get("班表日期") or "").strip()
    shift = str(legacy.get("班次") or "").strip()
    rows = store.rows("schedule")
    same_day = [row for row in rows if str(row.get("值班日期") or "") == date]
    if not same_day:
        return {}
    same_shift = [row for row in same_day if str(row.get("班次") or "") == shift]
    candidates = same_shift or same_day
    return candidates[0]


def _remark_zone(remark: str) -> tuple[str, str] | None:
    match = re.search(r"AQUA-\d{3}(?:/(?:AQUA-)?\d{3})*|全部区域", remark or "")
    if not match:
        return None
    attribution, zone = _attribute_zone(match.group())
    return (attribution, zone) if zone else None


def _guidance(ticket: dict[str, Any]) -> str:
    status = str(ticket.get("status"))
    number = ticket.get("交接号")
    item = ticket.get("交接事项")
    original = ticket.get("原班值班人员") or "原班值班人员"
    if status == "待签领":
        if ticket.get("归属状态") == "待原班核查":
            return (
                f"交接号 {number}「{item}」原文未完成，区位只能留给原班核查；"
                f"原班 {original} 可核查归属后签领"
            )
        return f"交接号 {number}「{item}」仍未完成，接班巡塘员可按交接号签领"
    if status == "待核验":
        return (
            f"交接号 {number}「{item}」旧终端处置已完成，只需核验，不能重复签做；"
            f"核验后由 {original} 确认交班"
        )
    if status == "待原班核查":
        if ticket.get("原文处置状态") == "未完成":
            return (
                f"交接号 {number}「{item}」原文未完成，但区位无法辨认，"
                f"先由原班 {original} 核查归属；核查前不能猜负责区"
            )
        return f"交接号 {number}「{item}」原文为待核实，先由原班 {original} 核查区位与事项"
    if status == "已签领":
        return f"交接号 {number} 已由 {ticket.get('签领人')} 接手"
    return f"交接号 {number} 当前状态 {status}"


def _briefing_text(groups: dict[str, list[dict[str, Any]]]) -> str:
    claimable = groups["可签领未完事项"]
    verify = groups["只需核验已完处置"]
    unknown = groups["待原班核查"]
    parts = []
    if claimable:
        numbers = "、".join(row["交接号"] for row in claimable)
        parts.append(f"可签领未完事项：{numbers}")
    if verify:
        numbers = "、".join(row["交接号"] for row in verify)
        parts.append(f"只需核验已完处置：{numbers}（不能重复签做）")
    if unknown:
        numbers = "、".join(row["交接号"] for row in unknown)
        parts.append(f"待原班核查区位：{numbers}")
    if not parts:
        parts.append("当前没有待接续的交接号")
    return "；".join(parts)


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
