"""Workflow layer over the finite relation rules (constraint_revision.py).

Organizes the pure functions into a recordable, export/import-first execution
loop: load task -> verify targets and permissions -> dependency-triggered
prompt compilation -> export a generation request package -> register real
candidates or service failures -> record external inspections -> eligibility
-> designer selection / confirmation / release -> next round -> full record.

Program owns state, binding checks and record export. Image generation and
image inspection are performed OUTSIDE by a human or a service and are
labelled as such; no network calls are made here. Truth values supplied in
logical tests are test inputs, never image judgements.

2026-10-11 返工（对应验收报告A–H）：
A advance前对选中候选强制按最新核查重判；判断绑定核查版本。
B 默认推进仅接受合格候选；不合格候选需显式纠偏路径，且不得确认。
C 任务级解除对所有策略生效并从评价目录排除；确认恢复适用；固定条件不可解除。
D 同ID条款判据变更默认拒绝；措辞细化单独记录；版本变更需显式协议并留痕。
E 所有策略保留完整描述历史M；差异只在关系/保持的组织方式，不在信息量。
F 导出逐轮confirmed/released/操作人/K前后/有效判据快照与完整判断签名。
G 失败反馈可显式传入编译（核心feedback通道），失效条款留痕。
H 汇总默认隔离证据身份，按任务×策略保留配对关系。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone, timedelta
from difflib import unified_diff
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Mapping
import hashlib
import json
import sys
import time

_WS = Path(__file__).resolve().parents[1]
_RUNTIME_CODE = _WS / "runtime" / "experiments" / "constraint_revision_v12"
if str(_RUNTIME_CODE) not in sys.path:
    sys.path.insert(0, str(_RUNTIME_CODE))

from constraint_revision import (  # noqa: E402
    Clause,
    Compiled,
    Criterion,
    Decision,
    Relation,
    Source,
    Status,
    Task,
    aggregate_status,
    assess,
    compile_revision,
    prepare_next_round,
    release_history,
    validate_task,
)

TZ = timezone(timedelta(hours=8))
RULE_VERSION = "constraint_revision v12；contrast-vocabulary-v1（仅补充contrasts_with许可；原始与副本SHA见本地映射）"
PROTOCOL_VERSION = "workflow-v4-full-gate（2026-10-14；完整采用资格、逐轮判据快照、终点有效性、失败编译原子提交）"
FAILURE_KINDS = {"empty_return", "rejected", "corrupted", "aborted", "budget_exhausted", "other"}
STOP_REASONS = {"designer_satisfied", "no_qualified_candidate", "budget_exhausted", "external_abort", "other"}
TASK_PACKAGE_SCHEMA = "task-package-v1"
_ALLOWED_KINDS = {"contained_by", "contains", "crosses", "continues", "avoids", "aligns", "adjacent", "contrasts_with"}


class Strategy(str, Enum):
    LOCAL_EDIT = "local_edit"              # 普通局部编辑：仅目标段与共同固定/保持条款
    FULL_CHECKLIST = "full_checklist"      # 完整保持清单：同等关系知识全部列出，不按依赖选择
    RELATION_CONSTRAINED = "relation_constrained"  # 完整关系约束方法


STRATEGY_NOTES = {
    Strategy.LOCAL_EDIT: "提示仅含本轮修改与任务共同固定/保持条款；不激活关系检查；不自动组织跨轮确认（任务级解除事件同等适用）",
    Strategy.FULL_CHECKLIST: "提示逐条追加任务全部关系检查（同等关系知识），不按依赖选择；不自动组织跨轮确认（任务级解除事件同等适用）",
    Strategy.RELATION_CONSTRAINED: "按Writable与依赖交集激活关系检查；维护确认B、解除R与跨轮保持K",
}


@dataclass(frozen=True)
class AssetIdentity:
    """A real image asset with its hash; used for editing base and comparison basis."""
    role: str
    path: str
    sha256: str


@dataclass
class ServiceFailure:
    failure_id: str
    kind: str
    detail: str
    occurred_at: str


@dataclass
class Candidate:
    candidate_id: str
    round_index: int
    file_path: str
    sha256: str
    registered_at: str
    service_meta: dict = field(default_factory=dict)  # 服务未提供的字段保持“未提供”


@dataclass
class InspectionRecord:
    round_index: int
    candidate_id: str
    observations: dict  # clause_id -> "pass"/"fail"/"unknown" 或 子要求映射
    inspector: str      # 例 "human:P01" / "external:服务名"；不得由程序编造
    evidence_notes: str
    recorded_at: str
    seq: int = 0        # 会话内单调递增；判断绑定其依据的核查版本


@dataclass
class DecisionRecord:
    round_index: int
    candidate_id: str
    candidate_sha256: str
    compile_seq: int
    inspection_seq: int   # 该判断依据的核查版本；之后新增核查会使引用过期
    scope: str            # activated | full
    outcome: str          # accept | pending | reject
    failed: tuple
    unknown: tuple
    checked: dict
    requirement_signature: tuple
    extra_clauses: tuple  # 运行中细化目标等新增进评价目录的条款id
    decided_at: str
    catalog_version: str = ""  # 本轮完整判据快照的内容哈希


@dataclass
class RoundRecord:
    index: int
    writable: tuple
    edits: dict
    compile_seq: int
    compiled: Compiled
    prompt_before: str
    prompt_diff: str
    active_relations: tuple
    editing_reference: AssetIdentity
    request_dir: str | None
    candidates: list = field(default_factory=list)
    service_failures: list = field(default_factory=list)
    inspections: list = field(default_factory=list)
    decisions: dict = field(default_factory=dict)        # (candidate_id, scope) -> DecisionRecord
    decision_history: list = field(default_factory=list)  # 被新判断覆盖的旧判断（审计留痕）
    selection: dict | None = None                         # {candidate_id, selector, note, at}
    status: str = "prepared"
    started_at: str = ""
    elapsed_seconds: float = 0.0
    confirmed: tuple = ()            # 本轮推进时确认进K的条款id（空=无）
    released: tuple = ()             # 本轮推进时解除的条款id（空=无）
    release_confirmed: bool = False
    advance_path: str = ""           # adopt | continue_with_correction | not_advanced
    advance_gate_scope: str = ""     # full once a selected candidate is advanced
    advance_operator: str = ""
    advance_note: str = ""
    keep_before: tuple = ()
    keep_after: tuple = ()
    effective_catalog_ids: tuple = ()  # 编译时固定；本轮推进的解除仅在后轮生效
    catalog_snapshot: Mapping = field(default_factory=dict)
    catalog_version: str = ""
    feedback_source: dict | None = None  # 纠偏反馈来源（轮次/候选/失败条款/失效条款）


def build_evaluation_catalog(task: Task) -> dict[str, Clause]:
    """独立、完整的任务判据目录：H + K + 全部关系的全部检查 + 全部目标条款。

    策略无关。任务级成败判定一律按此目录（经任务级解除事件调整适用性、
    含运行中显式补充条款）计算；未激活但实际受损的关系不会漏出分母。
    """
    catalog: dict[str, Clause] = {}
    for clause in (*task.fixed, *task.keep, *(c for r in task.relations for c in r.checks), *task.targets.values()):
        if clause.id in catalog and catalog[clause.id] != clause:
            raise ValueError(f"Conflicting clause identifier in catalog: {clause.id}")
        catalog[clause.id] = clause
    return catalog


class WorkflowError(ValueError):
    pass


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text_upper(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest().upper()


def _clean_observation(value):
    if isinstance(value, Mapping):
        return {str(k): _clean_observation(v) for k, v in value.items()}
    return Status(value).value


def _status_of(supplied, clause: Clause) -> Status:
    if supplied is None:
        return Status.UNKNOWN
    if isinstance(supplied, Mapping):
        return aggregate_status(supplied.get(item, Status.UNKNOWN) for item in clause.criterion.requirements)
    return Status(supplied)


def _as_core_decision(decision: DecisionRecord) -> Decision:
    return Decision(
        outcome=decision.outcome,
        failed=decision.failed,
        unknown=decision.unknown,
        checked={cid: Status(v) for cid, v in decision.checked.items()},
        requirement_signature=decision.requirement_signature,
    )


def _signature_dump(signature: tuple) -> list:
    """完整保留判断签名语义：[条款id, 文本, 比较基准, [子要求...]]。"""
    return [[cid, text, basis, list(reqs)] for cid, text, basis, reqs in signature]


def _catalog_payload(catalog: Mapping) -> dict:
    return {cid: {"text": c.text, "basis": c.criterion.reference_basis,
                  "requirements": list(c.criterion.requirements)}
            for cid, c in sorted(catalog.items())}


def _catalog_version(payload: Mapping) -> str:
    return _sha256_text_upper(json.dumps(dict(payload), ensure_ascii=False, sort_keys=True))


class WorkflowSession:
    """One task trajectory under one strategy, with append-only records."""

    def __init__(
        self,
        task: Task,
        *,
        task_label: str,
        strategy: Strategy,
        base_image: AssetIdentity,
        comparison_basis: AssetIdentity,
        budget_rounds: int,
        evidence_class: str = "logical_test",  # logical_test | real_run
        task_package_meta: dict | None = None,  # 冻结任务包身份（路径/哈希/冻结信息）
    ) -> None:
        validate_task(task)
        if evidence_class not in ("logical_test", "real_run"):
            raise WorkflowError("evidence_class must be logical_test or real_run")
        if budget_rounds < 1:
            raise WorkflowError("budget_rounds must be >= 1")
        self.task = task
        self.initial_task = task
        self.task_label = task_label
        self.strategy = strategy
        self.base_image = base_image
        self.comparison_basis = comparison_basis
        self.budget_rounds = budget_rounds
        self.evidence_class = evidence_class
        self.task_package_meta = task_package_meta
        self.evaluation_catalog = build_evaluation_catalog(task)
        self.rounds: list[RoundRecord] = []
        self.stopped: dict | None = None
        self._candidate_seq = 0
        self._failure_seq = 0
        self._inspection_seq = 0
        self._compile_seq = 0  # 会话级单调计数：同轮重编译也会推进，用于陈旧判断检测
        self._released_clause_ids: set[str] = set()  # 任务级解除：对所有策略生效
        self._catalog_version_events: list[dict] = []  # D：同ID判据版本变更留痕
        self._wording_refinements: list[dict] = []     # D：措辞细化（判据不变）留痕
        self.created_at = datetime.now(TZ).isoformat(timespec="seconds")

    # ------------------------------------------------------------------ rounds
    def compile_round(
        self,
        writable,
        edits: Mapping | None = None,
        *,
        editing_reference: AssetIdentity | None = None,
        export_root: Path | str | None = None,
        feedback: Decision | None = None,
        feedback_source: dict | None = None,
        criterion_version_change: bool = False,
    ) -> RoundRecord:
        """编译本轮提示并可选导出生成输入包。策略决定提示组织方式与关系激活。

        edits中与判据目录同ID的条款：判据（criterion）不变仅措辞变→允许并留痕；
        判据变更→默认拒绝，须显式criterion_version_change=True并留版本事件（D）。
        feedback为外部选定的失败判定，经核心feedback通道进入纠偏重点（G）。
        """
        if self.stopped is not None:
            raise WorkflowError("Session already stopped")
        if len(self.rounds) >= self.budget_rounds:
            raise WorkflowError("Round budget exhausted")
        writable = frozenset(writable)
        edits = dict(edits or {})
        # 暂存所有变更；范围/核心编译/导出失败时不提交会话状态。
        catalog = dict(self.evaluation_catalog)
        released_ids = set(self._released_clause_ids)
        version_events = list(self._catalog_version_events)
        refinements = list(self._wording_refinements)
        # D：同ID条款的语义变更检查（措辞细化 vs 评价目标变更）
        for key, clause in edits.items():
            old = catalog.get(clause.id)
            if old is None:
                continue
            if clause.criterion != old.criterion:
                if not criterion_version_change:
                    raise WorkflowError(
                        f"Clause {clause.id} changes criterion; judgment criteria are frozen — "
                        "apply the explicit criterion_version_change protocol for all strategies of this task")
                version_events.append({
                    "clause_id": clause.id, "round_index": len(self.rounds) + 1,
                    "old_requirements": list(old.criterion.requirements), "old_basis": old.criterion.reference_basis,
                    "new_requirements": list(clause.criterion.requirements), "new_basis": clause.criterion.reference_basis,
                    "at": datetime.now(TZ).isoformat(timespec="seconds"),
                    "note": "判据版本变更：同任务所有策略会话须应用同一变更并记录",
                })
                released_ids.discard(clause.id)  # 新判据视为新要求，恢复适用
            elif clause.text != old.text:
                refinements.append({
                    "clause_id": clause.id, "round_index": len(self.rounds) + 1,
                    "note": "措辞细化：比较基准与子要求未变",
                })
            catalog[clause.id] = clause
        use_relations = self.strategy in (Strategy.RELATION_CONSTRAINED, Strategy.FULL_CHECKLIST)
        base_task = self.task
        compiled = compile_revision(base_task, writable, edits, use_relations=use_relations,
                                    feedback=feedback)
        prompt = compiled.prompt
        if self.strategy == Strategy.RELATION_CONSTRAINED:
            # 完整保持清单：在相同材料上逐条追加全部关系检查，获得同等关系知识。
            # 追加条款同时进入 checks 与提示文本，使该策略的内部资格口径覆盖其提示全部要求。
            checklist_additions = tuple(
                c for r in base_task.relations for c in r.checks if c.id not in compiled.requirements
            )
            if checklist_additions:
                prompt = compiled.prompt + "\n逐项保持清单：" + "".join(c.text for c in checklist_additions)
                compiled = replace(compiled, checks=(*compiled.checks, *checklist_additions), prompt=prompt)
        previous = self.rounds[-1] if self.rounds else None
        prompt_before = previous.compiled.prompt if previous else ""
        diff_text = "".join(unified_diff(
            prompt_before.splitlines(True), prompt.splitlines(True),
            fromfile=f"round-{previous.index:02d}-prompt" if previous else "(空)",
            tofile=f"round-{len(self.rounds) + 1:02d}-prompt",
        ))
        editing_reference = editing_reference or self._default_editing_reference(previous)
        # 新目标ID也保留在任务目录中，避免后轮丢失已引入的检查。
        for clause in compiled.targets.values():
            catalog.setdefault(clause.id, clause)
        effective = {cid: c for cid, c in catalog.items() if cid not in released_ids}
        for cid, clause in compiled.requirements.items():
            if cid not in released_ids:
                effective.setdefault(cid, clause)
        catalog_snapshot = MappingProxyType(effective)
        record = RoundRecord(
            index=len(self.rounds) + 1,
            writable=tuple(sorted(writable)),
            edits={f"{k[0]}.{k[1]}": v.id for k, v in edits.items()},
            compile_seq=self._compile_seq + 1,
            compiled=compiled,
            prompt_before=prompt_before,
            prompt_diff=diff_text,
            active_relations=compiled.active_relations,
            editing_reference=editing_reference,
            request_dir=None,
            started_at=datetime.now(TZ).isoformat(timespec="seconds"),
            catalog_snapshot=catalog_snapshot,
            catalog_version=_catalog_version(_catalog_payload(catalog_snapshot)),
            effective_catalog_ids=tuple(sorted(catalog_snapshot)),
        )
        if feedback is not None:
            dropped = [cid for cid in feedback.failed if cid not in compiled.requirements]
            record.feedback_source = {
                **(feedback_source or {}),
                "failed_clause_ids": list(feedback.failed),
                "dropped_stale_clause_ids": dropped,  # 目标更新后不再适用的反馈，显式留痕
            }
        if export_root is not None:
            record.request_dir = self._export_request(record, prompt, Path(export_root))
        self.evaluation_catalog = catalog
        self._released_clause_ids = released_ids
        self._catalog_version_events = version_events
        self._wording_refinements = refinements
        self._compile_seq = record.compile_seq
        self.rounds.append(record)
        return record

    def _default_editing_reference(self, previous: RoundRecord | None) -> AssetIdentity:
        """首轮用任务母图；后续轮默认沿用上一轮设计者选中的候选（换图须显式声明）。"""
        if previous is not None and previous.selection is not None and previous.selection["candidate_id"] is not None:
            for candidate in previous.candidates:
                if candidate.candidate_id == previous.selection["candidate_id"]:
                    return AssetIdentity("editing_reference(上轮选中候选)", candidate.file_path, candidate.sha256)
        return self.base_image

    def _export_request(self, record: RoundRecord, prompt: str, export_root: Path) -> str:
        """导出真实生成输入包：提示文本 + 提交清单（资产身份与哈希、服务元数据占位）。"""
        request_dir = export_root / f"rounds/round-{record.index:02d}" / "generation-request"
        request_dir.mkdir(parents=True, exist_ok=True)
        (request_dir / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
        manifest = {
            "exported_at": datetime.now(TZ).isoformat(timespec="seconds"),
            "task": self.task_label,
            "strategy": self.strategy.value,
            "round": record.index,
            "compile_seq": record.compile_seq,
            "catalog_version": record.catalog_version,
            "evidence_class": self.evidence_class,
            "editing_reference": {"role": record.editing_reference.role, "path": record.editing_reference.path, "sha256": record.editing_reference.sha256},
            "comparison_basis": {"role": self.comparison_basis.role, "path": self.comparison_basis.path, "sha256": self.comparison_basis.sha256},
            "service_meta_template": {
                "service_name": "未提供", "model_version": "未提供", "seed": "未提供",
                "mask_or_region": "未提供", "parameters": "未提供",
                "note": "外部执行后回填实际值；服务未提供的字段保持“未提供”，不得补造",
            },
            "prompt_sha256": _sha256_text_upper(prompt),
        }
        (request_dir / "request-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return str(request_dir)

    # ------------------------------------------------------------- candidates
    def register_service_failure(self, round_index: int, kind: str, detail: str) -> ServiceFailure:
        """登记服务失败（空返回/拒绝/损坏/中止/预算耗尽）。Append-only，不覆盖原始失败。"""
        record = self._round(round_index)
        if kind not in FAILURE_KINDS:
            raise WorkflowError(f"Unknown failure kind: {kind}")
        self._failure_seq += 1
        failure = ServiceFailure(f"F{self._failure_seq:03d}", kind, detail, datetime.now(TZ).isoformat(timespec="seconds"))
        record.service_failures.append(failure)
        record.status = "failed_generation"
        return failure

    def register_candidate(self, round_index: int, file_path: str, *, service_meta: dict | None = None) -> Candidate:
        """登记实际候选文件并计算哈希；候选身份在本会话内唯一且不复用。"""
        record = self._round(round_index)
        path = Path(file_path)
        if not path.is_file():
            raise WorkflowError(f"Candidate file not found: {file_path}")
        data = path.read_bytes()
        self._candidate_seq += 1
        candidate = Candidate(
            candidate_id=f"C{self._candidate_seq:03d}",
            round_index=round_index,
            file_path=str(path),
            sha256=_sha256_bytes(data).upper(),
            registered_at=datetime.now(TZ).isoformat(timespec="seconds"),
            service_meta=service_meta or {},
        )
        record.candidates.append(candidate)
        record.status = "candidates_registered"
        return candidate

    # ------------------------------------------------------------- inspection
    def record_inspection(self, round_index: int, candidate_id: str, observations: Mapping, *, inspector: str, evidence_notes: str = "") -> InspectionRecord:
        """录入外部核查。程序不读图；观察值来源必须标注；未知条款拒绝录入。"""
        record = self._round(round_index)
        self._candidate(record, candidate_id)
        allowed = self._effective_catalog(record)
        cleaned = {}
        for cid, value in observations.items():
            if cid not in allowed:
                raise WorkflowError(f"Inspection references unknown clause: {cid}")
            cleaned[cid] = _clean_observation(value)
        self._inspection_seq += 1
        inspection = InspectionRecord(round_index, candidate_id, cleaned, inspector, evidence_notes, datetime.now(TZ).isoformat(timespec="seconds"), seq=self._inspection_seq)
        record.inspections.append(inspection)
        record.status = "inspected"
        return inspection

    def _effective_catalog(self, record: RoundRecord) -> dict[str, Clause]:
        """返回本轮编译时冻结的完整判据，不读取后轮的解除或版本变更。"""
        return dict(record.catalog_snapshot)

    # --------------------------------------------------------------- decision
    def evaluate(self, round_index: int, candidate_id: str, *, scope: str = "activated") -> DecisionRecord:
        """资格判断。scope=activated 用本轮激活要求（方法内部资格）；scope=full 用
        有效判据目录（任务级口径，所有策略一致）。缺失观察保持 UNKNOWN。

        判断绑定核查版本（inspection_seq）：之后新增核查会使该判断过期，
        advance会用最新核查强制重判（A）。
        """
        if scope not in ("activated", "full"):
            raise WorkflowError("scope must be activated or full")
        record = self._round(round_index)
        candidate = self._candidate(record, candidate_id)
        inspection = self._latest_inspection(record, candidate_id)
        observations = dict(inspection.observations) if inspection else {}
        if scope == "activated":
            decision = assess(record.compiled, observations)
            checked = dict(decision.checked)
            outcome = decision.outcome
            signature = decision.requirement_signature
            extra = tuple(cid for cid in record.compiled.requirements if cid not in self.evaluation_catalog)
        else:
            catalog = self._effective_catalog(record)
            checked = {cid: _status_of(observations.get(cid), clause) for cid, clause in catalog.items()}
            overall = aggregate_status(checked.values())
            outcome = {"fail": "reject", "unknown": "pending", "pass": "accept"}[overall.value]
            signature = tuple((cid, clause.text, clause.criterion.reference_basis, clause.criterion.requirements) for cid, clause in catalog.items())
            extra = tuple(cid for cid in catalog if cid not in self.evaluation_catalog)
        existing = record.decisions.get((candidate_id, scope))
        if existing is not None:
            if existing.compile_seq != record.compile_seq:
                raise WorkflowError("Stale decision: prompt was recompiled after this candidate was evaluated")
            record.decision_history.append(existing)  # 被覆盖的旧判断留痕（A）
        decision_record = DecisionRecord(
            round_index=round_index,
            candidate_id=candidate_id,
            candidate_sha256=candidate.sha256,
            compile_seq=record.compile_seq,
            inspection_seq=inspection.seq if inspection else 0,
            scope=scope,
            outcome=outcome,
            failed=tuple(cid for cid, v in checked.items() if v is Status.FAIL),
            unknown=tuple(cid for cid, v in checked.items() if v is Status.UNKNOWN),
            checked={cid: v.value for cid, v in checked.items()},
            requirement_signature=signature,
            extra_clauses=extra,
            decided_at=datetime.now(TZ).isoformat(timespec="seconds"),
            catalog_version=record.catalog_version,
        )
        record.decisions[(candidate_id, scope)] = decision_record
        record.status = "decided"
        return decision_record

    # ------------------------------------------------------- selection / next
    def record_selection(self, round_index: int, candidate_id: str | None, *, selector: str, note: str = "") -> dict:
        """设计者选择（与资格判断分开；选择不等于确认进K）。"""
        record = self._round(round_index)
        if candidate_id is not None:
            self._candidate(record, candidate_id)
        record.selection = {"candidate_id": candidate_id, "selector": selector, "note": note, "at": datetime.now(TZ).isoformat(timespec="seconds")}
        record.status = "selected"
        return record.selection

    def advance(
        self,
        round_index: int,
        *,
        confirmed: frozenset = frozenset(),
        released: frozenset = frozenset(),
        release_confirmed: bool = False,
        continue_with_correction: bool = False,
        operator: str = "",
        note: str = "",
    ) -> None:
        """转移任务状态到下一轮；预算耗尽则停止。

        A：按最新核查刷新活动与完整判断，采用/确认必须完整通过；活动判断仅供核心确认签名校验。
        B：默认推进仅接受完整重判合格的候选；不合格候选须显式continue_with_correction
           （纠偏路径，不得确认，状态单独标记）。
        C：released为任务级解除事件（对所有策略生效，固定条件不可解除）；
           confirmed重新适用的条款从解除集合恢复。
        E：所有策略保留完整描述历史M（compiled.targets）。
        """
        record = self._round(round_index)
        if self.stopped is not None:
            raise WorkflowError("Session already stopped")
        if record is not self.rounds[-1] or record.advance_path:
            raise WorkflowError("Only the current, unadvanced round may advance")
        if record.selection is None:
            raise WorkflowError("Advance requires an explicit designer selection first")
        selected_id = record.selection["candidate_id"]
        keep_before = tuple(c.id for c in self.task.keep)

        if selected_id is None:
            if not continue_with_correction:
                raise WorkflowError("No candidate was selected; use continue_with_correction to record an explicit correction continuation")
            fresh_outcome = "no_candidate"
        else:
            # A：用最新核查强制重判，不信任任何旧判断
            fresh = self.evaluate(round_index, selected_id, scope="activated")
            full_fresh = self.evaluate(round_index, selected_id, scope="full")
            fresh_outcome = full_fresh.outcome

        if fresh_outcome == "accept":
            if self.strategy != Strategy.RELATION_CONSTRAINED and confirmed:
                raise WorkflowError("Only the relation-constrained strategy maintains confirmation state")
            advance_path = "adopt"
        elif continue_with_correction:
            if confirmed:
                raise WorkflowError("An unqualified or unselected candidate cannot confirm preservation conditions")
            advance_path = "continue_with_correction"
        else:
            raise WorkflowError(
                f"Selected candidate is not eligible for adoption (latest re-evaluation: {fresh_outcome}); "
                "use continue_with_correction for an explicit correction continuation")

        if self.strategy == Strategy.RELATION_CONSTRAINED:
            if advance_path == "adopt":
                try:
                    # 空next_writable为文档化合法调用：仅执行确认/解除的状态转移。
                    prepared = prepare_next_round(
                        self.task,
                        record.compiled,
                        _as_core_decision(fresh),
                        next_writable=frozenset(),
                        confirmed=confirmed,
                        designer_selected=True,
                        released=released,
                        release_confirmed=release_confirmed,
                    )
                except ValueError as error:
                    raise WorkflowError(str(error)) from error
                next_task = prepared.task  # E：targets即compiled.targets；K经B/R处理
            else:
                # 纠偏路径：M保留，K经任务级解除处理，不做确认
                new_keep = self.task.keep
                if released:
                    if not release_confirmed:
                        raise WorkflowError("Preservation release requires an explicit task-level decision")
                    new_keep = release_history(replace(self.task, targets=dict(record.compiled.targets)), frozenset(released), explicitly_confirmed=True)
                next_task = replace(self.task, targets=dict(record.compiled.targets), keep=new_keep)
        else:
            # 非关系约束策略：不自动组织确认；任务级解除同等适用；M保留（E）
            if confirmed:
                raise WorkflowError("Only the relation-constrained strategy maintains confirmation state")
            new_keep = self.task.keep
            if released:
                if not release_confirmed:
                    raise WorkflowError("Preservation release requires an explicit task-level decision")
                new_keep = release_history(replace(self.task, targets=dict(record.compiled.targets)), frozenset(released), explicitly_confirmed=True)
            next_task = replace(self.task, targets=dict(record.compiled.targets), keep=new_keep)

        # 确认/解除全部校验通过后，才提交任务与状态轨迹。
        self.task = next_task
        self._released_clause_ids.difference_update(confirmed)
        for cid in released:  # C：任务级解除记录（fixed已在release_history拦截）
            self._released_clause_ids.add(cid)
        record.keep_before = keep_before
        record.advance_operator = operator
        record.advance_note = note
        record.confirmed = tuple(sorted(confirmed))
        record.released = tuple(sorted(released))
        record.release_confirmed = release_confirmed
        record.advance_path = advance_path
        record.advance_gate_scope = "full" if selected_id is not None else "no_candidate"
        record.keep_after = tuple(c.id for c in self.task.keep)
        record.status = "advanced" if record.advance_path == "adopt" else "advanced_with_correction"
        if len(self.rounds) >= self.budget_rounds:
            self.stop("budget_exhausted", note="达到轮次预算上限")

    def stop(self, reason: str, *, note: str = "") -> None:
        """终止会话并记录原因与真实耗时。"""
        if self.stopped is not None:
            raise WorkflowError("Session already stopped")
        if reason not in STOP_REASONS:
            raise WorkflowError(f"Unknown stop reason: {reason}")
        last = self.rounds[-1] if self.rounds else None
        if last is not None:
            last.elapsed_seconds = round(time.time() - datetime.fromisoformat(last.started_at).timestamp(), 3)
        self.stopped = {"reason": reason, "note": note, "at": datetime.now(TZ).isoformat(timespec="seconds")}

    # ------------------------------------------------------------- categories
    def clause_categories(self) -> dict[str, str]:
        """判据目录条款的类别归属（target/preservation/relation/fixed）。"""
        cats: dict[str, str] = {}
        for c in self.initial_task.fixed:
            cats[c.id] = "fixed"
        for c in self.initial_task.keep:
            cats[c.id] = "preservation"
        for r in self.initial_task.relations:
            for c in r.checks:
                cats[c.id] = "relation"
        for c in self.initial_task.targets.values():
            cats[c.id] = "target"
        return cats

    # ----------------------------------------------------------------- export
    def export_record(self, export_path: Path | str) -> Path:
        """导出完整轨迹：身份、逐轮状态变更、提示与差分、候选哈希、核查、判断、选择。"""
        cats = self.clause_categories()
        payload = {
            "exported_at": datetime.now(TZ).isoformat(timespec="seconds"),
            "evidence_class": self.evidence_class,
            "evidence_note": (
                "逻辑测试：所有观察值为显式测试真值，不是图像判断；候选文件为测试输入"
                if self.evidence_class == "logical_test"
                else "真实执行记录：观察值来自外部核查，执行者在各条目标注"
            ),
            "task_label": self.task_label,
            "strategy": self.strategy.value,
            "strategy_note": STRATEGY_NOTES[self.strategy],
            "rule_version": RULE_VERSION,
            "protocol_version": PROTOCOL_VERSION,
            "budget_rounds": self.budget_rounds,
            "task_package": self.task_package_meta,  # 冻结任务包身份（路径/哈希/冻结信息）
            "base_image": {"role": self.base_image.role, "path": self.base_image.path, "sha256": self.base_image.sha256},
            "comparison_basis": {"role": self.comparison_basis.role, "path": self.comparison_basis.path, "sha256": self.comparison_basis.sha256},
            "evaluation_catalog": {
                cid: {"text": c.text, "requirements": list(c.criterion.requirements), "basis": c.criterion.reference_basis,
                      "category": cats.get(cid, "added_during_run")}
                for cid, c in self.evaluation_catalog.items()
            },
            "evaluation_catalog_scope": "策略无关的完整任务判据；任务级成败一律按有效目录（冻结目录−任务级解除+运行中显式补充）计算",
            "released_clause_ids": sorted(self._released_clause_ids),
            "catalog_version_events": self._catalog_version_events,
            "wording_refinements": self._wording_refinements,
            "rounds": [self._round_payload(r) for r in self.rounds],
            "final_endpoint": {
                "round": self.rounds[-1].index if self.rounds else None,
                "candidate_id": (self.rounds[-1].selection or {}).get("candidate_id") if self.rounds else None,
                "policy": "最终已编译轮次的显式选择；无选择不沿用早轮候选",
            },
            "final_keep": [c.id for c in self.task.keep],
            "stopped": self.stopped,
        }
        export_path = Path(export_path)
        export_path.parent.mkdir(parents=True, exist_ok=True)
        export_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        return export_path

    def _round_payload(self, r: RoundRecord) -> dict:
        return {
            "round": r.index,
            "compile_seq": r.compile_seq,
            "catalog_version": r.catalog_version,
            "catalog_snapshot": _catalog_payload(r.catalog_snapshot),
            "status": r.status,
            "writable": [list(k) for k in r.writable],
            "edits": r.edits,
            "active_relations": list(r.active_relations),
            "editing_reference": {"role": r.editing_reference.role, "path": r.editing_reference.path, "sha256": r.editing_reference.sha256},
            "request_dir": r.request_dir,
            "prompt_before": r.prompt_before,
            "prompt_after": r.compiled.prompt,
            "prompt_diff": r.prompt_diff,
            "feedback_source": r.feedback_source,
            "candidates": [
                {"candidate_id": c.candidate_id, "file": c.file_path, "sha256": c.sha256, "registered_at": c.registered_at, "service_meta": c.service_meta}
                for c in r.candidates
            ],
            "service_failures": [vars(f) for f in r.service_failures],
            "inspections": [vars(i) for i in r.inspections],
            "decisions": {
                f"{cid}[{scope}]": {
                    **vars(d),
                    "failed": list(d.failed), "unknown": list(d.unknown), "extra_clauses": list(d.extra_clauses),
                    "requirement_signature_full": _signature_dump(d.requirement_signature) if d.requirement_signature else None,
                }
                for (cid, scope), d in r.decisions.items()
            },
            "decision_history": [
                {**vars(d), "requirement_signature_full": _signature_dump(d.requirement_signature)}
                for d in r.decision_history
            ],
            "selection": r.selection,
            "confirmed": list(r.confirmed),          # F：逐轮状态变更轨迹
            "released": list(r.released),
            "release_confirmed": r.release_confirmed,
            "advance_path": r.advance_path,
            "advance_gate_scope": r.advance_gate_scope,
            "advance_operator": r.advance_operator,
            "advance_note": r.advance_note,
            "keep_before": list(r.keep_before),
            "keep_after": list(r.keep_after),
            "effective_catalog_ids": list(r.effective_catalog_ids),
            "started_at": r.started_at,
            "elapsed_seconds": r.elapsed_seconds,
        }

    # ------------------------------------------------------------------ utils
    def _round(self, round_index: int) -> RoundRecord:
        for record in self.rounds:
            if record.index == round_index:
                return record
        raise WorkflowError(f"No such round: {round_index}")

    @staticmethod
    def _candidate(record: RoundRecord, candidate_id: str) -> Candidate:
        for candidate in record.candidates:
            if candidate.candidate_id == candidate_id:
                return candidate
        raise WorkflowError(f"No such candidate in round {record.index}: {candidate_id}")

    @staticmethod
    def _latest_inspection(record: RoundRecord, candidate_id: str) -> InspectionRecord | None:
        found = None
        for inspection in record.inspections:
            if inspection.candidate_id == candidate_id:
                found = inspection
        return found


# --------------------------------------------------------------- task packages

def load_task_package(path: Path | str, *, source_root: Path | str | None = None, verify_archive_sources: bool = True) -> tuple[Task, dict]:
    """载入生成前冻结的任务包JSON并构建Task（新任务进入流程的通道）。

    条款来源分两类，分开溯源、不虚构历史原文：
    - archive：条款文本必须是归档文件中的连续原句；verify时在source_root下定位核验；
    - new_instruction：本任务包起草的新人工指令；Source身份为任务包内地址，
      不声称对应任何历史文件。

    返回 (Task, 任务包spec)。spec中的冻结信息（frozen_at/frozen_by/version）原样保留。
    """
    path = Path(path)
    spec = json.loads(path.read_text(encoding="utf-8-sig"))
    if spec.get("schema") != TASK_PACKAGE_SCHEMA:
        raise WorkflowError(f"Task package schema must be {TASK_PACKAGE_SCHEMA}: {path}")
    freeze = spec.get("freeze") or {}
    if not freeze.get("frozen_at") or not freeze.get("frozen_by"):
        raise WorkflowError("Task package must record freeze.frozen_at and freeze.frozen_by (判据须在生成前冻结)")
    pkg_id = spec.get("task_label") or path.stem

    def _build_clause(entry: dict) -> Clause:
        cid = entry.get("id") or ""
        text = entry.get("text") or ""
        if not cid or not text:
            raise WorkflowError(f"Clause requires id and text: {entry!r}")
        keys = frozenset((k[0], k[1]) for k in entry.get("keys", []))
        src = entry.get("source") or {}
        stype = src.get("type")
        criterion = entry.get("criterion") or {}
        basis = criterion.get("reference_basis") or ""
        requirements = tuple(criterion.get("requirements") or ())
        if not basis or not requirements:
            raise WorkflowError(f"Clause {cid}: criterion.reference_basis and requirements are required")
        if stype == "archive":
            rel = src.get("path") or ""
            if not rel:
                raise WorkflowError(f"Clause {cid}: archive source requires path")
            clause = Clause(cid, text, keys, Source(rel, text), Criterion(basis, requirements))
            if verify_archive_sources:
                root = Path(source_root) if source_root else _RUNTIME_CODE.parent.parent
                clause.source.locate(root)
            return clause
        if stype == "new_instruction":
            if src.get("quote") and src["quote"] != text:
                raise WorkflowError(f"Clause {cid}: new_instruction quote must equal text")
            pseudo = f"task-package:{pkg_id}#clauses/{cid}"
            return Clause(cid, text, keys, Source(pseudo, text), Criterion(basis, requirements))
        raise WorkflowError(f"Clause {cid}: source.type must be archive or new_instruction")

    clauses = {cid: _build_clause(e) for cid, e in (spec.get("clauses") or {}).items()}
    if not clauses:
        raise WorkflowError("Task package has no clauses")

    def _refs(ids, what):
        out = []
        for cid in ids:
            if cid not in clauses:
                raise WorkflowError(f"Unknown clause reference in {what}: {cid}")
            out.append(clauses[cid])
        return out

    def _key(k):
        # JSON对象键为"obj.attr"字符串；条款keys/dependencies可保留["obj","attr"]形式
        if isinstance(k, str):
            parts = k.split(".", 1)
            if len(parts) != 2 or not all(parts):
                raise WorkflowError(f"Malformed attribute key: {k!r}")
            return parts[0], parts[1]
        if isinstance(k, (list, tuple)) and len(k) == 2:
            return k[0], k[1]
        raise WorkflowError(f"Malformed attribute key: {k!r}")

    targets = {_key(k): clauses[cid] for k, cid in (spec.get("targets") or {}).items()}
    fixed = _refs(spec.get("fixed") or [], "fixed")
    keep = _refs(spec.get("keep") or [], "keep")
    relations = []
    for r in spec.get("relations") or []:
        deps = frozenset(_key(k) for k in r.get("dependencies") or [])
        checks = _refs(r.get("checks") or [], f"relation {r.get('id')}")
        kind = r.get("kind")
        if kind not in _ALLOWED_KINDS:
            raise WorkflowError(f"Relation {r.get('id')}: kind not allowed: {kind}")
        relations.append(Relation(r["id"], r["subject"], kind, r["object"], deps, tuple(checks)))
    nodes = {obj: frozenset(attrs) for obj, attrs in (spec.get("nodes") or {}).items()}
    context = _refs(spec.get("context") or [], "context")
    task = Task(nodes, targets, tuple(fixed), tuple(keep), tuple(relations), tuple(context))
    validate_task(task)
    spec["_resolved_clause_ids"] = sorted(clauses)
    spec["_source_package"] = path.name
    return task, spec


# --------------------------------------------------------------- summarization

def _full_decision_validity(rnd: dict, decision: dict | None, *, require_latest: bool = True) -> str:
    """离线复核判断的候选、编译、核查与判据绑定；旧记录不补造缺失版本。"""
    if decision is None:
        return "no_full_decision"
    cid = decision.get("candidate_id")
    candidate = next((c for c in rnd.get("candidates", []) if c.get("candidate_id") == cid), None)
    if candidate is None or decision.get("candidate_sha256") != candidate.get("sha256"):
        return "invalid_candidate_binding"
    if (decision.get("round_index") != rnd.get("round") or decision.get("scope") != "full"
            or decision.get("compile_seq") != rnd.get("compile_seq")):
        return "invalid_compile_binding"
    inspections = [i for i in rnd.get("inspections", []) if i.get("candidate_id") == cid]
    latest = inspections[-1] if inspections else {}
    if require_latest and decision.get("inspection_seq") != latest.get("seq", 0):
        return "stale_inspection"
    if not require_latest:
        latest = next((i for i in inspections if i.get("seq") == decision.get("inspection_seq")), {})
        if decision.get("inspection_seq") != latest.get("seq", 0):
            return "invalid_inspection_binding"
    snapshot = rnd.get("catalog_snapshot")
    version = rnd.get("catalog_version")
    if (not snapshot or not version or version != _catalog_version(snapshot)
            or decision.get("catalog_version") != version):
        return "invalid_catalog_binding"
    expected_signature = [[key, info["text"], info["basis"], info["requirements"]]
                          for key, info in snapshot.items()]
    actual_signature = decision.get("requirement_signature_full") or []
    if sorted(actual_signature) != sorted(expected_signature):
        return "invalid_requirement_signature"
    observations = latest.get("observations") or {}
    expected_checked = {}
    try:
        for key, info in snapshot.items():
            value = observations.get(key)
            if value is None:
                status = Status.UNKNOWN
            elif isinstance(value, Mapping):
                status = aggregate_status(value.get(req, Status.UNKNOWN) for req in info["requirements"])
            else:
                status = Status(value)
            expected_checked[key] = status.value
        overall = aggregate_status(Status(v) for v in expected_checked.values()).value
    except (ValueError, TypeError):
        return "invalid_observation"
    expected_outcome = {"pass": "accept", "fail": "reject", "unknown": "pending"}[overall]
    if decision.get("checked") != expected_checked or decision.get("outcome") != expected_outcome:
        return "invalid_check_result"
    return "valid"


def summarize_records(record_paths, *, evidence_scope: str = "strict", fallback_budget: int | None = None) -> dict:
    """把多个record.json汇总为任务级结果表（任务为统计单位，任务×策略配对）。

    H：默认strict——全部记录必须同一evidence_class，否则拒绝（正式结果用
    evidence_scope="real_run"显式过滤；逻辑汇总用"logical_test"，单独标注）。
    成功口径：同等预算内最终被设计者选中且full口径全部通过的候选。
    未成功任务保留在分母；UNKNOWN不计PASS；未被选中记not_selected。
    """
    all_rows = []
    for rp in record_paths:
        data = json.loads(Path(rp).read_text(encoding="utf-8"))
        cats = {}
        for cid, info in (data.get("evaluation_catalog") or {}).items():
            cats[cid] = info.get("category") or "uncategorized"
        rounds = data.get("rounds") or []
        final_round = rounds[-1] if rounds else {}
        selected_id = (final_round.get("selection") or {}).get("candidate_id")
        endpoint = data.get("final_endpoint") or {}
        endpoint_valid = (bool(final_round) and endpoint.get("round") == final_round.get("round")
                          and endpoint.get("candidate_id") == selected_id)
        final_decisions = final_round.get("decisions") or {}
        final_full = final_decisions.get(f"{selected_id}[full]") if selected_id else None
        final_full_selected = bool(selected_id)
        # 未选择时，仅保留最终轮最近full判断的分类诊断，不借此认定成功。
        if not selected_id:
            final_full = next((d for k, d in reversed(list(final_decisions.items())) if k.endswith("[full]")), None)
        validity = _full_decision_validity(final_round, final_full)
        generations = 0
        failures = 0
        rounds_used = len(data.get("rounds") or [])
        ever_accepted_full = False
        for rnd in data.get("rounds") or []:
            generations += len(rnd.get("candidates") or [])
            failures += len(rnd.get("service_failures") or [])
            historical = [*(rnd.get("decisions") or {}).values(), *(rnd.get("decision_history") or [])]
            for dec in historical:
                if (dec.get("scope") == "full" and dec.get("outcome") == "accept"
                        and _full_decision_validity(rnd, dec, require_latest=False) == "valid"):
                    ever_accepted_full = True
        checked = ((final_full or {}).get("checked") or {}) if validity == "valid" else {}
        by_cat: dict[str, dict[str, int]] = {}
        for cid, status in checked.items():
            cat = cats.get(cid, "uncategorized")
            bucket = by_cat.setdefault(cat, {"pass": 0, "fail": 0, "unknown": 0})
            bucket[status] = bucket.get(status, 0) + 1
        unknown_total = sum(b.get("unknown", 0) for b in by_cat.values())
        budget = data.get("budget_rounds", fallback_budget)
        within_budget = isinstance(budget, int) and 0 < rounds_used <= budget
        task_success = (validity == "valid" and endpoint_valid and final_full_selected
                        and final_full.get("outcome") == "accept" and within_budget and bool(data.get("stopped")))
        if not endpoint_valid:
            final_outcome = "invalid_endpoint"
        elif validity != "valid":
            final_outcome = validity
        elif final_full_selected:
            final_outcome = final_full.get("outcome")
        else:
            final_outcome = "not_selected"
        all_rows.append({
            "task": data.get("task_label"),
            "strategy": data.get("strategy"),
            "evidence_class": data.get("evidence_class"),
            "rounds_used": rounds_used,
            "budget": data.get("budget_rounds", fallback_budget),
            "generations": generations,
            "service_failures": failures,
            "stop_reason": (data.get("stopped") or {}).get("reason"),
            "task_success": task_success,
            "final_endpoint": endpoint,
            "final_decision_validity": validity,
            "within_budget": within_budget,
            "ever_accepted_full": ever_accepted_full,
            "final_full_outcome": final_outcome,
            "categories": by_cat,
            "unknown_total": unknown_total,
            "record": str(rp),
        })

    if evidence_scope == "strict":
        classes: dict[str, int] = {}
        for row in all_rows:
            classes[row["evidence_class"]] = classes.get(row["evidence_class"], 0) + 1
        if len(classes) > 1:
            raise WorkflowError(f"Mixed evidence classes in strict summary: {classes}; use evidence_scope='real_run' or 'logical_test' to separate")
        scope_used = next(iter(classes), "empty")
    elif evidence_scope in ("logical_test", "real_run"):
        all_rows = [r for r in all_rows if r["evidence_class"] == evidence_scope]
        scope_used = evidence_scope
        if not all_rows:
            raise WorkflowError(f"No records after evidence_scope filter: {evidence_scope}")
    else:
        raise WorkflowError(f"evidence_scope must be strict, logical_test or real_run: {evidence_scope}")

    n = len(all_rows)
    n_success = sum(1 for r in all_rows if r["task_success"])
    strategy_summary: dict[str, dict] = {}
    for strategy in sorted({r["strategy"] for r in all_rows}):
        srows = [r for r in all_rows if r["strategy"] == strategy]
        sc = sum(1 for r in srows if r["task_success"])
        strategy_summary[strategy] = {
            "n": len(srows), "n_success": sc,
            "success_rate": (sc / len(srows)) if srows else None,
            "generations": sum(r["generations"] for r in srows),
            "service_failures": sum(r["service_failures"] for r in srows),
        }
    unique_tasks = len({r["task"] for r in all_rows})
    summary = {
        "schema": "task-level-summary-v3",
        "evidence_scope": scope_used,
        "evidence_note": ("strict：全部记录同一证据身份" if evidence_scope == "strict"
                          else f"已按evidence_scope过滤：仅统计{evidence_scope}记录"),
        "pairing_note": "统计单位为任务；同一任务的策略轨迹构成配对观测，不得按记录数当作独立任务数；策略间比较须按任务配对处理",
        "n_records": n,
        "unique_tasks": unique_tasks,
        "n_success": n_success,
        "n_success_rate": (n_success / n) if n else None,
        "total_generations": sum(r["generations"] for r in all_rows),
        "total_service_failures": sum(r["service_failures"] for r in all_rows),
        "strategy_summary": strategy_summary,
        "rows": all_rows,
    }
    return summary
