"""关系图结构洞（拓扑审计）纯函数检测模块。

不读写数据库、不调用大模型、不修改输入数据。基于图内有效主体与非 ``ruled_out`` 关系边，
按固定规则顺序与确定性排序输出四类结构性缺口告警：
- ``fund_without_basis``：大额人民币资金往来（默认 >= 100,000 元，绝不跨币种折算）缺少合同/借贷/股权依据；
- ``contract_without_performance``：存在合同或债权债务关系但无任何资金流向支撑；
- ``guarantee_without_source``：担保边未绑定任何出处依据；
- ``isolated_entity``：图内主体无任何有效关联边。
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = ["audit_graph_topology"]

DEFAULT_LARGE_FUND_CENTS = 10_000_000

# ``large_fund_cents`` is denominated in CNY cents, so it only measures CNY
# fund flows.  Amounts in other (or unknown) currencies are never converted or
# added into a CNY total.
LARGE_FUND_CURRENCY = "CNY"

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
    currency: str | None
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


def _currency(row: Mapping[str, Any]) -> str | None:
    """Normalise a currency code; ``None`` means unknown (never assumed CNY)."""
    value = row.get("currency")
    if value is None:
        return None
    text = str(value).strip().upper()
    return text or None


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


def _money(cents: int, currency: str | None) -> str:
    """Format an amount with an explicit currency.

    Only CNY is rendered as ``元``; a known foreign currency keeps its ISO
    code, and an unknown currency is stated as such instead of being shown as
    CNY.
    """
    amount = f"{cents / 100:,.2f}"
    if currency is None:
        return f"{amount}（未标币种）"
    if currency == LARGE_FUND_CURRENCY:
        return f"{amount} 元"
    return f"{amount} {currency}"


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
    """过滤并标准化参与拓扑审计的有效关系边。

    忽略已删除、``ruled_out`` 或任一端点不在当前图主体集合 ``entity_ids`` 内的关系。
    """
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
                currency=_currency(row),
                source_count=_source_count(row),
            )
        )
    return edges


# --- rules -------------------------------------------------------------------


def _fund_without_basis(
    edges: Sequence[_Edge], names: Mapping[str, str], large_fund_cents: int
) -> list[dict[str, Any]]:
    """检出缺少合同/借贷/股权依据的大额人民币资金往来主体对。

    按无序主体对与币种分组统计，仅当币种为 CNY 且累计金额达到 ``large_fund_cents`` 时触发告警。
    """
    # Group flows per (unordered pair, currency): amounts in different
    # currencies are never summed.  The threshold is CNY cents, so it only
    # measures CNY flows; unknown currency stays unknown and is not audited.
    funds: dict[tuple[tuple[str, str], str | None], list[_Edge]] = defaultdict(list)
    basis_pairs: set[tuple[str, str]] = set()
    for edge in edges:
        if edge.from_id == edge.to_id:
            continue
        pair = _pair(edge.from_id, edge.to_id)
        if edge.kind in PERFORMANCE_KINDS:
            funds[(pair, edge.currency)].append(edge)
        elif edge.kind in BASIS_KINDS:
            basis_pairs.add(pair)

    findings: list[dict[str, Any]] = []
    for pair, currency in sorted(funds, key=lambda key: (key[0], key[1] or "")):
        if pair in basis_pairs:
            continue
        if currency != LARGE_FUND_CURRENCY:
            continue
        flow = funds[(pair, currency)]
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
    """检出存在合同或债权债务关系但双方之间毫无资金流向记录的关系边。"""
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
            f"，涉及金额 {_money(edge.amount_cents, edge.currency)}"
            if edge.amount_cents else ""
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
    """检出未绑定任何书面/证据出处的担保关系边。"""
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
    """检出在当前有效边集合中度数为 0 的孤立主体。"""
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
    """对单张关系图执行确定性结构洞审计，返回结构化缺口列表。

    兼容主体 ``id/entity_id`` 与关系多种字段命名；自动跳过已软删除行及 ``ruled_out`` 边。
    ``large_fund_cents`` 为大额人民币资金往来告警阈值（含边界，单位分），非 CNY 或未知币种不参与换算。
    """
    names, kinds = _load_entities(entities)
    edges = _load_edges(relations, set(names))
    findings: list[dict[str, Any]] = []
    findings.extend(_fund_without_basis(edges, names, large_fund_cents))
    findings.extend(_contract_without_performance(edges, names))
    findings.extend(_guarantee_without_source(edges, names))
    findings.extend(_isolated_entity(names, kinds, edges))
    return findings
