"""Finite relation rules for source-grounded packaging prompt revision.

This module compiles researcher-annotated clauses. It does not parse images,
call an LLM, generate images, estimate preference, or assign image scores.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Iterable, Mapping


Key = tuple[str, str]


class Status(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Source:
    path: str
    quote: str

    def locate(self, root: Path) -> dict:
        text = (root / self.path).read_text(encoding="utf-8-sig")
        start = text.find(self.quote)
        if start < 0 or not self.quote:
            raise ValueError(f"Source quotation missing: {self.path}")
        return {"path": self.path, "start": start, "end": start + len(self.quote), "quote": self.quote}


@dataclass(frozen=True)
class Criterion:
    """Human-specified comparison basis and conjunctive subrequirements.

    No image measurement is made here. A scalar status supplied to assess is
    an externally aggregated judgement of all these subrequirements.
    """

    reference_basis: str
    requirements: tuple[str, ...]


@dataclass(frozen=True)
class Clause:
    id: str
    text: str
    keys: frozenset[Key]
    source: Source
    criterion: Criterion


@dataclass(frozen=True)
class Relation:
    id: str
    subject: str
    kind: str
    object: str
    dependencies: frozenset[Key]
    checks: tuple[Clause, ...]


@dataclass(frozen=True)
class Task:
    """targets stores the full description mapping M, including inactive entries."""
    nodes: Mapping[str, frozenset[str]]
    targets: Mapping[Key, Clause]
    fixed: tuple[Clause, ...]
    keep: tuple[Clause, ...]
    relations: tuple[Relation, ...]
    context: tuple[Clause, ...] = ()


@dataclass(frozen=True)
class Compiled:
    """targets is full M after editing; active_targets is the current Q mapping."""

    targets: Mapping[Key, Clause]
    active_targets: Mapping[Key, Clause]
    checks: tuple[Clause, ...]
    prompt: str
    active_relations: tuple[str, ...]
    protected: tuple[Clause, ...]

    @property
    def target_checks(self) -> tuple[Clause, ...]:
        """Q: active clauses already carry the human-specified basis and criteria."""
        return tuple(self.active_targets.values())

    @property
    def requirements(self) -> dict[str, Clause]:
        return {c.id: c for c in (*self.checks, *self.target_checks)}


@dataclass(frozen=True)
class Decision:
    """outcome=accept denotes check eligibility, not a designer's final selection."""
    outcome: str
    failed: tuple[str, ...]
    unknown: tuple[str, ...]
    checked: Mapping[str, Status] = field(repr=False)
    requirement_signature: tuple[tuple[object, ...], ...] = field(repr=False)


@dataclass(frozen=True)
class PreparedRound:
    task: Task
    writable: frozenset[Key]


def _unique(clauses: tuple[Clause, ...]) -> tuple[Clause, ...]:
    seen: dict[str, Clause] = {}
    for clause in clauses:
        if clause.id in seen and seen[clause.id] != clause:
            raise ValueError(f"Conflicting clause identifier: {clause.id}")
        seen[clause.id] = clause
    return tuple(seen.values())


def _validate_key(task: Task, key: Key) -> None:
    if not isinstance(key, tuple) or len(key) != 2:
        raise ValueError("An attribute key must contain an object and an attribute")
    obj, attr = key
    if obj not in task.nodes or attr not in task.nodes[obj]:
        raise ValueError("Unresolved object or attribute")


def validate_task(task: Task) -> None:
    """Validate declared indices and relations, not semantic annotation completeness."""
    if not task.nodes or any(not obj or not attrs or any(not a for a in attrs) for obj, attrs in task.nodes.items()):
        raise ValueError("Object and attribute domains must be nonempty")
    relation_ids: set[str] = set()
    allowed_kinds = {"contained_by", "contains", "crosses", "continues", "avoids", "aligns", "adjacent", "contrasts_with"}
    for relation in task.relations:
        if relation.id in relation_ids:
            raise ValueError("Repeated relation identifier")
        relation_ids.add(relation.id)
        if relation.subject not in task.nodes or relation.object not in task.nodes:
            raise ValueError("Unresolved relation endpoint")
        if relation.kind not in allowed_kinds or not relation.dependencies or not relation.checks:
            raise ValueError("Relation type, dependencies and checks must be declared")
        for key in relation.dependencies:
            _validate_key(task, key)
    all_clauses = _unique((*task.fixed, *task.keep, *task.targets.values(), *(c for r in task.relations for c in r.checks), *task.context))
    for clause in all_clauses:
        if not clause.id or not clause.text or not clause.source.path or clause.source.quote != clause.text:
            raise ValueError("Clause identity, text and quoted source must agree")
        if not clause.criterion.reference_basis or not clause.criterion.requirements:
            raise ValueError("Comparison basis and external check criteria are required")
        if any(not item for item in clause.criterion.requirements) or len(set(clause.criterion.requirements)) != len(clause.criterion.requirements):
            raise ValueError("Check subrequirements must be nonempty and distinct")
        for key in clause.keys:
            _validate_key(task, key)
    for key, clause in task.targets.items():
        _validate_key(task, key)
        if clause.keys != frozenset({key}):
            raise ValueError("Initial target mapping and Clause.keys must agree exactly")


def _validate_scope(task: Task, writable: frozenset[Key]) -> None:
    for key in writable:
        _validate_key(task, key)
    protected_keys = frozenset(k for c in (*task.fixed, *task.keep) for k in c.keys)
    if writable & protected_keys:
        raise ValueError("Target conflicts with a fixed or unreleased preservation attribute")
    if not writable.issubset(task.targets):
        raise ValueError("Missing target instruction")


def compile_revision(
    task: Task,
    writable: frozenset[Key],
    edits: Mapping[Key, Clause],
    *,
    use_relations: bool = True,
    feedback: Decision | None = None,
) -> Compiled:
    """Replace only writable target clauses and copy protected clauses verbatim.

    Known failures are restated in a corrective focus before the ordinary
    prompt. The rule does not invent a new semantic target from a failure.
    Any refined target must be supplied explicitly in ``edits``.
    """
    validate_task(task)
    if not writable:
        raise ValueError("At least one explicit target is required")
    if False and not set(edits).issubset(writable):
        raise ValueError("Edit outside writable target attributes")
    targets = dict(task.targets)
    for key, clause in edits.items():
        if clause.keys != frozenset({key}):
            raise ValueError("A target edit must address exactly its declared attribute")
        targets[key] = clause
    updated = replace(task, targets=targets)
    validate_task(updated)
    _validate_scope(updated, writable)
    protected = _unique((*task.fixed, *task.keep))
    active_targets = {key: value for key, value in targets.items() if key in writable}
    inactive_targets = {key: value for key, value in targets.items() if key not in writable}
    active = tuple(r for r in task.relations if use_relations and r.dependencies & writable)
    checks = _unique((*protected, *(c for r in active for c in r.checks)))
    requirements = {c.id: c for c in _unique((*checks, *active_targets.values()))}
    focus = () if feedback is None else tuple(requirements[k] for k in feedback.failed if k in requirements)
    sections: list[str] = []
    if focus:
        sections.append("本次纠偏重点：" + "".join(c.text for c in focus))
    if task.context:
        sections.append("".join(c.text for c in task.context))
    sections.append("本轮修改：" + "".join(c.text for c in active_targets.values()))
    if inactive_targets:
        sections.append("未改写描述：" + "".join(c.text for c in inactive_targets.values()))
    sections.append("必须满足：" + "".join(c.text for c in checks))
    return Compiled(targets, active_targets, checks, "\n".join(sections), tuple(r.id for r in active), protected)


def aggregate_status(values: Iterable[Status | str]) -> Status:
    """Conjunction: any fail -> fail; missing or unknown -> unknown; otherwise pass."""
    resolved = tuple(Status(value) for value in values)
    if Status.FAIL in resolved:
        return Status.FAIL
    if not resolved or Status.UNKNOWN in resolved:
        return Status.UNKNOWN
    return Status.PASS


def assess(compiled: Compiled, observations: Mapping[str, Status | str | Mapping[str, Status | str]]) -> Decision:
    """A truth-valued gate; missing observations are unknown, never pass.

    Observations are external inputs. Neither this function nor its demo
    computes or claims a new image assessment.
    """
    checked = {}
    for cid, clause in compiled.requirements.items():
        supplied = observations.get(cid, Status.UNKNOWN)
        if isinstance(supplied, Mapping):
            checked[cid] = aggregate_status(supplied.get(item, Status.UNKNOWN) for item in clause.criterion.requirements)
        else:
            checked[cid] = Status(supplied)
    failed = tuple(cid for cid, value in checked.items() if value is Status.FAIL)
    unknown = tuple(cid for cid, value in checked.items() if value is Status.UNKNOWN)
    outcome = "reject" if failed else "pending" if unknown else "accept"
    signature = tuple((cid, clause.text, clause.criterion.reference_basis, clause.criterion.requirements) for cid, clause in compiled.requirements.items())
    return Decision(outcome, failed, unknown, checked, signature)


def confirmed_history(
    task: Task,
    compiled: Compiled,
    decision: Decision,
    confirmed: frozenset[str],
    *,
    designer_selected: bool = False,
) -> tuple[Clause, ...]:
    """Carry forward only explicitly confirmed, passed conditions of an accepted candidate."""
    if not confirmed:
        return task.keep
    if decision.outcome != "accept":
        raise ValueError("A rejected or unresolved candidate cannot update preservation history")
    if not designer_selected:
        raise ValueError("Check eligibility does not imply the designer selected the candidate")
    current = assess(compiled, decision.checked)
    if current.outcome != "accept" or decision.requirement_signature != current.requirement_signature:
        raise ValueError("Decision does not cover the current candidate requirements")
    requirements = compiled.requirements
    if not confirmed.issubset(requirements):
        raise ValueError("Confirmation outside evaluated requirements")
    fixed_ids = {c.id for c in task.fixed}
    return _unique((*task.keep, *(requirements[cid] for cid in sorted(confirmed) if cid not in fixed_ids)))


def release_history(task: Task, keep_ids: frozenset[str], *, explicitly_confirmed: bool) -> tuple[Clause, ...]:
    validate_task(task)
    if not explicitly_confirmed:
        raise ValueError("Preservation release requires an explicit task-level decision")
    if keep_ids & {c.id for c in task.fixed}:
        raise ValueError("Fixed constraints cannot be released as preservation preferences")
    if not keep_ids.issubset({c.id for c in task.keep}):
        raise ValueError("Unknown preservation condition")
    return tuple(c for c in task.keep if c.id not in keep_ids)


def prepare_next_round(
    task: Task,
    compiled: Compiled,
    decision: Decision,
    *,
    next_writable: frozenset[Key],
    confirmed: frozenset[str] = frozenset(),
    designer_selected: bool = False,
    released: frozenset[str] = frozenset(),
    release_confirmed: bool = False,
) -> PreparedRound:
    """Prepare M and effective K for the next round without selecting an image.

    M keeps all compiled descriptions. A confirmed target remains in M and
    leaves the active set by exclusion from next_writable. A request to edit
    its attribute again requires an explicit release first. R is applied to
    K union B before next-round constraints are compiled. Empty W means no
    new revision is requested; compile_revision is then unnecessary.
    """
    validate_task(task)
    if compiled.protected != _unique((*task.fixed, *task.keep)):
        raise ValueError("Compiled protection does not match the supplied round state")
    keep = confirmed_history(task, compiled, decision, confirmed, designer_selected=designer_selected)
    staged = replace(task, targets=dict(compiled.targets), keep=keep)
    if released:
        keep = release_history(staged, released, explicitly_confirmed=release_confirmed)
    next_task = replace(staged, keep=keep)
    validate_task(next_task)
    _validate_scope(next_task, next_writable)
    return PreparedRound(next_task, next_writable)
