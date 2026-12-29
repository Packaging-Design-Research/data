from pathlib import Path
import tempfile, unittest
from test_revision_workflow import make_session, ALL_PASS_QINGLAN, one_candidate_file, Strategy, WorkflowError

class FullGateTests(unittest.TestCase):
    def prepare(self, tmp, status='pass', strategy=Strategy.RELATION_CONSTRAINED):
        s=make_session(strategy=strategy)
        s.compile_round(frozenset({('mountain','layout')}))
        c=s.register_candidate(1,str(one_candidate_file(Path(tmp),'full-gate-logical.bin')))
        obs=dict(ALL_PASS_QINGLAN,back_endpoint=status)
        s.record_inspection(1,c.candidate_id,obs,inspector='logical_test:full_gate')
        return s,c

    def gate_blocks(self,status):
        for strategy in Strategy:
            with self.subTest(strategy=strategy), tempfile.TemporaryDirectory() as tmp:
                s,c=self.prepare(tmp,status,strategy)
                s.record_selection(1,c.candidate_id,selector='logical_test:selection')
                before=s.task
                with self.assertRaisesRegex(WorkflowError,'not eligible'):
                    s.advance(1)
                self.assertEqual(s.task,before)
                self.assertEqual(s.rounds[0].advance_path,'')

    def test_inactive_relation_fail_blocks_adoption_all_strategies(self):
        self.gate_blocks('fail')

    def test_inactive_relation_unknown_blocks_adoption_all_strategies(self):
        self.gate_blocks('unknown')

    def test_inactive_failure_cannot_confirm_keep(self):
        with tempfile.TemporaryDirectory() as tmp:
            s,c=self.prepare(tmp,'fail')
            s.record_selection(1,c.candidate_id,selector='logical_test:selection')
            with self.assertRaisesRegex(WorkflowError,'cannot confirm'):
                s.advance(1,continue_with_correction=True,confirmed=frozenset({'target_mountain_layout'}))
            self.assertNotIn('target_mountain_layout',[x.id for x in s.task.keep])

    def test_inactive_failure_can_continue_correction_without_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            s,c=self.prepare(tmp,'fail')
            s.record_selection(1,c.candidate_id,selector='logical_test:selection')
            s.advance(1,continue_with_correction=True)
            self.assertEqual(s.rounds[0].advance_path,'continue_with_correction')
            self.assertEqual(s.rounds[0].advance_gate_scope,'full')
            self.assertNotIn('target_mountain_layout',[x.id for x in s.task.keep])

    def test_full_pass_requires_explicit_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            s,c=self.prepare(tmp)
            s.evaluate(1,c.candidate_id,scope='full')
            with self.assertRaisesRegex(WorkflowError,'selection'):
                s.advance(1,confirmed=frozenset({'target_mountain_layout'}))

    def test_full_pass_does_not_automatically_confirm(self):
        with tempfile.TemporaryDirectory() as tmp:
            s,c=self.prepare(tmp)
            s.record_selection(1,c.candidate_id,selector='logical_test:selection')
            s.advance(1)
            self.assertNotIn('target_mountain_layout',[x.id for x in s.task.keep])

    def test_full_pass_allows_explicit_target_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            s,c=self.prepare(tmp)
            s.record_selection(1,c.candidate_id,selector='logical_test:selection')
            s.advance(1,confirmed=frozenset({'target_mountain_layout'}))
            self.assertIn('target_mountain_layout',[x.id for x in s.task.keep])
            self.assertEqual(s.rounds[0].decisions[(c.candidate_id,'full')].outcome,'accept')

    def test_latest_inactive_failure_invalidates_prior_full_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            s,c=self.prepare(tmp)
            s.evaluate(1,c.candidate_id,scope='full')
            s.record_selection(1,c.candidate_id,selector='logical_test:selection')
            s.record_inspection(1,c.candidate_id,dict(ALL_PASS_QINGLAN,back_endpoint='fail'),inspector='logical_test:updated')
            with self.assertRaisesRegex(WorkflowError,'not eligible'):
                s.advance(1,confirmed=frozenset({'target_mountain_layout'}))
            self.assertEqual(s.rounds[0].decisions[(c.candidate_id,'full')].outcome,'reject')

    def test_export_records_full_gate_and_both_eligibility_scopes(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            s,c=self.prepare(tmp)
            s.record_selection(1,c.candidate_id,selector='logical_test:selection')
            s.advance(1)
            data=json.loads(s.export_record(Path(tmp)/'logical_record.json').read_text(encoding='utf-8'))
            r=data['rounds'][0]
            self.assertEqual(r['advance_gate_scope'],'full')
            self.assertIn(c.candidate_id+'[full]',r['decisions'])
            self.assertIn(c.candidate_id+'[activated]',r['decisions'])

    def test_release_fixed_constraint_still_blocked_after_full_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            s,c=self.prepare(tmp)
            s.record_selection(1,c.candidate_id,selector='logical_test:selection')
            fixed=s.task.fixed[0].id
            with self.assertRaisesRegex(WorkflowError,'Fixed'):
                s.advance(1,released=frozenset({fixed}),release_confirmed=True)

if __name__=='__main__':unittest.main()
