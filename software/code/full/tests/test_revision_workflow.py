"""Workflow-layer tests on logical inputs; no generated or newly evaluated images.

All truth values in this suite are explicit logical test inputs rather than image
judgments, verifying workflow isolation, binding, release, and audit invariants.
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

BASE = AssetIdentity("task_base", "inputs/base/qinglan_source.png", "5EA34AEB8CFAAE4E25676B4EB491D62D70898753EACDE131707A0512CCAB054E")
ALL_PASS_QINGLAN = {cid: Status.PASS for cid in build_evaluation_catalog(cases()["qinglan"])}
ALL_PASS_CAMELLIA = {cid: Status.PASS for cid in build_evaluation_catalog(cases()["camellia"])}


def make_session(strategy=Strategy.RELATION_CONSTRAINED, case="qinglan", budget=2, **kw):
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
        """Catalog contains H, K, all relation checks, and all targets regardless of strategy."""
        task = cases()["qinglan"]
        catalog = build_evaluation_catalog(task)
        expected = {c.id for c in (*task.fixed, *task.keep, *(c for r in task.relations for c in r.checks), *task.targets.values())}
        self.assertEqual(set(catalog), expected)
        self.assertIn("back_endpoint", catalog)  # Unactivated relations remain in the task-level catalog
        self.assertIn("target_band_path", catalog)
        self.assertEqual(catalog, build_evaluation_catalog(task))

    def test_conflicting_clause_identity_rejected(self):
        task = cases()["qinglan"]
        from dataclasses import replace
        from constraint_revision import Clause, Criterion, Source
        dup = Clause("mountain_style", "conflicting clause text", frozenset(), Source("p", "x"), Criterion("b", ("r",)))
        with self.assertRaises(ValueError):
            build_evaluation_catalog(replace(task, keep=(*task.keep, dup)))


class BindingTests(unittest.TestCase):
    def test_unknown_clause_inspection_rejected(self):
        """Reject inspections referencing an unknown clause ID."""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            with self.assertRaisesRegex(WorkflowError, "unknown clause"):
                session.record_inspection(1, c.candidate_id, {"no_such_clause": "pass"}, inspector="human:T01")

    def test_inspection_of_unregistered_candidate_rejected(self):
        """Reject inspections targeting an unregistered candidate ID."""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with self.assertRaisesRegex(WorkflowError, "No such candidate"):
            session.record_inspection(1, "C999", {}, inspector="human:T01")

    def test_missing_observation_stays_unknown_and_blocks_accept(self):
        """Missing observations stay UNKNOWN and never count as PASS."""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, {}, inspector="human:T01")
            decision = session.evaluate(1, c.candidate_id)
            self.assertEqual(decision.outcome, "pending")
            full = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(full.outcome, "pending")
            self.assertTrue(set(full.unknown))  # All clauses remain unresolved

    def test_unknown_not_counted_as_pass_in_full_scope(self):
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            observations = dict(ALL_PASS_QINGLAN)
            observations["back_endpoint"] = Status.UNKNOWN  # Single unresolved item
            session.record_inspection(1, c.candidate_id, observations, inspector="human:T01")
            full = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(full.outcome, "pending")
            self.assertEqual(full.unknown, ("back_endpoint",))

    def test_full_scope_covers_unactivated_relation(self):
        """Dependency-filtered activation must not hide unactivated relation failures from full evaluation."""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))  # Activates avoid_brand only
        self.assertNotIn("back_endpoint", session.rounds[0].compiled.requirements)
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            observations = dict(ALL_PASS_QINGLAN)
            observations["back_endpoint"] = Status.FAIL  # Unactivated relation failed
            session.record_inspection(1, c.candidate_id, observations, inspector="human:T01")
            activated = session.evaluate(1, c.candidate_id)
            self.assertEqual(activated.outcome, "accept")  # Passes activated scope
            full = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(full.outcome, "reject")       # Fails full scope
            self.assertIn("back_endpoint", full.failed)


class StaleAndReleaseTests(unittest.TestCase):
    def test_stale_decision_cannot_advance_after_recompile(self):
        """Stale-decision guard: decisions bind to compile_seq and reject sequence drift."""
        session = make_session(budget=3)
        r1 = session.compile_round(frozenset({("mountain", "layout")}))
        r2 = session.compile_round(frozenset({("mist_band", "path")}))
        self.assertGreater(r2.compile_seq, r1.compile_seq)  # Session-wide monotonic counter
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            session.evaluate(1, c.candidate_id)
            r1.compile_seq = 99  # Induce state drift to verify stale-decision rejection
            with self.assertRaisesRegex(WorkflowError, "Stale decision"):
                session.evaluate(1, c.candidate_id)

    def test_advance_forces_reevaluation_with_latest_inspection(self):
        """Regression A: a new FAIL inspection after an earlier accept forces advance() to reject."""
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
        """Separate eligibility, selection, and confirmation: block advance without selection or passing check."""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            with self.assertRaisesRegex(WorkflowError, "selection"):
                session.advance(1, confirmed=frozenset({"target_mountain_layout"}))
            session.record_inspection(1, c.candidate_id, {}, inspector="human:T01")  # Empty observations -> pending
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            with self.assertRaisesRegex(WorkflowError, "not eligible"):
                session.advance(1, confirmed=frozenset({"target_mountain_layout"}))

    def test_release_requires_explicit_confirmation_and_cannot_touch_fixed(self):
        """Invalid release: release requires explicit confirmation and cannot release fixed conditions."""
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
        """Comparator strategies reject confirmations while still applying task-level releases (C)."""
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
                    self.assertNotIn("mountain_style", session._effective_catalog(r2))  # Released clause exits catalog


class FailureAndDuplicateTests(unittest.TestCase):
    def test_service_failure_recorded_append_only(self):
        """Service failures are logged append-only without overwriting earlier entries."""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        f1 = session.register_service_failure(1, "empty_return", "service returned empty list")
        f2 = session.register_service_failure(1, "rejected", "second call rejected")
        record = session.rounds[0]
        self.assertEqual([f.failure_id for f in record.service_failures], [f1.failure_id, f2.failure_id])
        self.assertEqual(record.status, "failed_generation")
        with self.assertRaises(WorkflowError):
            session.register_service_failure(1, "bogus_kind", "x")

    def test_candidate_ids_unique_and_hashed(self):
        """Repeated registrations get unique IDs while SHA-256 hashes reflect file bytes."""
        session = make_session()
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            f1 = one_candidate_file(Path(tmp), "a.png")
            f2 = one_candidate_file(Path(tmp), "b.png")
            c1 = session.register_candidate(1, str(f1))
            c2 = session.register_candidate(1, str(f2))
            self.assertNotEqual(c1.candidate_id, c2.candidate_id)
            self.assertEqual(c1.sha256, c2.sha256)  # Identical content -> identical hash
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
        """All strategies share the same full catalog and reach identical task-level decisions."""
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
            self.assertEqual(value[0], base[0], f"{strategy} catalog mismatch")
            self.assertEqual(value[1], base[1], f"{strategy} task-level outcome mismatch")
            self.assertEqual(value[2], base[2], f"{strategy} unknown set mismatch")
        self.assertEqual(base[1], "accept")

    def test_full_checklist_prompt_includes_all_relation_clauses(self):
        """Full preservation checklist includes all relation clauses without dependency filtering."""
        session = make_session(Strategy.FULL_CHECKLIST)
        r = session.compile_round(frozenset({("mountain", "layout")}))
        task = cases()["qinglan"]
        for relation in task.relations:
            for clause in relation.checks:
                self.assertIn(clause.text, r.compiled.prompt)

    def test_local_edit_prompt_has_no_relation_clauses(self):
        session = make_session(Strategy.LOCAL_EDIT)
        r = session.compile_round(frozenset({("mountain", "layout")}))
        task = cases()["qinglan"]
        for relation in task.relations:
            for clause in relation.checks:
                self.assertNotIn(clause.text, r.compiled.prompt)
        self.assertEqual(r.active_relations, ())


class EndToEndTests(unittest.TestCase):
    def test_full_two_round_process_compiles_exports_imports_decides_and_transfers(self):
        """End-to-end two-round workflow: compile, export, register, inspect, evaluate, select, advance, export."""
        export_root = Path(tempfile.mkdtemp())
        session = make_session(budget=2)
        r1 = session.compile_round(frozenset({("mountain", "layout")}), export_root=export_root)
        self.assertTrue(r1.request_dir and Path(r1.request_dir, "prompt.txt").is_file())
        manifest = json.loads(Path(r1.request_dir, "request-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["strategy"], "relation_constrained")
        self.assertEqual(manifest["service_meta_template"]["seed"], "not_provided")
        with tempfile.TemporaryDirectory() as tmp:
            c1 = session.register_candidate(1, str(one_candidate_file(Path(tmp))), service_meta={"service_name": "logical_test:manual_import"})
            session.record_inspection(1, c1.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01", evidence_notes="logical test truth input")
            decision = session.evaluate(1, c1.candidate_id)
            self.assertEqual(decision.outcome, "accept")
            session.record_selection(1, c1.candidate_id, selector="designer:D1", note="logical test selection")
            session.advance(1, confirmed=frozenset({"target_mountain_layout"}))
            # Cross-round state: confirmed target enters K while mist_band.path becomes the active target
            self.assertIn("target_mountain_layout", [c.id for c in session.task.keep])
            r2 = session.compile_round(frozenset({("mist_band", "path")}))
            self.assertEqual(set(r2.compiled.active_targets), {("mist_band", "path")})
            self.assertIn("target_mountain_layout", r2.compiled.requirements)  # Retained as preservation check
            c2 = session.register_candidate(2, str(one_candidate_file(Path(tmp), "c2.png")))
            self.assertEqual(c2.candidate_id, "C002")
            observations = dict(ALL_PASS_QINGLAN)
            observations["back_endpoint"] = Status.FAIL  # Relation failure in round 2
            session.record_inspection(2, c2.candidate_id, observations, inspector="human:T01")
            d2 = session.evaluate(2, c2.candidate_id)
            self.assertEqual(d2.outcome, "reject")
            self.assertIn("back_endpoint", d2.failed)
            self.assertEqual(d2.candidate_sha256, c2.sha256)  # Decision binds to candidate digest
            session.record_selection(2, None, selector="designer:D1", note="no qualified candidate in logical test")
            session.stop("no_qualified_candidate", note="logical test: round 2 relation failure")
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
            session.advance(1)  # budget=1 -> automatic stop
            self.assertEqual(session.stopped["reason"], "budget_exhausted")
            with self.assertRaises(WorkflowError):
                session.compile_round(frozenset({("mist_band", "path")}))


class TaskPackageTests(unittest.TestCase):
    PKGS = Path(__file__).resolve().parents[1] / "inputs" / "task-packages"

    def test_archive_packages_rebuild_original_tasks(self):
        """Archived task packages reconstruct the original Tasks and verify exact source quotations."""
        runtime_root = Path(__file__).resolve().parents[1] / "runtime"
        for pkg, label in [("camellia_fixture.json", "camellia"), ("qinglan_fixture.json", "qinglan")]:
            with self.subTest(pkg=pkg):
                task, spec = load_task_package(self.PKGS / pkg, source_root=runtime_root)
                self.assertEqual(task, cases()[label])
                self.assertTrue(spec["freeze"]["frozen_at"])  # Freeze metadata present

    def test_new_instruction_package_loads_and_runs(self):
        """new_instruction packages load and run without claiming historical archive provenance."""
        task, spec = load_task_package(self.PKGS / "new_instruction_fixture.json", verify_archive_sources=False)
        session = make_session(case=None, budget=1) if False else WorkflowSession(
            task, task_label=spec["task_label"], strategy=Strategy.RELATION_CONSTRAINED,
            base_image=BASE, comparison_basis=BASE, budget_rounds=1, evidence_class="logical_test")
        r1 = session.compile_round(frozenset({("front_graphic", "composition")}))
        self.assertEqual(set(r1.compiled.active_targets), {("front_graphic", "composition")})
        self.assertEqual(r1.active_relations, ("graph_avoids_brand",))  # Dependency activation works
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, {}, inspector="human:T01")
            decision = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(decision.outcome, "pending")  # Missing observations remain UNKNOWN

    def test_missing_freeze_info_rejected(self):
        """Reject task packages lacking pre-generation freeze metadata."""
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
        """Unsuccessful tasks stay in the denominator; UNKNOWN never counts as PASS."""
        s1 = make_session(budget=1)
        s1.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = s1.register_candidate(1, str(one_candidate_file(Path(tmp))))
            s1.register_service_failure(1, "empty_return", "test failure entry")
            obs = dict(ALL_PASS_QINGLAN)
            obs["geometry"] = Status.FAIL  # Fixed condition failed -> task unsuccessful
            obs.pop("mountain_style")      # Omitted observation -> stays UNKNOWN, never PASS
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
            self.assertEqual(pres_cat.get("unknown", 0), 1)  # Missing observation = UNKNOWN
            self.assertEqual(row["unknown_total"], 1)
            self.assertEqual(row["stop_reason"], "no_qualified_candidate")
            self.assertEqual(row["final_full_outcome"], "not_selected")  # Evaluated endpoint was not selected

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
            self.assertEqual(summary["rows"][0]["categories"]["target"]["pass"], 2)  # Both Qinglan targets passed


class ReworkRegressionTests(unittest.TestCase):
    """Regression tests for workflow acceptance invariants A–H."""

    def test_B_rejected_candidate_cannot_advance_without_correction_path(self):
        """B: Rejected candidates cannot adopt; correction path is explicit and disallows confirmation."""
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
            session.advance(1, continue_with_correction=True, operator="designer:D1", note="retained as correction reference")
            record = session.rounds[0]
            self.assertEqual(record.advance_path, "continue_with_correction")
            self.assertEqual(record.status, "advanced_with_correction")
            self.assertEqual(record.confirmed, ())  # No confirmation on correction path
            self.assertEqual([x.id for x in session.task.keep], ["mountain_style"])  # K unchanged

    def test_C_released_clause_leaves_catalog_and_inspection_rejected(self):
        """C: Released clauses exit the effective catalog; later inspections for them are rejected."""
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
            self.assertEqual(full.outcome, "accept")  # Released clause no longer blocks task-level pass
            self.assertNotIn("mountain_style", full.checked)

    def test_C_confirmed_clause_returns_to_catalog(self):
        """C: Confirming a clause restores its applicability in the effective catalog."""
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
        """D: Criterion changes for an existing ID require criterion_version_change=True and are logged."""
        from dataclasses import replace
        from constraint_revision import Criterion, Source
        session = make_session(budget=2)
        old = session.task.targets[("mountain", "layout")]
        text = "Logical regression peak layout requirement."
        updated = replace(old, text=text, source=Source("logical-test:new-instruction", text),
                          criterion=Criterion("Logical regression comparison basis", ("new_peak_check",)))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(WorkflowError, "criterion_version_change"):
                session.compile_round(frozenset({("mountain", "layout")}), {("mountain", "layout"): updated})
            r1 = session.compile_round(frozenset({("mountain", "layout")}), {("mountain", "layout"): updated},
                                       criterion_version_change=True)
            self.assertEqual(list(session.evaluation_catalog[old.id].criterion.requirements), ["new_peak_check"])
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            obs = {cid: "pass" for cid in session._effective_catalog(r1)}
            session.record_inspection(1, c.candidate_id, obs, inspector="human:T01")
            full = session.evaluate(1, c.candidate_id, scope="full")
            self.assertEqual(full.outcome, "accept")  # Full scope uses the same updated criterion
            effective = session._effective_catalog(r1)
            self.assertEqual(list(effective["target_mountain_layout"].criterion.requirements), ["new_peak_check"])
            self.assertTrue(session._catalog_version_events)

    def test_D_wording_refinement_with_same_criterion_allowed_and_recorded(self):
        from dataclasses import replace
        from constraint_revision import Source
        session = make_session(budget=2)
        old = session.task.targets[("mountain", "layout")]
        text = old.text + " (wording refinement, unchanged criterion)"
        updated = replace(old, text=text, source=Source("logical-test:new-description", text))
        session.compile_round(frozenset({("mountain", "layout")}), {("mountain", "layout"): updated})
        self.assertTrue(session._wording_refinements)
        self.assertFalse(session._catalog_version_events)

    def test_E_all_strategies_retain_updated_descriptions(self):
        """E: All three strategies retain updated target descriptions across rounds."""
        from dataclasses import replace
        from constraint_revision import Source
        for strategy in Strategy:
            with self.subTest(strategy=strategy):
                session = make_session(strategy=strategy, budget=2)
                old = session.task.targets[("mountain", "layout")]
                text = old.text + " [logical_regression:updated_description]"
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
        """F: Exported record includes per-round confirmed/released sets, operator, K transition, catalog snapshot, and signatures."""
        session = make_session(budget=2)
        session.compile_round(frozenset({("mountain", "layout")}))
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            session.record_inspection(1, c.candidate_id, dict(ALL_PASS_QINGLAN), inspector="human:T01")
            session.evaluate(1, c.candidate_id)
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            session.advance(1, confirmed=frozenset({"target_mountain_layout"}),
                            released=frozenset({"mountain_style"}), release_confirmed=True,
                            operator="designer:D1", note="logical regression")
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
            # Releases apply to subsequent rounds while preserving the current round's snapshot.
            self.assertIn("mountain_style", rnd["effective_catalog_ids"])
            self.assertIn("mountain_style", rnd["catalog_snapshot"])
            self.assertEqual(rnd["catalog_version"], session.rounds[0].catalog_version)
            sig = rnd["decisions"]["C001[activated]"]["requirement_signature_full"]
            self.assertIsInstance(sig, list)
            self.assertTrue(all(len(item) == 4 and isinstance(item[3], list) for item in sig))
            self.assertIn("target_mountain_layout", [item[0] for item in sig])  # [id, text, basis, [requirements]]

    def test_G_failure_feedback_routes_into_next_compilation(self):
        """G: Failed clauses enter the corrective-focus prompt section; stale clauses are logged."""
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
            self.assertEqual(r2.feedback_source["dropped_stale_clause_ids"], [])  # Clause remains applicable

    def test_G_stale_feedback_clause_is_recorded_as_dropped(self):
        """G: Inactive feedback clauses are recorded as dropped rather than injected into the prompt."""
        session = make_session(budget=3)
        r1 = session.compile_round(frozenset({("mountain", "layout")}))  # Activates avoid_brand
        with tempfile.TemporaryDirectory() as tmp:
            c = session.register_candidate(1, str(one_candidate_file(Path(tmp))))
            obs = {cid: "pass" for cid in session.evaluation_catalog}
            obs["back_endpoint"] = Status.FAIL
            obs["brand_clearance"] = Status.FAIL
            session.record_inspection(1, c.candidate_id, obs, inspector="human:T01")
            decision = session.evaluate(1, c.candidate_id)
            session.record_selection(1, c.candidate_id, selector="designer:D1")
            session.advance(1, continue_with_correction=True, operator="designer:D1")
            # Round 2 edits mist_band.path so brand_clearance is no longer active.
            r2 = session.compile_round(frozenset({("mist_band", "path")}),
                                       feedback=_as_core_decision_public(decision),
                                       feedback_source={"round": 1, "candidate_id": c.candidate_id})
            self.assertNotIn("本次纠偏重点", r2.compiled.prompt)  # Sole failed clause is stale and omitted
            self.assertEqual(sorted(r2.feedback_source["dropped_stale_clause_ids"]), ["brand_clearance"])
            self.assertEqual(r2.feedback_source["failed_clause_ids"], ["brand_clearance"])

    def test_H_summary_strict_mode_rejects_mixed_evidence_and_groups_by_strategy(self):
        """H: Strict summary rejects mixed evidence classes and keeps task-by-strategy pairing."""
        s1 = make_session(budget=1)
        s1.compile_round(frozenset({("mountain", "layout")}))
        s2 = WorkflowSession(cases()["qinglan"], task_label="real_run_placeholder", strategy=Strategy.RELATION_CONSTRAINED,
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
            self.assertEqual(real_only["n_success"], 0)  # Unsuccessful task stays in denominator
            self.assertIn("pairing_note", real_only)
            self.assertIn("relation_constrained", real_only["strategy_summary"])
            self.assertEqual(real_only["unique_tasks"], 1)
            logical_only = summarize_records([p1, p2], evidence_scope="logical_test")
            self.assertEqual(logical_only["n_records"], 1)
            self.assertEqual(logical_only["evidence_scope"], "logical_test")


class StateConsistencyTests(unittest.TestCase):
    """Invariants I–L and adjacent state-consistency tests on explicit logical inputs."""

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
            self.assertTrue(row["ever_accepted_full"])  # Prior pass never substitutes for current full eligibility.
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
        new = replace(old, text="logical_version_2", source=Source("logical", "logical_version_2"),
                      criterion=Criterion("logical_new_basis", ("new_requirement",)))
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
            obs[old.id] = {"new_requirement": "fail"}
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
        changed = replace(old, text="logical_rewrite", source=Source("logical", "logical_rewrite"),
                          criterion=Criterion("logical_new_basis", ("new_requirement",)))
        s._released_clause_ids.add(old.id)  # Verify failed compilation does not restore released clauses.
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
                new = replace(old, text="logical_rewrite", source=Source("logical", "logical_rewrite"),
                              criterion=Criterion("new_basis", ("new_requirement",)) if change_criterion else old.criterion)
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
    """Test helper converting a DecisionRecord to a core Decision."""
    from constraint_revision import Decision as CoreDecision
    return CoreDecision(
        outcome=decision.outcome, failed=decision.failed, unknown=decision.unknown,
        checked={cid: Status(v) for cid, v in decision.checked.items()},
        requirement_signature=decision.requirement_signature,
    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
