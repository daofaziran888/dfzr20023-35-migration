"""排班交接协议测试：旧班表迁移、交接号签领、旧终端补报与重启接回。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

LEGACY_ID = 1
P6_NUMBER = "HJ-20261104-19"


class HandoverProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from app.main import app
        cls.app = app
        cls.TestClient = TestClient

    def setUp(self):
        """每个用例一份全新数据库，避免迁移状态在用例之间串扰。"""
        from app.store import store
        self._original_path = store.path
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tempdir.name) / "handover.sqlite3")
        with patch.dict(os.environ, {"WORKBENCH_DB": self.db_path}):
            store.__init__()
        self.client = self.TestClient(self.app)

    def tearDown(self):
        from app.store import store
        store.path = self._original_path
        store.__init__()
        self.tempdir.cleanup()

    # ---------------------------------------------------------------- 辅助

    def _tickets(self) -> list[dict]:
        return self.client.get("/api/handover?size=200").json()["items"]

    def _ticket(self, number: str) -> dict:
        ticket = next(row for row in self._tickets() if row["交接号"] == number)
        return self.client.get(f"/api/handover/{ticket['id']}").json()

    def _report(self, **values):
        payload = {
            "交接号": P6_NUMBER, "旧班表ID": LEGACY_ID, "来源行号": 19,
            "来源终端": "早班终端", "处置结果": "已完成", "报告人": "刘大勇",
        }
        payload.update(values)
        return self.client.post("/api/handover_report", json={"values": payload})

    def _action(self, ticket: dict, action: str, operator: str = "", remark: str = ""):
        return self.client.post(
            f"/api/handover/{ticket['id']}/actions",
            json={"action": action, "operator": operator, "remark": remark},
        ).json()

    def _migrate(self) -> dict:
        return self.client.post(f"/api/handover/legacy/{LEGACY_ID}/migrate").json()["migration"]

    def _patrol_todo(self, number: str) -> dict | None:
        rows = self.client.get("/api/patrol?size=200").json()["items"]
        return next(
            (row for row in rows
             if row.get("交接号") == number and row.get("待办来源") == "排班交接"),
            None,
        )

    # ---------------------------------------------------------------- 原文与迁移

    def test_01_legacy_text_readable_verbatim(self):
        row = self.client.get(f"/api/schedule_legacy/{LEGACY_ID}").json()
        self.assertEqual(row["状态"], "原样留存")
        self.assertIn("19 P6 增氧机故障处置 未完成", row["原始文本"])
        self.assertTrue(row["原始文本"].startswith("早班旧班表 2026-11-04"))
        self.assertEqual(row["原始行数"], 21)
        # 旧终端仍能按原文打开并导出
        exported = self.client.get("/api/schedule_legacy/export")
        self.assertEqual(exported.status_code, 200)

    def test_02_migration_backfills_p6_as_claimable_handover(self):
        migration = self._migrate()
        numbers = [row["交接号"] for row in self._tickets()]
        self.assertEqual(len(numbers), len(set(numbers)))
        p6 = self._ticket(P6_NUMBER)
        self.assertEqual(p6["原文处置状态"], "未完成")
        self.assertEqual(p6["交接事项"], "增氧机故障处置")
        self.assertEqual(p6["班表迁移来源"], "早班旧班表-2026-11-04")
        self.assertEqual(p6["来源行号"], 19)
        self.assertIn("原始文本", self.client.get(f"/api/schedule_legacy/{LEGACY_ID}").json())
        self.assertTrue(migration["原文未改写"])

    def test_03_unknown_location_not_guessed(self):
        self._migrate()
        p6 = self._ticket(P6_NUMBER)
        self.assertEqual(p6["归属状态"], "待原班核查")
        self.assertEqual(p6["负责区域"], "")
        self.assertEqual(p6["status"], "待原班核查")
        # 原文里的 P6 不能替成任何已登记海域
        self.assertNotIn("AQUA", p6["负责区域"])
        # 原文中真正无法辨认的第 20 行也留给原班核查
        briefing = self.client.get(f"/api/handover/legacy/{LEGACY_ID}/briefing").json()["briefing"]
        numbers = {row["交接号"] for row in briefing["待原班核查"]}
        self.assertIn(P6_NUMBER, numbers)
        self.assertIn("HJ-20261104-20", numbers)

    def test_04_completed_legacy_lines_are_verify_only(self):
        self._migrate()
        briefing = self.client.get(f"/api/handover/legacy/{LEGACY_ID}/briefing").json()["briefing"]
        self.assertEqual(len(briefing["只需核验已完处置"]), 18)
        self.assertEqual(len(briefing["可签领未完事项"]), 0)

    def test_05_migration_idempotent_on_repeat_import_and_restart(self):
        first = self._migrate()
        second = self._migrate()
        self.assertGreater(first["交接号数量"], 0)
        self.assertEqual(second["新生成交接号"], [])
        numbers = [row["交接号"] for row in self._tickets()]
        self.assertEqual(len(numbers), len(set(numbers)))
        # 模拟同一份旧班表再次导入：原文逐字一致时只累计导入次数
        legacy = self.client.get(f"/api/schedule_legacy/{LEGACY_ID}").json()
        created = self.client.post("/api/schedule_legacy", json={"values": {
            "班表": legacy["班表"], "班表日期": legacy["班表日期"], "班次": legacy["班次"],
            "终端": legacy["终端"], "原始文本": legacy["原始文本"],
        }}).json()
        self.assertTrue(created["ok"])
        self.assertEqual(created["entry"]["id"], LEGACY_ID)
        self.assertEqual(created["entry"]["导入次数"], 2)
        self.assertEqual(len(self._tickets()), first["交接号数量"])

    def test_06_legacy_raw_text_not_rewritten_by_migration(self):
        self._migrate()
        comparison = self.client.get(f"/api/handover/legacy/{LEGACY_ID}/compare").json()
        self.assertTrue(comparison["原文未改写"])
        self.assertEqual(comparison["原始文本"], self.client.get(
            f"/api/schedule_legacy/{LEGACY_ID}").json()["原始文本"])
        p6_line = next(line for line in comparison["逐行对照"] if line["原始行"] == "19 P6 增氧机故障处置 未完成")
        self.assertEqual(p6_line["交接号"], P6_NUMBER)
        self.assertEqual(p6_line["原文处置状态"], "未完成")

    def test_07b_ambiguous_note_requires_decision_before_claiming(self):
        """原文只写「见备注/待定」时，不能替原班猜出还能领还是已完。"""
        self._migrate()
        ticket = self._ticket("HJ-20261104-20")
        checked = self._action(ticket, "原班核查", operator="刘大勇", remark="AQUA-002")
        self.assertTrue(checked["ok"])
        self.assertEqual(checked["entry"]["状态"], "待原班核查")
        self.assertIn("已完或未完", checked["entry"]["接班指引"])
        self.assertEqual(self._action(checked["entry"], "签领交接", operator="陈永发")["ok"], False)
        # 原班核查备注写明仍有未完工作后才可签领
        decided = self._action(checked["entry"], "原班核查", operator="刘大勇", remark="仍有未完，需补夜班注意事项")
        self.assertTrue(decided["ok"])
        self.assertEqual(decided["entry"]["status"], "待签领")
        claimed = self._action(decided["entry"], "签领交接", operator="陈永发")
        self.assertTrue(claimed["ok"])

    # ---------------------------------------------------------------- 签领与核验

    def test_07_unknown_owner_requires_original_crew_check(self):
        self._migrate()
        p6 = self._ticket(P6_NUMBER)
        blocked = self._action(p6, "签领交接", operator="陈永发")
        self.assertFalse(blocked["ok"])
        self.assertIn("原班", blocked["message"])
        # 原班本人先核查，补录负责区
        checked = self._action(p6, "原班核查", operator="刘大勇", remark="补录 AQUA-001")
        self.assertTrue(checked["ok"])
        self.assertEqual(checked["entry"]["status"], "待签领")
        self.assertEqual(checked["entry"]["负责区域"], "AQUA-001")
        # 核查后新端可签领
        claimed = self._action(checked["entry"], "签领交接", operator="陈永发")
        self.assertTrue(claimed["ok"])
        self.assertEqual(claimed["entry"]["status"], "已签领")
        self.assertEqual(claimed["entry"]["签领人"], "陈永发")

    def test_08_completed_legacy_items_cannot_be_reclaimed(self):
        self._migrate()
        ticket = self._ticket("HJ-20261104-01")
        self.assertEqual(ticket["status"], "待核验")
        claim = self._action(ticket, "签领交接", operator="陈永发")
        self.assertFalse(claim["ok"])
        self.assertIn("只需核验", claim["message"])
        verified = self._action(ticket, "核验已完处置", operator="陈永发")
        self.assertTrue(verified["ok"])
        self.assertEqual(verified["entry"]["status"], "已核验")
        self.assertEqual(verified["entry"]["接管方式"], "核验旧终端已完处置")

    def test_09_old_terminal_completion_wins_over_pending_claim(self):
        self._migrate()
        p6 = self._ticket(P6_NUMBER)
        checked = self._action(p6, "原班核查", operator="刘大勇", remark="AQUA-001")
        claimed = self._action(checked["entry"], "签领交接", operator="陈永发")
        self.assertTrue(claimed["ok"])
        # 旧终端处置完成补报此时到达
        self._report()
        attach = self.client.post("/api/handover/reports/apply").json()["results"]
        self.assertTrue(attach)
        p6 = self._ticket(P6_NUMBER)
        self.assertEqual(p6["status"], "待核验")
        self.assertEqual(p6["实际处置结果"], "已完成（旧终端补报）")
        self.assertEqual(p6["签领人"], "")
        self.assertTrue(p6["旧终端完成"])
        self.assertTrue(p6["冲突记录"])
        # 不能因为切换协议重置为未完，也不能被后续新端重复签做
        again = self._action(p6, "签领交接", operator="黄志强")
        self.assertFalse(again["ok"])
        self.assertIn("不能重复签", again["message"])
        finish = self._action(p6, "办结交接", operator="黄志强")
        self.assertFalse(finish["ok"])

    def test_10_early_terminal_report_before_migration_applied(self):
        self._report()
        migration = self._migrate()
        self.assertTrue(migration["应用旧终端补报"])
        p6 = self._ticket(P6_NUMBER)
        self.assertEqual(p6["status"], "待核验")
        self.assertEqual(p6["实际处置结果"], "已完成（旧终端补报）")
        self.assertIn("只需核验", p6["接班指引"])
        # 重复应用补报不会再次改写
        self.client.post("/api/handover/reports/apply")
        self.assertEqual(self._ticket(P6_NUMBER)["status"], "待核验")

    # ---------------------------------------------------------------- 巡塘待办

    def test_11_patrol_todo_synced_with_handover_number(self):
        self._migrate()
        self._action(self._ticket(P6_NUMBER), "原班核查", operator="刘大勇", remark="AQUA-001")
        claimed = self._action(self._ticket(P6_NUMBER), "签领交接", operator="陈永发")
        todo = self._patrol_todo(P6_NUMBER)
        self.assertIsNotNone(todo)
        self.assertEqual(todo["交接状态"], "已签领")
        self.assertEqual(todo["巡塘员"], "陈永发")
        self.assertIn(P6_NUMBER, todo["异常现象"])
        done = self._action(claimed["entry"], "办结交接", operator="陈永发")
        self.assertTrue(done["ok"])
        todo = self._patrol_todo(P6_NUMBER)
        self.assertEqual(todo["交接状态"], "已办结")
        self.assertFalse(todo["pending"])
        # 一个交接号只对应一条巡塘待办
        rows = self.client.get("/api/patrol?size=200").json()["items"]
        self.assertEqual(sum(1 for row in rows if row.get("交接号") == P6_NUMBER), 1)

    # ---------------------------------------------------------------- 重启接回

    def test_12_restart_resumes_unfinished_migration_and_report(self):
        # 直接在数据库里放一份未经迁移的新旧班表与一条待应用补报，模拟停机期间的写入
        import json
        import sqlite3

        with sqlite3.connect(self.db_path) as db:
            legacy_rows = json.loads(db.execute(
                "SELECT records FROM modules WHERE name='schedule_legacy'").fetchone()[0])
            raw = legacy_rows[0]["原始文本"]
            new_legacy = dict(legacy_rows[0], id=2, 班表="夜班旧班表-2026-11-05",
                              班表日期="2026-11-05", 班次="夜班",
                              原始文本=raw.replace("早班旧班表 2026-11-04", "夜班旧班表 2026-11-05"))
            legacy_rows.append(new_legacy)
            db.execute("UPDATE modules SET records=? WHERE name='schedule_legacy'",
                       (json.dumps(legacy_rows, ensure_ascii=False),))
            reports = json.loads(db.execute(
                "SELECT records FROM modules WHERE name='handover_report'").fetchone()[0] or "[]")
            reports.append({
                "id": 99, "交接号": "HJ-20261105-19", "旧班表ID": 2, "来源行号": 19,
                "来源终端": "夜班旧终端", "处置结果": "已完成", "报告人": "黄志强",
                "报告状态": "待应用", "pending": True, "status": "待应用",
            })
            db.execute("UPDATE modules SET records=? WHERE name='handover_report'",
                       (json.dumps(reports, ensure_ascii=False),))
            db.commit()

        resumed = self.client.post("/api/handover/resume").json()
        self.assertTrue(resumed["ok"])
        self.assertEqual(resumed["count"], 2)
        night = self._ticket("HJ-20261105-19")
        self.assertEqual(night["status"], "待核验")
        self.assertEqual(night["实际处置结果"], "已完成（旧终端补报）")
        numbers = [row["交接号"] for row in self._tickets()]
        self.assertEqual(len(numbers), len(set(numbers)))
        # 原有 P6 的状态没有被重启接回重置
        self.assertNotEqual(self._ticket(P6_NUMBER)["原文处置状态"], "")

    def test_13_conclusion_tells_claimant_what_to_do_and_who_follows(self):
        self._migrate()
        p6 = self._ticket(P6_NUMBER)
        conclusion = self.client.get(f"/api/handover/{p6['id']}/conclusion").json()["conclusion"]
        self.assertEqual(conclusion["交接号"], P6_NUMBER)
        self.assertIn("原班核查", conclusion["接班结论"])
        self.assertEqual(conclusion["接续人"], "刘大勇")
        briefing = self.client.get(f"/api/handover/legacy/{LEGACY_ID}/briefing").json()["briefing"]
        self.assertIn("待原班核查", briefing["结论"])
        self.assertIn("只需核验", briefing["结论"])
        self.assertEqual(briefing["原班值班人员"], "刘大勇")

    def test_13b_claimable_follow_up_named(self):
        """回填完成后，区位可辨认的未完事项仍要明确能签领并指明接续人。"""
        self._migrate()
        # 直接读取数据层，把一项原文已完的事项改造成「待签领」未完事项，
        # 验证交接结论的措辞（迁移本身不会把已完事项重置为未完）。
        from app.services.handover import HandoverService
        from app.store import store
        ticket = self._ticket("HJ-20261104-01")
        row = store.find("handover", ticket["id"])
        row.update({
            "原文处置状态": "未完成", "实际处置结果": "未完成",
            "旧终端完成": False, "status": "待签领", "状态": "待签领",
        })
        conclusion = HandoverService().conclusion(row)
        self.assertEqual(conclusion["接班结论"], "可签领未完事项")
        self.assertTrue(conclusion["接续人"])
        self.assertEqual(conclusion["负责区域"], "AQUA-001")

    def test_14_new_handover_modules_listable(self):
        for module in ("schedule_legacy", "handover", "handover_report"):
            resp = self.client.get(f"/api/{module}")
            self.assertEqual(resp.status_code, 200)
            self.assertIsInstance(resp.json()["total"], int)
