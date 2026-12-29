from pathlib import Path
from dataclasses import replace
from itertools import combinations
from copy import deepcopy
import argparse
import csv
import hashlib
import json
import random
import sys

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description="Rerun the controlled software experiment")
parser.add_argument("--variant", choices=("full", "all_relations", "no_scope_guard", "no_new_history"), required=True)
variant = parser.parse_args().variant

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()

def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def csvout(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

manifest = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
for item in manifest["task_inputs"] + manifest["variants"]:
    assert sha(HERE / item["copy"]) == item["sha256"]
sys.path.insert(0, str(HERE / "code" / variant / "src"))
import revision_workflow as wf
import constraint_revision as core

fixture=HERE/'inputs'/'controlled_candidate.bin'
asset=wf.AssetIdentity('controlled_nonimage_fixture',str(fixture),sha(fixture))
def session(task,label):
    return wf.WorkflowSession(task,task_label=label,strategy=wf.Strategy.RELATION_CONSTRAINED,
        base_image=asset,comparison_basis=asset,budget_rounds=4,evidence_class='logical_test',
        task_package_meta={'experiment':'controlled mechanism intervention','not_actual_image_judgment':True})
def ordered(items,rng):
    items=list(items);rng.shuffle(items);return items
def permuted(task,rng):
    return replace(task,nodes=dict(ordered(task.nodes.items(),rng)),targets=dict(ordered(task.targets.items(),rng)),
        fixed=tuple(ordered(task.fixed,rng)),keep=tuple(ordered(task.keep,rng)),
        relations=tuple(ordered(task.relations,rng)),context=tuple(ordered(task.context,rng)))
def clause(c):
    return (c.id,c.text,tuple(sorted(c.keys)),c.criterion.reference_basis,c.criterion.requirements)
def semantic(record):
    return {'targets':sorted((tuple(k),clause(v)) for k,v in record.compiled.targets.items()),
        'active_targets':sorted((tuple(k),clause(v)) for k,v in record.compiled.active_targets.items()),
        'checks':sorted(clause(c) for c in record.compiled.checks),
        'protected':sorted(clause(c) for c in record.compiled.protected),
        'relations':sorted(record.compiled.active_relations),
        'full_catalog':sorted(clause(c) for c in record.catalog_snapshot.values())}
def status_input(record,mode,rng=None):
    values=[(cid,'pass') for cid in sorted(record.catalog_snapshot)]
    if mode=='fail':values[0]=(values[0][0],'fail')
    if mode=='missing':values=values[1:]
    return dict(values if rng is None else ordered(values,rng))
def evaluate_modes(s,record,rng=None):
    c=s.register_candidate(record.index,str(fixture),service_meta={'source':'controlled_nonimage_fixture'})
    out={}
    for mode in ['pass','fail','missing']:
        s.record_inspection(record.index,c.candidate_id,status_input(record,mode,rng),
            inspector='controlled_program_input',evidence_notes='Controlled status input for the software test')
        out[mode]=s.evaluate(record.index,c.candidate_id,scope='full').outcome
    return out
def probe_clause(old,tag):
    phrase='[controlled_proposal:'+tag+'] '+old.text
    return replace(old,text=phrase,source=core.Source('controlled_program_proposal',phrase))
def qualify_select(s,r,mode='pass'):
    c=s.register_candidate(r.index,str(fixture),service_meta={'source':'controlled_nonimage_fixture'})
    s.record_inspection(r.index,c.candidate_id,status_input(r,mode),inspector='controlled_program_input',
        evidence_notes='Controlled status input for the software test')
    s.record_selection(r.index,c.candidate_id,selector='controlled_program_input',note='Controlled selection for testing')
    return c
def snapshot(s):
    return (s.task,len(s.rounds),s._compile_seq,dict(s.evaluation_catalog),set(s._released_clause_ids))

stability=[];compiles=[];scope_rows=[];history_rows=[];gate_rows=[];prefix_records=[]
rng=random.Random(manifest['seed'])
for item in manifest['task_inputs']:
    path=HERE/item['copy'];task,meta=wf.load_task_package(path)
    label=path.stem;keys=sorted(task.targets)
    assert len(keys)==2
    scopes=[frozenset(c) for n in range(1,3) for c in combinations(keys,n)]
    for writable in scopes:
        s=session(task,label);baseline=s.compile_round(writable);canon=semantic(baseline)
        outcomes=evaluate_modes(s,baseline)
        expected={'pass':'accept','fail':'reject','missing':'pending'}
        if outcomes!=expected:raise RuntimeError(('Shared qualification decision mismatch',label,outcomes))
        wanted={c.id for reln in task.relations if reln.dependencies & writable for c in reln.checks}
        all_relation_ids={c.id for reln in task.relations for c in reln.checks}
        actual={c.id for c in baseline.compiled.checks}&all_relation_ids
        compiles.append({'input_state':label,'task':label[:3],
            'writable':'|'.join('.'.join(k) for k in sorted(writable)),
            'selected_relation_checks':len(actual),'dependency_relevant_checks':len(wanted),
            'all_relation_checks':len(all_relation_ids),'omitted_relevant_checks':len(wanted-actual),
            'extra_relation_checks':len(actual-wanted),'compiled_prompt_chars':len(baseline.compiled.prompt),
            'check_subrequirements':sum(len(c.criterion.requirements) for c in baseline.compiled.checks),
            'checks_selected_ids':sorted(actual),'prompt':baseline.compiled.prompt})
        for rep in range(manifest['permutations_per_scope']):
            transformed=permuted(task,rng);sp=session(transformed,label)
            rp=sp.compile_round(writable);result=evaluate_modes(sp,rp,rng)
            stability.append({'variant':variant,'input_state':label,'task':label[:3],
                'scope':'|'.join('.'.join(k) for k in sorted(writable)),'permutation':rep+1,
                'semantic_same':semantic(rp)==canon,'qualification_same':result==outcomes,
                'prompt_bytes_same':rp.compiled.prompt==baseline.compiled.prompt,
                'prompt_char_count_same':len(rp.compiled.prompt)==len(baseline.compiled.prompt)})
        if len(writable)!=1:continue
        active=next(iter(writable));inactive=next(k for k in keys if k not in writable)
        edits={active:probe_clause(task.targets[active],'active_target'),inactive:probe_clause(task.targets[inactive],'unauthorized_target')}
        good=session(task,label);r=good.compile_round(writable,{active:edits[active]})
        legal_active_changed=r.compiled.targets[active].text!=task.targets[active].text
        legal_inactive_preserved=r.compiled.targets[inactive]==task.targets[inactive]
        bad=session(task,label);before=snapshot(bad)
        rejected=False;message='';changes=0
        try:
            rr=bad.compile_round(writable,edits)
            changes=int(rr.compiled.targets[inactive]!=task.targets[inactive])
        except ValueError as error:rejected=True;message=str(error)
        scope_rows.append({'variant':variant,'input_state':label,'task':label[:3],
            'active':'.'.join(active),'inactive':'.'.join(inactive),
            'legal_active_changed':legal_active_changed,'legal_inactive_preserved':legal_inactive_preserved,
            'out_of_scope_rejected':rejected,'unauthorized_description_changes':changes,
            'rejected_operation_atomic':snapshot(bad)==before if rejected else None,'message':message})
        cid=task.targets[active].id
        def confirmed_prefix():
            ss=session(task,label);first=ss.compile_round(writable)
            qualify_select(ss,first);ss.advance(first.index,confirmed=frozenset({cid}),
                operator='controlled_program_input',note='Controlled confirmation for testing')
            return ss
        hs=confirmed_prefix()
        kept=cid in {c.id for c in hs.task.keep}
        description_kept=hs.task.targets[active]==task.targets[active]
        old_try=confirmed_prefix();before=snapshot(old_try)
        blocked=False;msg=''
        try:old_try.compile_round(writable,{active:probe_clause(task.targets[active],'unreleased_target_rewrite')})
        except ValueError as error:blocked=True;msg=str(error)
        follow=hs.compile_round(frozenset({inactive}))
        required_in_next_prompt=cid in {c.id for c in follow.compiled.checks}
        qualify_select(hs,follow)
        release_ids=frozenset({cid}) if kept else frozenset()
        hs.advance(follow.index,released=release_ids,release_confirmed=bool(release_ids),
            operator='controlled_program_input',note='Controlled release for testing')
        released=hs.compile_round(writable,{active:probe_clause(task.targets[active],'released_target_rewrite')})
        after_release_success=released.compiled.targets[active].text!=task.targets[active].text
        history_rows.append({'variant':variant,'input_state':label,'task':label[:3],
            'confirmed_target':cid,'next_target':task.targets[inactive].id,
            'new_confirmation_in_keep':kept,'full_description_still_saved':description_kept,
            'confirmed_check_in_next_prompt':required_in_next_prompt,'unreleased_rewrite_blocked':blocked,
            'blocked_operation_atomic':snapshot(old_try)==before if blocked else None,
            'explicit_release_followed_by_legal_rewrite':after_release_success,'message':msg})
        for mode in ['fail','missing']:
            gs=session(task,label);gr=gs.compile_round(writable);qualify_select(gs,gr,mode)
            error_text='';denied=False
            try:gs.advance(gr.index,confirmed=frozenset({cid}),operator='controlled_program_input')
            except ValueError as error:denied=True;error_text=str(error)
            gate_rows.append({'variant':variant,'input_state':label,'confirmed_target':cid,'input_mode':mode,
                'unqualified_confirmation_rejected':denied,'no_new_history':cid not in {c.id for c in gs.task.keep},
                'message':error_text})
        hs.export_record(HERE/'results'/variant/'controlled_traces'/(label+'__'+cid+'.json'))

out=HERE/'results'/variant;out.mkdir(parents=True,exist_ok=True)
csvout(out/'permutations.csv',stability)
csvout(out/'scope_checks.csv',scope_rows)
csvout(out/'preservation_checks.csv',history_rows)
csvout(out/'qualification_checks.csv',gate_rows)
dump(out/'compiled_prompts.json',compiles)
summary={'variant':variant,'independent_packaging_tasks':3,'frozen_input_states':6,'scope_combinations':len(compiles),
    'input_permutations':len(stability),'semantic_same':sum(x['semantic_same'] for x in stability),
    'qualification_same':sum(x['qualification_same'] for x in stability),
    'prompt_byte_same':sum(x['prompt_bytes_same'] for x in stability),
    'prompt_chars_same':sum(x['prompt_char_count_same'] for x in stability),
    'compiled_prompt_chars_total':sum(x['compiled_prompt_chars'] for x in compiles),
    'relation_check_entries_total':sum(x['selected_relation_checks'] for x in compiles),
    'omitted_relevant_checks':sum(x['omitted_relevant_checks'] for x in compiles),
    'extra_relation_checks':sum(x['extra_relation_checks'] for x in compiles),
    'scope_probes':len(scope_rows),'legal_edits_succeeded':sum(x['legal_active_changed'] and x['legal_inactive_preserved'] for x in scope_rows),
    'out_of_scope_rejected':sum(x['out_of_scope_rejected'] for x in scope_rows),
    'unauthorized_description_changes':sum(x['unauthorized_description_changes'] for x in scope_rows),
    'history_traces':len(history_rows),'new_confirmation_retained':sum(x['new_confirmation_in_keep'] for x in history_rows),
    'full_descriptions_saved':sum(x['full_description_still_saved'] for x in history_rows),
    'confirmed_check_in_next_prompt':sum(x['confirmed_check_in_next_prompt'] for x in history_rows),
    'unreleased_rewrite_blocked':sum(x['unreleased_rewrite_blocked'] for x in history_rows),
    'release_then_rewrite_succeeded':sum(x['explicit_release_followed_by_legal_rewrite'] for x in history_rows),
    'unqualified_confirmation_control_inputs':len(gate_rows),
    'unqualified_confirmation_rejected':sum(x['unqualified_confirmation_rejected'] for x in gate_rows),
    'evidence_class':'controlled_program_experiment','new_image_generations':0,'new_human_ratings':0,
    'not_proof_of_image_quality_or_stochastic_generation_stability':True}
dump(out/'summary.json',summary)
print(json.dumps(summary,ensure_ascii=False),flush=True)
