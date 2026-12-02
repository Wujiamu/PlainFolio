"""Deterministic topology audit for the relation graph (P2-G3, structural holes).

Pure function: no database access, no LLM, no mutation of the caller's rows.
The caller passes already-loaded entity/relation rows (plain dicts or any
``Mapping``) and gets back a list of findings that point at the structural
gaps a case file usually shows:

* ``fund_without_basis``            large money movements with no contract,
  debt or equity/control relation to explain them;
* ``contract_without_performance``  a contract/debt with no fund flow at all
  (performance or disbursement evidence still has to be checked);
* ``guarantee_without_source``      a guarantee edge that cites no source
  (guarantee contract, shareholder resolution, ...);
* ``isolated_entity``               an entity floating with no valid edge.

Relation kinds mirror :mod:`legal_workbench.graph_rules` (``debt`` — not
``loan`` — plus ``fund_flow``, ``contract``, ``equity_control``, ``guarantee``).
The audit only looks at the sub-graph of entities that are currently in the
graph: rows with ``removed_at`` set, edges whose credibility is
``ruled_out`` and edges pointing at unknown/removed entities are ignored.

Output ordering is stable: findings are emitted rule by rule, and sorted
inside each rule, so two callers with the same input always get the same list.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = ["audit_graph_topology"]

DEFAULT_LARGE_FUND_CENTS = 10_000_000

# Vocabulary copied from graph_rules.RELATION_KINDS; the parity test keeps the
# two in sync.
BASIS_KINDS = ("contract", "debt", "equity_control")
PERFORMANCE_KINDS = ("fund_flow",)
GUARANTEE_KIND = "guarantee"

_SEVERITY = {
    "fund_without_basis": "high",
    "contract_without_performance": "medium",
    "guarantee_without_source": "medium",
    "isolated_entity": "info",
}


@dataclass(frozen=True, slots=True)
class _Edge:
    relation_id: str
    from_id: str
    to_id: str
    kind: str | None
    amount_cents: int
    source_count: int


# --- normalisation -----------------------------------------------------------


def _text(value: Any) -> str | None:
    """Return a stable string form of an identifier (UUIDs become strings)."""
    if value is None:
        return None
    text = str(value)
    return text or None


def _first(row: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None:
            return value
    return None


def _is_removed(row: Mapping[str, Any]) -> bool:
    return bool(row.get("removed_at"))


def _amount_cents(row: Mapping[str, Any]) -> int:
    value = row.get("amount_cents")
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _source_count(row: Mapping[str, Any]) -> int:
    value = row.get("source_count")
    if value is not None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
    sources = row.get("sources")
    return len(sources) if sources is not None else 0


def _pair(left: str, right: str) -> tuple[str, str]:
    return (left, right) if left <= right else (right, left)


def _yuan(cents: int) -> str:
    return f"{cents / 100:,.2f} 元"


def _finding(
    code: str,
    title: str,
    detail: str,
    entity_ids: Sequence[str],
    relation_ids: Sequence[str],
    suggestion: str,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": _SEVERITY[code],
        "title": title,
        "detail": detail,
        "entity_ids": list(entity_ids),
        "relation_ids": list(relation_ids),
        "suggestion": suggestion,
    }


# --- loading -----------------------------------------------------------------


def _load_entities(
    entities: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, str], dict[str, str]]:
    """Return ``{id: name}`` and ``{id: kind}`` for entities in the graph."""
    names: dict[str, str] = {}
    kinds: dict[str, str] = {}
    for row in entities:
        if not isinstance(row, Mapping) or _is_removed(row):
            continue
        entity_id = _text(_first(row, "id", "entity_id"))
        if entity_id is None or entity_id in names:
            continue
        names[entity_id] = _text(row.get("name")) or entity_id
        kinds[entity_id] = _text(row.get("kind")) or "other"
    return names, kinds


def _load_edges(
    relations: Sequence[Mapping[str, Any]], entity_ids: set[str]
) -> list[_Edge]:
    edges: list[_Edge] = []
    for index, row in enumerate(relations):
        if not isinstance(row, Mapping) or _is_removed(row):
            continue
        if row.get("credibility") == "ruled_out":
            continue
        from_id = _text(_first(row, "from_id", "from_entity_id"))
        to_id = _text(_first(row, "to_id", "to_entity_id"))
        if from_id is None or to_id is None:
            continue
        # An edge to an entity that is not in the graph explains nothing.
        if from_id not in entity_ids or to_id not in entity_ids:
            continue
        kind = _text(_first(row, "kind", "relation_type"))
        relation_id = _text(_first(row, "id", "relation_id"))
        if relation_id is None:
            relation_id = f"{from_id}->{to_id}#{index}"
        edges.append(
            _Edge(
                relation_id=relation_id,
                from_id=from_id,
                to_id=to_id,
                kind=kind,
                amount_cents=_amount_cents(row),
                source_count=_source_count(row),
            )
        )
    return edges


# --- rules -------------------------------------------------------------------


def _fund_without_basis(
    edges: Sequence[_Edge], names: Mapping[str, str], large_fund_cents: int
) -> list[dict[str, Any]]:
    funds: dict[tuple[str, str], list[_Edge]] = defaultdict(list)
    basis_pairs: set[tuple[str, str]] = set()
    for edge in edges:
        if edge.from_id == edge.to_id:
            continue
        pair = _pair(edge.from_id, edge.to_id)
        if edge.kind in PERFORMANCE_KINDS:
            funds[pair].append(edge)
        elif edge.kind in BASIS_KINDS:
            basis_pairs.add(pair)

    findings: list[dict[str, Any]] = []
    for pair in sorted(funds):
        if pair in basis_pairs:
            continue
        flow = funds[pair]
        total = sum(edge.amount_cents for edge in flow)
        if total < large_fund_cents:
            continue
        left, right = pair
        findings.append(
            _finding(
                "fund_without_basis",
                "大额资金往来缺少合同、债务或股权依据",
                f"{names[left]} 与 {names[right]} 之间存在 {len(flow)} 笔资金往来，"
                f"累计 {_yuan(total)}，但两者之间没有合同、债权债务或股权/控制关系。",
                (left, right),
                sorted(edge.relation_id for edge in flow),
                "补充对应合同、借款或股权/控制关系；若资金另有性质，请在关系中注明并核对凭证。",
            )
        )
    return findings


def _contract_without_performance(
    edges: Sequence[_Edge], names: Mapping[str, str]
) -> list[dict[str, Any]]:
    funded_pairs = {
        _pair(edge.from_id, edge.to_id)
        for edge in edges
        if edge.kind in PERFORMANCE_KINDS and edge.from_id != edge.to_id
    }
    labels = {"contract": "合同", "debt": "债权债务"}
    findings: list[dict[str, Any]] = []
    candidates = [
        edge
        for edge in edges
        if edge.kind in labels and edge.from_id != edge.to_id
    ]
    for edge in sorted(candidates, key=lambda item: item.relation_id):
        label = labels.get(edge.kind or "")
        if label is None or _pair(edge.from_id, edge.to_id) in funded_pairs:
            continue
        amount = (
            f"，涉及金额 {_yuan(edge.amount_cents)}" if edge.amount_cents else ""
        )
        findings.append(
            _finding(
                "contract_without_performance",
                "合同/债务关系未见资金往来",
                f"{names[edge.from_id]} 与 {names[edge.to_id]} 之间存在"
                f"{label}关系{amount}，但双方没有任何资金往来记录，"
                "履约或放款凭证尚未体现。",
                (edge.from_id, edge.to_id),
                (edge.relation_id,),
                "核对履约、放款或收款凭证并补充相应资金往来；确未履行的请在关系备注中说明。",
            )
        )
    return findings


def _guarantee_without_source(
    edges: Sequence[_Edge], names: Mapping[str, str]
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    candidates = [edge for edge in edges if edge.kind == GUARANTEE_KIND]
    for edge in sorted(candidates, key=lambda item: item.relation_id):
        if edge.source_count > 0:
            continue
        findings.append(
            _finding(
                "guarantee_without_source",
                "担保关系缺少出处",
                f"{names[edge.from_id]} 对 {names[edge.to_id]} 的担保关系没有关联任何"
                "出处（担保合同、股东会决议或裁判文书）。",
                (edge.from_id, edge.to_id),
                (edge.relation_id,),
                "补充担保合同、股东会决议等出处并绑定到该担保关系。",
            )
        )
    return findings


def _isolated_entity(
    names: Mapping[str, str], kinds: Mapping[str, str], edges: Sequence[_Edge]
) -> list[dict[str, Any]]:
    degree: dict[str, int] = defaultdict(int)
    for edge in edges:
        degree[edge.from_id] += 1
        if edge.to_id != edge.from_id:
            degree[edge.to_id] += 1

    findings: list[dict[str, Any]] = []
    for entity_id in sorted(names):
        if degree.get(entity_id, 0):
            continue
        findings.append(
            _finding(
                "isolated_entity",
                "主体在图中孤立",
                f"{names[entity_id]}（{kinds[entity_id]}）在图里没有任何有效关联边。",
                (entity_id,),
                (),
                "确认该主体是否应参与本案关系网：无关可移出图，相关则补充其与案件主体的关系。",
            )
        )
    return findings


# --- entry point -------------------------------------------------------------


def audit_graph_topology(
    entities: Sequence[Mapping[str, Any]],
    relations: Sequence[Mapping[str, Any]],
    *,
    large_fund_cents: int = 10_000_000,
) -> list[dict[str, Any]]:
    """Return deterministic structural-hole findings for one case graph.

    ``entities`` items carry ``id``/``entity_id``, ``name``, ``kind`` and an
    optional ``removed_at``.  ``relations`` items carry ``id``/``relation_id``,
    ``from_id``/``from_entity_id``, ``to_id``/``to_entity_id``,
    ``kind``/``relation_type``, ``credibility``, ``amount_cents`` (``int`` or
    ``None``) and ``source_count`` (``int``, default 0; a ``sources`` sequence
    is accepted as a fallback).  Edges with ``credibility == "ruled_out"`` or
    ``removed_at`` set are skipped.

    ``large_fund_cents`` is the inclusive threshold for ``fund_without_basis``:
    a pair whose fund flows sum to exactly the threshold is reported.
    """
    names, kinds = _load_entities(entities)
    edges = _load_edges(relations, set(names))
    findings: list[dict[str, Any]] = []
    findings.extend(_fund_without_basis(edges, names, large_fund_cents))
    findings.extend(_contract_without_performance(edges, names))
    findings.extend(_guarantee_without_source(edges, names))
    findings.extend(_isolated_entity(names, kinds, edges))
    return findings
