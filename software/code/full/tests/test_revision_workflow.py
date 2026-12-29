"""Workflow-layer tests on logical inputs; no generated or newly evaluated images.

测试真值均为显式逻辑输入，不描述为图像判断。每个测试对应 docs/修改必要性与范围.md
第4.1节 W4 列出的新风险。
"""

from __future__ import annotations

from pathlib import Path
import json
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / "src"
RUNTIME = Path(__file__).resolve().parents[1] / "runtime" / "experiments" / "constraint_revision_v12"
for p in (str(SRC), str(RUNTIME)):
    if p not in sys.path:
        sys.path.insert(0, p)

from constraint_revision import Status  # noqa: E402
from source_cases import cases  # noqa: E402
from revision_workflow import (  # noqa: E402
    AssetIdentity,
    Strategy,
    WorkflowError,
    WorkflowSession,
    build_evaluation_catalog,
    load_task_package,
    summarize_records,
)

BASE = AssetIdentity("task_base", "inputs/base/青岚结构母图.png", "5EA34AEB8CFAAE4E25676B4EB491D62D70898753EACDE131707A0512CCAB054E")
ALL_PASS_QINGLAN = {cid: Status.PASS for cid in build_evaluation_catalog(cases()["青岚山形与雾带"])}
ALL_PASS_CAMELLIA = {cid: Status.PASS for cid in build_evaluation_catalog(cases()["山茶纹样密度"])}


def make_session(strategy=Strategy.RELATION_CONSTRAINED, case="青岚山形与雾带", budget=2, **kw):
    return WorkflowSession(
        cases()[case],
        task_label=case,
        strategy=strategy,
        base_image=BASE,
        comparison_basis=BASE,
        budget_rounds=budget,
        evidence_class="logical_test",
        **kw,
    )


def one_candidate_file(tmp: Path, name="candidate.png") -> Path:
    f = tmp / name
    f.write_bytes(b"logical-test-candidate-bytes")
    return f


class CatalogTests(unittest.TestCase):
    def test_evaluation_catalog_is_strategy_independent_and_complete(self):
        """统一口径：目录含H、K、全部关系检查与全部目标，不随策略变化。"""
        task = cases()["青岚山形与雾带"]
        catalog = build_evaluation_catalog(task)
        expected = {c.id for c in (*task.fixed, *task.keep, *(c for r in task.relations for c in r.checks), *task.targets.values())}
        self.assertEqual(set(catalog), expected)
        self.assertIn("back_endpoint", catalog)  # 未激活关系也在任务级判据内
        self.assertIn("target_band_path", catalog)
        self.assertEqual(catalog, build_evaluation_catalog(task))

    def test_conflicting_clause_identity_rejected(self):
        task = cases()["青岚山形与雾带"]
        from dataclasses import replace
        from constraint_revision import Clause, Criterion, Source
        dup = Clause("mountain_style", "另一种冲突文本", frozenset(), Source("p", "x"), Criterion("b", ("r",)))
        with self.assertRaises(ValueError):
            build_evaluation_catalog(replace(task, keep=(*task.keep, dup)))


class BindingTests(unittest.TestCase):
    def test_unknown_clause_inspection_rejected(self):
        """来源错误/条款错配：核查引用未知条款必须拒绝。"""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            with self.assertRaisesRegex(WorkflowError, "unknown clause"):
                session.record_inspection(1, c.candidate_id, {"no_such_clause": "pass"}, inspector="human:T01")

    def test_inspection_of_unregistered_candidate_rejected(self):
        """候选/轮次错配：未登记候选的核查必须拒绝。"""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with self.assertRaisesRegex(WorkflowError, "No such candidate"):
            session.record_inspection(1, "C999", {}, inspector="human:T01")

    def test_missing_observation_stays_unknown_and_blocks_accept(self):
        """UNKNOWN遗漏：未提供观察的条款保持UNKNOWN，不得计为PASS。"""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, {}, inspector="human:T01")
            decision = session.evaluate(1, c.candidate_id)
            self.assertEqual(decision.outcome, "pending")
            full = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(full.outcome, "pending")
            self.assertTrue(set(full.unknown))  # 全部条款均未决

    def test_unknown_not_counted_as_pass_in_full_scope(self):
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            observations = dict(ALL_PASS_QINGLAN)
            observations["back_endpoint"] = Status.UNKNOWN  # 只有一项未决
            session.record_inspection(1, c.candidate_id, observations, inspector="human:T01")
            full = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(full.outcome, "pending")
            self.assertEqual(full.unknown, ("back_endpoint",))

    def test_full_scope_covers_unactivated_relation(self):
        """方法内按依赖激活的检查，不能成为任务级评价的捷径：未激活关系受损必须计入失败。"""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))  # 仅触发avoid_brand
        self.assertNotIn("back_endpoint", session.rounds[0].compiled.requirements)
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            observations = dict(ALL_PASS_QINGLAN)
            observations["back_endpoint"] = Status.FAIL  # 未激活关系实际受损
            session.record_inspection(1, c.candidate_id, observations, inspector="human:T01")
            activated = session.evaluate(1, c.candidate_id)
            self.assertEqual(activated.outcome, "accept")  # 按激活口径合格
            full = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(full.outcome, "reject")       # 按完整口径失败
            self.assertIn("back_endpoint", full.failed)


class StaleAndReleaseTests(unittest.TestCase):
    def test_stale_decision_cannot_advance_after_recompile(self):
        """陈旧判断防线：判断绑定compile_seq；compile_seq漂移后再判断被stale检查拦截。"""
        session = make_session(budget=3)
        r1 = session.compile_round(frozenset({("mountain", "layout")}))
        r2 = session.compile_round(frozenset({("mist_band", "path")}))
        self.assertGreater(r2.compile_seq, r1.compile_seq)  # 会话级单调计数
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            session.evaluate(1, c.candidate_id)
            r1.compile_seq = 99  # 直接制造状态漂移（模拟恢复导入/手工篡改）
            with self.assertRaisesRegex(WorkflowError, "Stale decision"):
                session.evaluate(1, c.candidate_id)

    def test_advance_forces_reevaluation_with_latest_inspection(self):
        """A回归：旧accept之后新增FAIL核查，advance必须按最新核查重判并拒绝。"""
        session = make_session(budget=3)
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            cached = session.evaluate(1, c.candidate_id)
            self.assertEqual(cached.outcome, "accept")
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            newer = {cid: "pass" for cid in session.evaluation_catalog}
            newer["geometry"] = "fail"
            session.record_inspection(1, c.candidate_id, newer, inspector="human:T01")
            with self.assertRaisesRegex(WorkflowError, "not eligible"):
                session.advance(1, confirmed=frozenset({"target_mountain_layout"}))
            self.assertNotIn("target_mountain_layout", [x.id for x in session.task.keep])

    def test_advance_requires_selection_and_rejects_unqualified(self):
        """资格、选择、确认分开：未选择不得推进；未核查（重判pending）不得推进。"""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            with self.assertRaisesRegex(WorkflowError, "selection"):
                session.advance(1, confirmed=frozenset({"target_mountain_layout"}))
            session.record_inspection(1, c.candidate_id, {}, inspector="human:T01")  # 无观察→pending
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            with self.assertRaisesRegex(WorkflowError, "not eligible"):
                session.advance(1, confirmed=frozenset({"target_mountain_layout"}))

    def test_release_requires_explicit_confirmation_and_cannot_touch_fixed(self):
        """非法解除：解除需显式确认；固定条件不可作为保持偏好解除。"""
        session = make_session(budget=2)
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            session.evaluate(1, c.candidate_id)
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            with self.assertRaisesRegex(WorkflowError, "explicit"):
                session.advance(1, released=frozenset({"mountain_style"}), release_confirmed=False)
            with self.assertRaisesRegex(WorkflowError, "Fixed"):
                session.advance(1, released=frozenset({"geometry"}), release_confirmed=True)

    def test_stateless_strategies_reject_confirmation_but_apply_task_level_release(self):
        """非R策略不自动组织确认（拒绝confirmed）；任务级解除事件同等适用（C）。"""
        for strategy in (Strategy.LOCAL_EDIT, Strategy.FULL_CHECKLIST):
            with self.subTest(strategy=strategy):
                session = make_session(strategy=strategy, budget=2)
                session.compile_round(frozenset({("mountain", "layout")}))
                with tempfile.TemporaryDirectory() as tmp:
                    c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
                    session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
                    session.evaluate(1, c.candidate_id)
                    session.record_selection(1, c.candidate_id, selector="designer:D1")
                    with self.assertRaisesRegex(WorkflowError, "Only the relation-constrained"):
                        session.advance(1, confirmed=frozenset({"target_mountain_layout"}))
                    session.advance(1, released=frozenset({"mountain_style"}), release_confirmed=True, operator="designer:D1")
                    self.assertNotIn("mountain_style", [x.id for x in session.task.keep])
                    self.assertIn("mountain_style", session._released_clause_ids)
                    r2 = session.compile_round(frozenset({("mist_band", "path")}))
                    self.assertNotIn("mountain_style", session._effective_catalog(r2))  # 已解除条款退出评价目录


class FailureAndDuplicateTests(unittest.TestCase):
    def test_service_failure_recorded_append_only(self):
        """服务失败保留记录：空返回等失败append-only登记，不覆盖。"""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        f1 = session.register_service_failure(1, "empty_return", "服务返回空列表")
        f2 = session.register_service_failure(1, "rejected", "第二次调用被拒绝")
        record = session.rounds[0]
        self.assertEqual([f.failure_id for f in record.service_failures], [f1.failure_id, f2.failure_id])
        self.assertEqual(record.status, "failed_generation")
        with self.assertRaises(WorkflowError):
            session.register_service_failure(1, "bogus_kind", "x")

    def test_candidate_ids_unique_and_hashed(self):
        """重复导入：候选身份唯一且不可复用，文件哈希按内容计算。"""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            f1 = one_candidate_file(Path(tmp), "a.png")
            f2 = one_candidate_file(Path(tmp), "b.png")
            c1 = session.register_candidate(1, str(f1))
            c2 = session.register_candidate(1, str(f2))
            self.assertNotEqual(c1.candidate_id, c2.candidate_id)
            self.assertEqual(c1.sha256, c2.sha256)  # 相同内容→相同哈希（内容寻址）
            f2.write_bytes(b"different")
            c3 = session.register_candidate(1, str(f2))
            self.assertNotEqual(c3.sha256, c1.sha256)

    def test_missing_candidate_file_rejected(self):
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with self.assertRaisesRegex(WorkflowError, "not found"):
            with tempfile.TemporaryDirectory() as tmp:
                session.register_candidate(1, str(Path(tmp) / "missing.png"))


class StrategySameCriterionTests(unittest.TestCase):
    def test_all_strategies_share_full_catalog_and_task_level_decision(self):
        """所有策略接受同一套独立完整判据：同任务同观察，full口径结论一致。"""
        outcomes = {}
        for strategy in (Strategy.LOCAL_EDIT, Strategy.FULL_CHECKLIST, Strategy.RELATION_CONSTRAINED):
            with self.subTest(strategy=strategy):
                session = make_session(strategy=strategy, budget=1)
                catalog_ids = set(session.evaluation_catalog)
                session.compile_round(frozenset({("mountain", "layout")}))
                with tempfile.TemporaryDirectory() as tmp:
                    c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
                    session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
                    full = session.evaluate(1, c.candidate_id, scope="full")
                    outcomes[strategy] = (catalog_ids, full.outcome, tuple(sorted(full.unknown)))
        base = outcomes[Strategy.LOCAL_EDIT]
        for strategy, value in outcomes.items():
            self.assertEqual(value[0], base[0], f"{strategy} 判据目录不一致")
            self.assertEqual(value[1], base[1], f"{strategy} 任务级结论不一致")
            self.assertEqual(value[2], base[2], f"{strategy} 未决集合不一致")
        self.assertEqual(base[1], "accept")

    def test_full_checklist_prompt_includes_all_relation_clauses(self):
        """完整清单获得同等关系知识：提示含全部关系条款（不按依赖选择）。"""
        session = make_session(Strategy.FULL_CHECKLIST)
        r = session.compile_round(frozenset({("mountain", "layout")}))
        task = cases()["青岚山形与雾带"]
        for relation in task.relations:
            for clause in relation.checks:
                self.assertIn(clause.text, r.compiled.prompt)

    def test_local_edit_prompt_has_no_relation_clauses(self):
        session = make_session(Strategy.LOCAL_EDIT)
        r = session.compile_round(frozenset({("mountain", "layout")}))
        task = cases()["青岚山形与雾带"]
        for relation in task.relations:
            for clause in relation.checks:
                self.assertNotIn(clause.text, r.compiled.prompt)
        self.assertEqual(r.active_relations, ())


class EndToEndTests(unittest.TestCase):
    def test_full_two_round_process_compiles_exports_imports_decides_and_transfers(self):
        """完整流程：编译→导出→登记→核查→判断→选择→确认→状态转移→下一轮→导出记录。"""
        export_root = Path(tempfile.mkdtemp())
        session = make_session(budget=2)
        r1 = session.compile_round(frozenset({("mountain", "layout")}), export_root=export_root)
        self.assertTrue(r1.request_dir and Path(r1.request_dir, "prompt.txt").is_file())
        manifest = json.loads(Path(r1.request_dir, "request-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["strategy"], "relation_constrained")
        self.assertEqual(manifest["service_meta_template"]["seed"], "未提供")
        with tempfile.TemporaryDirectory() as tmp:
            c1 = session.register_candidate(1, str(one_candidate_file(Path(tmp))), service_meta={"service_name": "测试记录：人工导入"})
            session.record_inspection(1, c1.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01", evidence_notes="逻辑测试真值")
            decision = session.evaluate(1, c1.candidate_id)
            self.assertEqual(decision.outcome, "accept")
            session.record_selection(1, c1.candidate_id, selector="designer:D1", note="逻辑测试选择")
            session.advance(1, confirmed=frozenset({"target_mountain_layout"}))
            # 跨轮状态：已确认目标进入K，下一轮以雾带路径为活动目标
            self.assertIn("target_mountain_layout", [c.id for c in session.task.keep])
            r2 = session.compile_round(frozenset({("mist_band", "path")}))
            self.assertEqual(set(r2.compiled.active_targets), {("mist_band", "path")})
            self.assertIn("target_mountain_layout", r2.compiled.requirements)  # 作为保持条款继续核查
            c2 = session.register_candidate(2, str(one_candidate_file(Path(tmp), "c2.png")))
            self.assertEqual(c2.candidate_id, "C002")
            observations = dict(ALL_PASS_QINGLAN)
            observations["back_endpoint"] = Status.FAIL  # 第二轮出现关系失败
            session.record_inspection(2, c2.candidate_id, observations, inspector="human:T01")
            d2 = session.evaluate(2, c2.candidate_id)
            self.assertEqual(d2.outcome, "reject")
            self.assertIn("back_endpoint", d2.failed)
            self.assertEqual(d2.candidate_sha256, c2.sha256)  # 判断绑定候选哈希
            session.record_selection(2, None, selector="designer:D1", note="无合格候选，逻辑测试中止")
            session.stop("no_qualified_candidate", note="逻辑测试：第二轮关系失败")
        record_path = session.export_record(export_root / "record.json")
        payload = json.loads(record_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["evidence_class"], "logical_test")
        self.assertEqual(len(payload["rounds"]), 2)
        self.assertEqual(payload["rounds"][1]["decisions"]["C002[activated]"]["outcome"], "reject")
        self.assertEqual(payload["stopped"]["reason"], "no_qualified_candidate")
        self.assertEqual(payload["final_keep"], ["mountain_style", "target_mountain_layout"])

    def test_budget_exhaustion_stops_and_keeps_records(self):
        session = make_session(budget=1)
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            session.evaluate(1, c.candidate_id)
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            session.advance(1)  # 预算=1 → 自动停止
            self.assertEqual(session.stopped["reason"], "budget_exhausted")
            with self.assertRaises(WorkflowError):
                session.compile_round(frozenset({("mist_band", "path")}))


class TaskPackageTests(unittest.TestCase):
    PKGS = Path(__file__).resolve().parents[1] / "inputs" / "task-packages"

    def test_archive_packages_rebuild_original_tasks(self):
        """归档任务包可无损重建原Task，且archive条款通过来源原句核验。"""
        runtime_root = Path(__file__).resolve().parents[1] / "runtime"
        for pkg, label in [("camellia_fixture.json", "山茶纹样密度"), ("qinglan_fixture.json", "青岚山形与雾带")]:
            with self.subTest(pkg=pkg):
                task, spec = load_task_package(self.PKGS / pkg, source_root=runtime_root)
                self.assertEqual(task, cases()[label])
                self.assertTrue(spec["freeze"]["frozen_at"])  # 冻结字段存在（样例值）

    def test_new_instruction_package_loads_and_runs(self):
        """new_instruction类型可载入并参与完整流程；不声称历史原文来源。"""
        task, spec = load_task_package(self.PKGS / "new_instruction_fixture.json", verify_archive_sources=False)
        session = make_session(case=None, budget=1) if False else WorkflowSession(
            task, task_label=spec["task_label"], strategy=Strategy.RELATION_CONSTRAINED,
            base_image=BASE, comparison_basis=BASE, budget_rounds=1, evidence_class="logical_test")
        r1 = session.compile_round(frozenset({("front_graphic", "composition")}))
        self.assertEqual(set(r1.compiled.active_targets), {("front_graphic", "composition")})
        self.assertEqual(r1.active_relations, ("graph_avoids_brand",))  # 依赖触发正常
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, {}, inspector="human:T01")
            decision = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(decision.outcome, "pending")  # 缺观察保持UNKNOWN

    def test_missing_freeze_info_rejected(self):
        """判据冻结强制：无冻结信息的任务包拒绝载入。"""
        import json as _json
        spec = _json.loads((self.PKGS / "new_instruction_fixture.json").read_text(encoding="utf-8-sig"))
        spec.pop("freeze")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.json"
            p.write_text(_json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(WorkflowError, "freeze"):
                load_task_package(p, verify_archive_sources=False)

    def test_unknown_clause_reference_rejected(self):
        import json as _json
        spec = _json.loads((self.PKGS / "new_instruction_fixture.json").read_text(encoding="utf-8-sig"))
        spec["fixed"] = ["no_such_clause"]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.json"
            p.write_text(_json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(WorkflowError, "Unknown clause reference"):
                load_task_package(p, verify_archive_sources=False)


class SummarizeTests(unittest.TestCase):
    def test_unsuccessful_tasks_stay_in_denominator_and_unknown_not_pass(self):
        """分母保留：未成功任务不消失；UNKNOWN不计PASS；代价分列。"""
        s1 = make_session(budget=1)
        s1.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = s1.register_candidate(1, str(one_candidate_file(Path(tmp))))
            s1.register_service_failure(1, "empty_return", "测试失败登记")
            obs = dict(ALL_PASS_QINGLAN)
            obs["geometry"] = Status.FAIL  # 固定条件失败→任务不成功
            obs.pop("mountain_style")      # 一条未录入→保持UNKNOWN，不得计PASS
            s1.record_inspection(1, c.candidate_id, obs, inspector="human:T01")
            s1.evaluate(1, c.candidate_id, scope="full")
            s1.record_selection(1, None, selector="designer:D1")
            s1.stop("no_qualified_candidate")
            path = s1.export_record(Path(tmp) / "r1.json")
            summary = summarize_records([path])
            self.assertEqual(summary["n_records"], 1)
            self.assertEqual(summary["n_success"], 0)
            self.assertEqual(summary["n_success_rate"], 0.0)
            row = summary["rows"][0]
            self.assertEqual(row["generations"], 1)
            self.assertEqual(row["service_failures"], 1)
            fixed_cat = row["categories"]["fixed"]
            self.assertEqual(fixed_cat["fail"], 1)
            pres_cat = row["categories"]["preservation"]
            self.assertEqual(pres_cat.get("unknown", 0), 1)  # 缺观察=UNKNOWN，不计PASS
            self.assertEqual(row["unknown_total"], 1)
            self.assertEqual(row["stop_reason"], "no_qualified_candidate")
            self.assertEqual(row["final_full_outcome"], "not_selected")  # 有终点判断但未被选中

    def test_successful_task_counts(self):
        s = make_session(budget=1)
        s.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = s.register_candidate(1, str(one_candidate_file(Path(tmp))))
            s.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            s.evaluate(1, c.candidate_id, scope="full")
            s.record_selection(1, c.candidate_id, selector="designer:D1")
            s.stop("designer_satisfied")
            path = s.export_record(Path(tmp) / "r2.json")
            summary = summarize_records([path])
            self.assertEqual(summary["n_success"], 1)
            self.assertEqual(summary["rows"][0]["final_full_outcome"], "accept")
            self.assertEqual(summary["rows"][0]["categories"]["target"]["pass"], 2)  # 青岚两个目标条款均PASS


class ReworkRegressionTests(unittest.TestCase):
    """2026-10-11验收报告A–H的逐项回归（正式接口验证，不改测试真值）。"""

    def test_B_rejected_candidate_cannot_advance_without_correction_path(self):
        """B：明确reject的候选默认推进必须拒绝；纠偏路径显式、不得确认、单独标记。"""
        session = make_session(budget=2)
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            obs = dict(ALL_PASS_QINGLAN)
            obs["geometry"] = Status.FAIL
            session.record_inspection(1, c.candidate_id, obs, inspector="human:T01")
            decision = session.evaluate(1, c.candidate_id)
            self.assertEqual(decision.outcome, "reject")
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            with self.assertRaisesRegex(WorkflowError, "not eligible"):
                session.advance(1)
            with self.assertRaisesRegex(WorkflowError, "cannot confirm"):
                session.advance(1, continue_with_correction=True, confirmed=frozenset({"target_mountain_layout"}))
            session.advance(1, continue_with_correction=True, operator="designer:D1", note="保留作为纠偏参考")
            record = session.rounds[0]
            self.assertEqual(record.advance_path, "continue_with_correction")
            self.assertEqual(record.status, "advanced_with_correction")
            self.assertEqual(record.confirmed, ())  # 纠偏路径无确认
            self.assertEqual([x.id for x in session.task.keep], ["mountain_style"])  # K不变

    def test_C_released_clause_leaves_catalog_and_inspection_rejected(self):
        """C：合法解除退出有效评价目录；解除后再录入该条款被拒；固定条件不可解除。"""
        session = make_session(budget=3)
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            session.evaluate(1, c.candidate_id)
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            session.advance(1, released=frozenset({"mountain_style"}), release_confirmed=True, operator="designer:D1")
            r2 = session.compile_round(frozenset({("mist_band", "path")}))
            self.assertNotIn("mountain_style", session._effective_catalog(r2))
            c2 = session.register_candidate(2, str(one_candidate_file(Path(tmp), "c2.png")))
            with self.assertRaisesRegex(WorkflowError, "unknown clause"):
                session.record_inspection(2, c2.candidate_id, {"mountain_style": "fail"}, inspector="human:T01")
            obs = {cid: "pass" for cid in session._effective_catalog(r2)}
            session.record_inspection(2, c2.candidate_id, obs, inspector="human:T01")
            full = session.evaluate(2, c2.candidate_id, scope="full")
            self.assertEqual(full.outcome, "accept")  # 合法解除不再否决任务级判定
            self.assertNotIn("mountain_style", full.checked)

    def test_C_confirmed_clause_returns_to_catalog(self):
        """C：确认使条款重新适用（从解除集合恢复）。"""
        session = make_session(budget=3)
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            session.evaluate(1, c.candidate_id)
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            session.advance(1, confirmed=frozenset({"target_mountain_layout"}), operator="designer:D1")
            self.assertNotIn("target_mountain_layout", session._released_clause_ids)
            r2 = session.compile_round(frozenset({("mist_band", "path")}))
            self.assertIn("target_mountain_layout", session._effective_catalog(r2))

    def test_D_same_id_criterion_change_requires_explicit_protocol(self):
        """D：同ID判据变更默认拒绝；显式版本协议后full口径采用新判据并留痕。"""
        from dataclasses import replace
        from constraint_revision import Criterion, Source
        session = make_session(budget=2)
        old = session.task.targets[("mountain", "layout")]
        text = "逻辑回归的新峰位要求，非历史原文。"
        updated = replace(old, text=text, source=Source("logical-test:new-instruction", text),
                          criterion=Criterion("逻辑回归的新比较基准", ("新峰位检查",)))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(WorkflowError, "criterion_version_change"):
                session.compile_round(frozenset({("mountain", "layout")}), {("mountain", "layout"): updated})
            r1 = session.compile_round(frozenset({("mountain", "layout")}), {("mountain", "layout"): updated},
                                       criterion_version_change=True)
            self.assertEqual(list(session.evaluation_catalog[old.id].criterion.requirements), ["新峰位检查"])
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            obs = {cid: "pass" for cid in session._effective_catalog(r1)}
            session.record_inspection(1, c.candidate_id, obs, inspector="human:T01")
            full = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(full.outcome, "accept")  # full口径与编译采用同一（新）语义
            # full口径的签名/判据使用新criterion（同ID语义一致）
            effective = session._effective_catalog(r1)
            self.assertEqual(list(effective["target_mountain_layout"].criterion.requirements), ["新峰位检查"])
            self.assertTrue(session._catalog_version_events)

    def test_D_wording_refinement_with_same_criterion_allowed_and_recorded(self):
        from dataclasses import replace
        from constraint_revision import Source
        session = make_session(budget=2)
        old = session.task.targets[("mountain", "layout")]
        text = old.text + "（措辞细化，判据不变）"
        updated = replace(old, text=text, source=Source("logical-test:new-description", text))
        session.compile_round(frozenset({("mountain", "layout")}), {("mountain", "layout"): updated})
        self.assertTrue(session._wording_refinements)
        self.assertFalse(session._catalog_version_events)

    def test_E_all_strategies_retain_updated_descriptions(self):
        """E：三种策略都保留前轮更新的目标描述（差异在组织方式，不在信息量）。"""
        from dataclasses import replace
        from constraint_revision import Source
        for strategy in Strategy:
            with self.subTest(strategy=strategy):
                session = make_session(strategy=strategy, budget=2)
                old = session.task.targets[("mountain", "layout")]
                text = old.text + "【逻辑回归：本轮已更新描述】"
                updated = replace(old, text=text, source=Source("logical-test:new-description", text))
                session.compile_round(frozenset({("mountain", "layout")}), {("mountain", "layout"): updated})
                with tempfile.TemporaryDirectory() as tmp:
                    c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
                    session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
                    session.evaluate(1, c.candidate_id)
                    session.record_selection(1, c.candidate_id, selector="designer:D1")
                    session.advance(1)
                    r2 = session.compile_round(frozenset({("mist_band", "path")}))
                    self.assertEqual(r2.compiled.targets[("mountain", "layout")].text, text)

    def test_F_export_contains_round_state_trajectory_and_full_signature(self):
        """F：导出含逐轮confirmed/released/操作人/K前后/有效目录快照与完整判断签名。"""
        session = make_session(budget=2)
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            session.evaluate(1, c.candidate_id)
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            session.advance(1, confirmed=frozenset({"target_mountain_layout"}),
                            released=frozenset({"mountain_style"}), release_confirmed=True,
                            operator="designer:D1", note="逻辑回归")
            path = session.export_record(Path(tmp) / "record.json")
            data = json.loads(path.read_text(encoding="utf-8"))
            rnd = data["rounds"][0]
            self.assertEqual(rnd["confirmed"], ["target_mountain_layout"])
            self.assertEqual(rnd["released"], ["mountain_style"])
            self.assertTrue(rnd["release_confirmed"])
            self.assertEqual(rnd["advance_operator"], "designer:D1")
            self.assertEqual(rnd["advance_path"], "adopt")
            self.assertEqual(rnd["keep_before"], ["mountain_style"])
            self.assertEqual(rnd["keep_after"], ["target_mountain_layout"])
            self.assertTrue(rnd["effective_catalog_ids"])
            # 推进时解除供后轮生效；该轮检查快照仍保留原保持条件。
            self.assertIn("mountain_style", rnd["effective_catalog_ids"])
            self.assertIn("mountain_style", rnd["catalog_snapshot"])
            self.assertEqual(rnd["catalog_version"], session.rounds[0].catalog_version)
            sig = rnd["decisions"]["C001[activated]"]["requirement_signature_full"]
            self.assertIsInstance(sig, list)
            self.assertTrue(all(len(item) == 4 and isinstance(item[3], list) for item in sig))
            self.assertIn("target_mountain_layout", [item[0] for item in sig])  # [id, text, basis, [requirements]]

    def test_G_failure_feedback_routes_into_next_compilation(self):
        """G：失败判定经核心feedback通道进入纠偏重点；失效条款显式留痕。"""
        session = make_session(budget=3)
        r1 = session.compile_round(frozenset({("mist_band", "path")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            obs = {cid: "pass" for cid in session.evaluation_catalog}
            obs["back_endpoint"] = Status.FAIL
            session.record_inspection(1, c.candidate_id, obs, inspector="human:T01")
            decision = session.evaluate(1, c.candidate_id)
            r2 = session.compile_round(frozenset({("mist_band", "path")}),
                                       feedback=_as_core_decision_public(decision),
                                       feedback_source={"round": 1, "candidate_id": c.candidate_id})
            self.assertIn("本次纠偏重点：至背面内自然变细收束。", r2.compiled.prompt)
            self.assertEqual(r2.feedback_source["candidate_id"], c.candidate_id)
            self.assertEqual(r2.feedback_source["failed_clause_ids"], ["back_endpoint"])
            self.assertEqual(r2.feedback_source["dropped_stale_clause_ids"], [])  # 条款仍适用

    def test_G_stale_feedback_clause_is_recorded_as_dropped(self):
        """G：本轮不适用（未激活）的反馈条款显式记为dropped，不悄悄混入纠偏重点。"""
        session = make_session(budget=3)
        r1 = session.compile_round(frozenset({("mountain", "layout")}))  # 激活avoid_brand
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            obs = {cid: "pass" for cid in session.evaluation_catalog}
            obs["back_endpoint"] = Status.FAIL
            obs["brand_clearance"] = Status.FAIL
            session.record_inspection(1, c.candidate_id, obs, inspector="human:T01")
            decision = session.evaluate(1, c.candidate_id)
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            session.advance(1, continue_with_correction=True, operator="designer:D1")
            # 第二轮改写雾带路径：brand_clearance不再被激活（其依赖mountain.layout不在W内）
            r2 = session.compile_round(frozenset({("mist_band", "path")}),
                                       feedback=_as_core_decision_public(decision),
                                       feedback_source={"round": 1, "candidate_id": c.candidate_id})
            self.assertNotIn("本次纠偏重点", r2.compiled.prompt)  # 唯一失败条款已失效，不混入
            self.assertEqual(sorted(r2.feedback_source["dropped_stale_clause_ids"]), ["brand_clearance"])
            self.assertEqual(r2.feedback_source["failed_clause_ids"], ["brand_clearance"])

    def test_H_summary_strict_mode_rejects_mixed_evidence_and_groups_by_strategy(self):
        """H：混合证据身份在strict下拒绝；过滤汇总有标签；按任务×策略保留配对。"""
        s1 = make_session(budget=1)
        s1.compile_round(frozenset({("mountain", "layout")}))
        s2 = WorkflowSession(cases()["青岚山形与雾带"], task_label="真实占位任务", strategy=Strategy.RELATION_CONSTRAINED,
                             base_image=BASE, comparison_basis=BASE, budget_rounds=1, evidence_class="real_run")
        s2.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c1 = s1.register_candidate(1, str(one_candidate_file(Path(tmp), "a.png")))
            s1.record_inspection(1, c1.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            s1.evaluate(1, c1.candidate_id, scope="full")
            s1.record_selection(1, c1.candidate_id, selector="designer:D1")
            s1.stop("designer_satisfied")
            p1 = s1.export_record(Path(tmp) / "logical.json")
            c2 = s2.register_candidate(1, str(one_candidate_file(Path(tmp), "b.png")))
            s2.record_inspection(1, c2.candidate_id, {}, inspector="human:T01")
            s2.evaluate(1, c2.candidate_id, scope="full")
            s2.record_selection(1, None, selector="designer:D1")
            s2.stop("no_qualified_candidate")
            p2 = s2.export_record(Path(tmp) / "real.json")
            with self.assertRaisesRegex(WorkflowError, "Mixed evidence classes"):
                summarize_records([p1, p2])
            real_only = summarize_records([p1, p2], evidence_scope="real_run")
            self.assertEqual(real_only["evidence_scope"], "real_run")
            self.assertEqual(real_only["n_records"], 1)
            self.assertEqual(real_only["n_success"], 0)  # 未成功任务保留在分母
            self.assertIn("pairing_note", real_only)
            self.assertIn("relation_constrained", real_only["strategy_summary"])
            self.assertEqual(real_only["unique_tasks"], 1)
            logical_only = summarize_records([p1, p2], evidence_scope="logical_test")
            self.assertEqual(logical_only["n_records"], 1)
            self.assertEqual(logical_only["evidence_scope"], "logical_test")


class StateConsistencyTests(unittest.TestCase):
    """I–L及相邻路径：正式接口、显式逻辑输入；不依赖真实生成。"""

    def prepare(self, session, tmp, round_index=1, observations=None):
        c = session.register_candidate(round_index, str(one_candidate_file(tmp, f"c{round_index}.bin")))
        obs = observations if observations is not None else {
            cid: "pass" for cid in session._effective_catalog(session.rounds[round_index - 1])}
        session.record_inspection(round_index, c.candidate_id, obs, inspector="logical_test:regression")
        session.record_selection(round_index, c.candidate_id, selector="logical_test:designer")
        return c

    def summary(self, session, tmp):
        path = session.export_record(tmp / "record.json")
        return summarize_records([path])["rows"][0]

    def state(self, session):
        return (session.task, dict(session.evaluation_catalog), set(session._released_clause_ids),
                list(session._catalog_version_events), list(session._wording_refinements),
                session._compile_seq, tuple(session.rounds))

    def test_I_new_inspection_invalidates_full_success_then_refresh_uses_latest(self):
        s = make_session()
        s.compile_round({("mountain", "layout")})
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            c = self.prepare(s, tmp)
            s.evaluate(1, c.candidate_id, scope="full")
            obs = dict(ALL_PASS_QINGLAN, back_endpoint="fail")
            s.record_inspection(1, c.candidate_id, obs, inspector="logical_test:regression")
            row = self.summary(s, tmp)
            self.assertFalse(row["task_success"])
            self.assertEqual(row["final_full_outcome"], "stale_inspection")
            self.assertTrue(row["ever_accepted_full"])  # 历史通过不能替代当前完整资格。
            before = s.task
            with self.assertRaisesRegex(WorkflowError, "not eligible"):
                s.advance(1)
            self.assertEqual(s.task, before)
            self.assertEqual(s.rounds[0].advance_path, "")
            self.assertEqual(self.summary(s, tmp)["final_full_outcome"], "reject")
            self.assertTrue(self.summary(s, tmp)["ever_accepted_full"])
            s.record_inspection(1, c.candidate_id, ALL_PASS_QINGLAN, inspector="logical_test:regression")
            s.evaluate(1, c.candidate_id, scope="full")
            s.advance(1)
            s.stop("designer_satisfied")
            self.assertTrue(self.summary(s, tmp)["task_success"])

    def test_J_later_candidate_without_full_never_inherits_early_success(self):
        s = make_session()
        s.compile_round({("mountain", "layout")})
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            c1 = self.prepare(s, tmp)
            s.evaluate(1, c1.candidate_id, scope="full")
            s.advance(1)
            s.compile_round({("mist_band", "path")})
            c2 = self.prepare(s, tmp, 2, {})
            s.evaluate(2, c2.candidate_id)
            s.stop("external_abort")
            row = self.summary(s, tmp)
            self.assertFalse(row["task_success"])
            self.assertEqual(row["final_full_outcome"], "no_full_decision")
            self.assertTrue(row["ever_accepted_full"])
            self.assertEqual(row["final_endpoint"]["candidate_id"], c2.candidate_id)

    def test_final_selection_of_another_candidate_does_not_borrow_full(self):
        s = make_session()
        s.compile_round({("mountain", "layout")})
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            c1 = self.prepare(s, tmp)
            s.evaluate(1, c1.candidate_id, scope="full")
            c2 = s.register_candidate(1, str(one_candidate_file(tmp, "another.bin")))
            s.record_selection(1, c2.candidate_id, selector="logical_test:designer")
            s.stop("external_abort")
            row = self.summary(s, tmp)
            self.assertFalse(row["task_success"])
            self.assertEqual(row["final_full_outcome"], "no_full_decision")

    def test_new_round_without_selection_cannot_use_prior_endpoint(self):
        s = make_session()
        s.compile_round({("mountain", "layout")})
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            c = self.prepare(s, tmp)
            s.evaluate(1, c.candidate_id, scope="full")
            s.advance(1)
            s.compile_round({("mist_band", "path")})
            s.stop("external_abort")
            row = self.summary(s, tmp)
            self.assertFalse(row["task_success"])
            self.assertEqual(row["final_endpoint"]["round"], 2)
            self.assertIsNone(row["final_endpoint"]["candidate_id"])

    def test_K_release_only_affects_next_round_for_all_strategies(self):
        for strategy in Strategy:
            with self.subTest(strategy=strategy), tempfile.TemporaryDirectory() as directory:
                s = make_session(strategy=strategy)
                r1 = s.compile_round({("mountain", "layout")})
                tmp = Path(directory)
                c1 = self.prepare(s, tmp, observations=dict(ALL_PASS_QINGLAN, mountain_style="fail"))
                before = s.evaluate(1, c1.candidate_id, scope="full")
                s.advance(1, continue_with_correction=True, released=frozenset({"mountain_style"}),
                          release_confirmed=True)
                r2 = s.compile_round({("mist_band", "path")})
                after = s.evaluate(1, c1.candidate_id, scope="full")
                self.assertEqual((before.outcome, after.outcome), ("reject", "reject"))
                self.assertEqual(before.requirement_signature, after.requirement_signature)
                self.assertEqual(before.catalog_version, after.catalog_version)
                self.assertIn("mountain_style", r1.catalog_snapshot)
                self.assertNotIn("mountain_style", r2.catalog_snapshot)
                with self.assertRaises(TypeError):
                    r1.catalog_snapshot["mountain_style"] = None
                c2 = self.prepare(s, tmp, 2)
                self.assertEqual(s.evaluate(2, c2.candidate_id, scope="full").outcome, "accept")
                s.stop("designer_satisfied")
                self.assertTrue(self.summary(s, tmp)["task_success"])

    def test_K_later_criterion_change_preserves_historical_meaning(self):
        from dataclasses import replace
        from constraint_revision import Criterion, Source
        s = make_session()
        old = s.task.targets[("mountain", "layout")]
        new = replace(old, text="逻辑版本二", source=Source("logical", "逻辑版本二"),
                      criterion=Criterion("逻辑新基准", ("新要求",)))
        r1 = s.compile_round({("mountain", "layout")})
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            c1 = self.prepare(s, tmp)
            before = s.evaluate(1, c1.candidate_id, scope="full")
            r2 = s.compile_round({("mountain", "layout")}, {("mountain", "layout"): new},
                                 criterion_version_change=True)
            after = s.evaluate(1, c1.candidate_id, scope="full")
            self.assertEqual(before.requirement_signature, after.requirement_signature)
            self.assertEqual(r1.catalog_snapshot[old.id], old)
            self.assertEqual(r2.catalog_snapshot[old.id], new)
            self.assertNotEqual(r1.catalog_version, r2.catalog_version)
            obs = {cid: "pass" for cid in s._effective_catalog(r2)}
            obs[old.id] = {"新要求": "fail"}
            c2 = self.prepare(s, tmp, 2, obs)
            self.assertEqual(s.evaluate(2, c2.candidate_id, scope="full").outcome, "reject")
            data = json.loads(s.export_record(tmp / "record.json").read_text(encoding="utf-8"))
            history = data["rounds"][0]["decision_history"][0]
            self.assertEqual(history["catalog_version"], r1.catalog_version)
            self.assertTrue(history["requirement_signature_full"])

    def test_L_rejected_compilation_is_atomic_including_release_and_sequence(self):
        from dataclasses import replace
        from constraint_revision import Criterion, Source
        s = make_session()
        key = ("mist_band", "path")
        old = s.task.targets[key]
        changed = replace(old, text="逻辑改写", source=Source("logical", "逻辑改写"),
                          criterion=Criterion("逻辑新基准", ("新要求",)))
        s._released_clause_ids.add(old.id)  # 专门核验失败不会恢复已解除条款。
        before = self.state(s)
        with self.assertRaisesRegex(ValueError, "outside writable"):
            s.compile_round({("mountain", "layout")}, {key: changed}, criterion_version_change=True)
        self.assertEqual(self.state(s), before)
        record = s.compile_round({key}, {key: changed}, criterion_version_change=True)
        self.assertEqual(record.compile_seq, 1)
        self.assertNotIn(old.id, s._released_clause_ids)
        self.assertEqual(len(s._catalog_version_events), 1)

    def test_export_failure_does_not_commit_compilation(self):
        from unittest.mock import patch
        from dataclasses import replace
        from constraint_revision import Criterion, Source
        for change_criterion in (False, True):
            with self.subTest(change_criterion=change_criterion):
                s = make_session()
                key = ("mountain", "layout")
                old = s.task.targets[key]
                new = replace(old, text="逻辑改写", source=Source("logical", "逻辑改写"),
                              criterion=Criterion("新基准", ("新要求",)) if change_criterion else old.criterion)
                before = self.state(s)
                with patch.object(s, "_export_request", side_effect=OSError("logical export failure")):
                    with self.assertRaises(OSError):
                        s.compile_round({key}, {key: new}, criterion_version_change=change_criterion,
                                        export_root="unused-logical-path")
                self.assertEqual(self.state(s), before)

    def test_failed_advance_does_not_commit_state_or_success_trajectory(self):
        s = make_session()
        r = s.compile_round({("mountain", "layout")})
        with tempfile.TemporaryDirectory() as directory:
            self.prepare(s, Path(directory))
            before = self.state(s)
            with self.assertRaises(ValueError):
                s.advance(1, confirmed=frozenset({"target_mountain_layout"}),
                          released=frozenset({"geometry"}), release_confirmed=True)
            self.assertEqual(self.state(s)[:6], before[:6])
            self.assertEqual(r.advance_path, "")
            self.assertEqual(r.confirmed, ())
            self.assertEqual(r.released, ())
            self.assertEqual(r.keep_after, ())
            s.advance(1, confirmed=frozenset({"target_mountain_layout"}))
            self.assertEqual(r.advance_path, "adopt")
            with self.assertRaisesRegex(WorkflowError, "unadvanced"):
                s.advance(1)

    def test_summary_checks_exported_identity_versions_and_budget(self):
        s = make_session(budget=1)
        s.compile_round({("mountain", "layout")})
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            c = self.prepare(s, tmp)
            s.evaluate(1, c.candidate_id, scope="full")
            s.stop("designer_satisfied")
            p = s.export_record(tmp / "record.json")
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertTrue(summarize_records([p])["rows"][0]["task_success"])
            from copy import deepcopy
            for field, value in [("catalog_version", "wrong"), ("candidate_sha256", "wrong"),
                                 ("compile_seq", 999), ("inspection_seq", 999),
                                 ("requirement_signature_full", []), ("checked", {})]:
                with self.subTest(field=field):
                    broken = deepcopy(data)
                    broken["rounds"][0]["decisions"][f"{c.candidate_id}[full]"][field] = value
                    p.write_text(json.dumps(broken), encoding="utf-8")
                    self.assertFalse(summarize_records([p])["rows"][0]["task_success"])
            for field, value in [("final_endpoint", {"round": 999, "candidate_id": c.candidate_id}),
                                 ("budget_rounds", 0), ("stopped", None)]:
                with self.subTest(field=field):
                    broken = deepcopy(data)
                    broken[field] = value
                    p.write_text(json.dumps(broken), encoding="utf-8")
                    self.assertFalse(summarize_records([p])["rows"][0]["task_success"])

    def test_pending_full_endpoint_keeps_unknown_in_denominator(self):
        s = make_session()
        s.compile_round({("mountain", "layout")})
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            c = self.prepare(s, tmp, observations={})
            s.evaluate(1, c.candidate_id, scope="full")
            s.stop("external_abort")
            row = self.summary(s, tmp)
            self.assertFalse(row["task_success"])
            self.assertEqual(row["final_full_outcome"], "pending")
            self.assertGreater(row["unknown_total"], 0)


def _as_core_decision_public(decision):
    """测试辅助：把DecisionRecord转为核心Decision（与workflow内部同逻辑）。"""
    from constraint_revision import Decision as CoreDecision
    return CoreDecision(
        outcome=decision.outcome, failed=decision.failed, unknown=decision.unknown,
        checked={cid: Status(v) for cid, v in decision.checked.items()},
        requirement_signature=decision.requirement_signature,
    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
