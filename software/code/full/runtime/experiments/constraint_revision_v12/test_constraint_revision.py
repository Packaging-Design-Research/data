"""Function tests on logical inputs; no generated or newly evaluated images."""

from dataclasses import replace
from pathlib import Path
import unittest

from constraint_revision import Status, Source, aggregate_status, assess, compile_revision, confirmed_history, prepare_next_round, release_history
from source_cases import camellia, qinglan, cases


ROOT = Path(__file__).resolve().parents[2]


class RuleTests(unittest.TestCase):
    def compile(self, task=None, **kwargs):
        task = task or qinglan()
        return compile_revision(task, frozenset(task.targets), {}, **kwargs)

    def test_exact_source_quotations(self):
        for task in cases().values():
            clauses = (*task.fixed, *task.keep, *task.targets.values(), *(c for r in task.relations for c in r.checks))
            for clause in clauses:
                with self.subTest(clause=clause.id):
                    located = clause.source.locate(ROOT)
                    self.assertGreater(located["end"], located["start"])

    def test_relation_rules_change_prompt_and_required_checks(self):
        for task in cases().values():
            full, base = self.compile(task), self.compile(task, use_relations=False)
            self.assertEqual(full.protected, base.protected)
            self.assertEqual(full.targets, base.targets)
            additional = set(full.requirements) - set(base.requirements)
            self.assertEqual(len(additional), 3)
            for cid in additional:
                self.assertIn(full.requirements[cid].text, full.prompt)
                self.assertNotIn(full.requirements[cid].text, base.prompt)

    def test_relation_activation_respects_attribute_dependencies(self):
        task = qinglan()
        compiled = compile_revision(task, frozenset({("mountain", "layout")}), {})
        self.assertEqual(compiled.active_relations, ("avoid_brand",))
        self.assertNotIn("back_endpoint", compiled.requirements)
        self.assertIn(("mist_band", "path"), compiled.targets)
        self.assertNotIn(("mist_band", "path"), compiled.active_targets)
        self.assertNotIn("target_band_path", compiled.requirements)

    def test_same_object_different_attribute_is_allowed(self):
        compiled = self.compile()
        self.assertIn("target_mountain_layout", compiled.requirements)
        self.assertIn("mountain_style", compiled.requirements)

    def test_local_update_preserves_protected_and_unedited_target_text(self):
        task = qinglan()
        key = ("mountain", "layout")
        previous = replace(task.targets[key], text="将主要山峰组织在正面右下方，主峰完整落在正面之内，与左上方的品牌文字形成清楚的呼应。", source=Source("manuscript/working-v11/supplement-S1/prompts/04-D.txt", "将主要山峰组织在正面右下方，主峰完整落在正面之内，与左上方的品牌文字形成清楚的呼应。"))
        previous.source.locate(ROOT)
        initial = replace(task, targets={**task.targets, key: previous})
        updated = compile_revision(initial, frozenset({key}), {key: task.targets[key]})
        self.assertEqual(updated.targets[("mist_band", "path")], initial.targets[("mist_band", "path")])
        self.assertEqual(updated.protected, (*initial.fixed, *initial.keep))
        self.assertNotEqual(updated.targets[key].text, initial.targets[key].text)
        self.assertIn("未改写描述：" + initial.targets[("mist_band", "path")].text, updated.prompt)
        self.assertEqual(set(updated.active_targets), {key})
        self.assertNotIn("target_band_path", updated.requirements)
        for clause in updated.protected:
            self.assertIn(clause.text, updated.prompt)

    def test_out_of_scope_edit_rejected(self):
        task = qinglan()
        with self.assertRaisesRegex(ValueError, "outside"):
            compile_revision(task, frozenset(task.targets), {("brand", "content"): task.fixed[0]})

    def test_unknown_object_and_missing_target_instruction_rejected(self):
        task = qinglan()
        with self.assertRaisesRegex(ValueError, "Unresolved"):
            compile_revision(task, frozenset({*task.targets, ("unknown", "density")}), {})
        with self.assertRaisesRegex(ValueError, "Missing target"):
            compile_revision(task, frozenset({("back", "boundary")}), {})

    def test_fixed_or_unreleased_attribute_cannot_be_edited(self):
        task = qinglan()
        for key in (("brand", "content"), ("mountain", "style")):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "conflicts"):
                compile_revision(task, frozenset({*task.targets, key}), {})

    def test_unknown_is_pending_not_pass(self):
        compiled = self.compile()
        self.assertEqual(assess(compiled, {}).outcome, "pending")
        truth_input = {cid: Status.PASS for cid in compiled.requirements}
        truth_input["mountain_style"] = Status.UNKNOWN
        self.assertEqual(assess(compiled, truth_input).outcome, "pending")

    def test_hard_failure_cannot_be_offset_by_other_passes_or_aesthetic_metadata(self):
        compiled = self.compile()
        truth_input = {cid: Status.PASS for cid in compiled.requirements}
        truth_input["geometry"] = Status.FAIL
        truth_input["aesthetic_score"] = 1000
        self.assertEqual(assess(compiled, truth_input).outcome, "reject")

    def test_relation_failure_changes_logical_acceptance(self):
        task = qinglan()
        full, base = self.compile(task), self.compile(task, use_relations=False)
        truth_input = {cid: Status.PASS for cid in full.requirements}
        truth_input["back_endpoint"] = Status.FAIL
        self.assertEqual(assess(full, truth_input).outcome, "reject")
        self.assertEqual(assess(base, truth_input).outcome, "accept")

    def test_feedback_changes_corrective_focus_without_new_semantic_target(self):
        task = qinglan()
        first = self.compile(task)
        feedback = assess(first, {"back_endpoint": Status.FAIL})
        second = self.compile(task, feedback=feedback)
        self.assertNotEqual(first.prompt, second.prompt)
        self.assertTrue(second.prompt.startswith("本次纠偏重点：至背面内自然变细收束。"))
        self.assertEqual(first.targets, second.targets)
        self.assertEqual(first.protected, second.protected)

    def test_history_requires_acceptance_and_explicit_confirmation(self):
        task = qinglan()
        compiled = self.compile(task)
        unknown = assess(compiled, {})
        self.assertEqual(confirmed_history(task, compiled, unknown, frozenset()), task.keep)
        with self.assertRaisesRegex(ValueError, "cannot update"):
            confirmed_history(task, compiled, unknown, frozenset({"back_endpoint"}))
        accepted = assess(compiled, {cid: Status.PASS for cid in compiled.requirements})
        history = confirmed_history(task, compiled, accepted, frozenset({"back_endpoint"}), designer_selected=True)
        self.assertEqual({c.id for c in history}, {"mountain_style", "back_endpoint"})
        self.assertNotIn("target_mountain_layout", {c.id for c in history})

    def test_stale_decision_cannot_confirm_changed_target(self):
        task = qinglan()
        compiled = self.compile(task)
        decision = assess(compiled, {cid: Status.PASS for cid in compiled.requirements})
        key = ("mountain", "layout")
        original_quote = "将主要山峰组织在正面右下方，主峰完整落在正面之内，与左上方的品牌文字形成清楚的呼应。"
        older = replace(task.targets[key], text=original_quote, source=Source("manuscript/working-v11/supplement-S1/prompts/04-D.txt", original_quote))
        older.source.locate(ROOT)
        changed = replace(task, targets={**task.targets, key: older})
        with self.assertRaisesRegex(ValueError, "does not cover"):
            confirmed_history(changed, self.compile(changed), decision, frozenset({"target_mountain_layout"}), designer_selected=True)

    def test_preservation_release_is_explicit_and_never_releases_fixed_conditions(self):
        task = qinglan()
        self.assertEqual(release_history(task, frozenset({"mountain_style"}), explicitly_confirmed=True), ())
        with self.assertRaisesRegex(ValueError, "explicit"):
            release_history(task, frozenset({"mountain_style"}), explicitly_confirmed=False)
        with self.assertRaisesRegex(ValueError, "Fixed"):
            release_history(task, frozenset({"geometry"}), explicitly_confirmed=True)

    def test_initial_target_mapping_must_match_its_declared_key(self):
        task = qinglan()
        malformed = replace(task, targets={**task.targets, ("mountain", "layout"): task.fixed[0]})
        with self.assertRaisesRegex(ValueError, "Initial target mapping"):
            self.compile(malformed)

    def test_initial_target_attribute_domain_is_checked(self):
        task = qinglan()
        invalid_key = ("mountain", "undefined_attribute")
        malformed_clause = replace(task.targets[("mountain", "layout")], keys=frozenset({invalid_key}))
        malformed = replace(task, targets={invalid_key: malformed_clause})
        with self.assertRaisesRegex(ValueError, "Unresolved object or attribute"):
            self.compile(malformed)

    def test_relation_endpoint_dependency_and_check_keys_are_validated(self):
        task = qinglan()
        original = task.relations[0]
        malformed = (
            replace(original, object="unknown_endpoint"),
            replace(original, dependencies=frozenset({("mountain", "unknown_attribute")})),
            replace(original, checks=(replace(original.checks[0], keys=frozenset({("unknown_object", "layout")})),)),
        )
        for relation in malformed:
            with self.subTest(relation=relation), self.assertRaises(ValueError):
                self.compile(replace(task, relations=(relation, *task.relations[1:])))

    def test_check_eligibility_does_not_imply_designer_selection(self):
        task = qinglan()
        compiled = self.compile(task)
        eligible = assess(compiled, {cid: Status.PASS for cid in compiled.requirements})
        with self.assertRaisesRegex(ValueError, "does not imply"):
            confirmed_history(task, compiled, eligible, frozenset({"target_mountain_layout"}))

    def test_compound_check_uses_three_valued_conjunction(self):
        compiled = self.compile()
        clauses = compiled.requirements["geometry"].criterion.requirements
        values = {name: Status.PASS for name in clauses}
        self.assertEqual(assess(compiled, {"geometry": values}).checked["geometry"], Status.PASS)
        values.pop(clauses[-1])
        self.assertEqual(assess(compiled, {"geometry": values}).checked["geometry"], Status.UNKNOWN)
        values[clauses[0]] = Status.FAIL
        self.assertEqual(assess(compiled, {"geometry": values}).checked["geometry"], Status.FAIL)
        self.assertEqual(aggregate_status(()), Status.UNKNOWN)

    def test_two_round_target_to_preservation_and_explicit_release(self):
        task = qinglan()
        mountain = ("mountain", "layout")
        band = ("mist_band", "path")
        first = compile_revision(task, frozenset({mountain}), {})
        first_eligible = assess(first, {cid: Status.PASS for cid in first.requirements})
        next_round = prepare_next_round(task, first, first_eligible, next_writable=frozenset({band}), confirmed=frozenset({"target_mountain_layout"}), designer_selected=True)
        self.assertEqual(next_round.task.targets, first.targets)
        self.assertEqual(task.keep, qinglan().keep)
        self.assertIn("target_mountain_layout", {c.id for c in next_round.task.keep})
        second = compile_revision(next_round.task, next_round.writable, {})
        self.assertEqual(set(second.active_targets), {band})
        self.assertIn("target_mountain_layout", second.requirements)
        self.assertIn(mountain, second.targets)
        self.assertNotIn("avoid_brand", second.active_relations)
        second_eligible = assess(second, {cid: Status.PASS for cid in second.requirements})
        with self.assertRaisesRegex(ValueError, "conflicts"):
            prepare_next_round(next_round.task, second, second_eligible, next_writable=frozenset({mountain}))
        released = prepare_next_round(next_round.task, second, second_eligible, next_writable=frozenset({mountain}), released=frozenset({"target_mountain_layout"}), release_confirmed=True)
        resumed = compile_revision(released.task, released.writable, {})
        self.assertEqual(set(resumed.active_targets), {mountain})
        self.assertNotIn("target_mountain_layout", {c.id for c in released.task.keep})

    def test_next_round_cannot_release_fixed_condition_or_update_from_failed_candidate(self):
        task = qinglan()
        compiled = self.compile(task)
        failed = assess(compiled, {"geometry": Status.FAIL})
        with self.assertRaisesRegex(ValueError, "cannot update"):
            prepare_next_round(task, compiled, failed, next_writable=frozenset({("mist_band", "path")}), confirmed=frozenset({"target_mountain_layout"}), designer_selected=True)
        eligible = assess(compiled, {cid: Status.PASS for cid in compiled.requirements})
        with self.assertRaisesRegex(ValueError, "Fixed"):
            prepare_next_round(task, compiled, eligible, next_writable=frozenset(task.targets), released=frozenset({"geometry"}), release_confirmed=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
