"""资金流向净额聚合与环路分析纯函数模块。

不访问数据库或执行外部 I/O，仅接收关系边序列并按币种隔离输出聚合视图，核心规则：
- 仅统计 ``kind == "fund_flow"`` 且 ``credibility != "ruled_out"`` 的有效边；
- 金额全程以整数分计算，拒绝浮点、布尔与负值，避免精度漂移；
- 严格按规范化后的大写币种分桶（缺失记为 ``"unknown_currency"``），严禁跨币种求和；
- 未填金额（``None``）边保留流向与主体余额零值记录，并单列至 ``unpriced_edge_ids``；
- 无向边（``directed is False``）单列至 ``undirected_edge_ids``，不计入流入、流出与净额；
- 有向环路仅在正金额聚合边构成的图上搜索，``min_edge_cents`` 取环路上最小边权。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

FUND_FLOW_KIND = "fund_flow"
RULED_OUT = "ruled_out"
UNKNOWN_CURRENCY = "unknown_currency"

_ID_KEYS = ("id", "edge_id")
_FROM_KEYS = ("from_id", "from_entity_id")
_TO_KEYS = ("to_id", "to_entity_id")
_KIND_KEYS = ("kind", "relation_type")


def _pick(edge: Mapping[str, Any], keys: Sequence[str]) -> Any:
    """First non-``None`` value among ``keys`` (both alias spellings accepted)."""
    for key in keys:
        value = edge.get(key)
        if value is not None:
            return value
    return None


def _require_id(value: Any, *, field: str, index: int) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"edge #{index}: missing {field}")
    return value if isinstance(value, str) else str(value)


def _require_amount_cents(value: Any, *, edge_id: str) -> int | None:
    """``None`` stays ``None``; anything but a non-negative ``int`` is an error."""
    if value is None:
        return None
    # bool is an int subclass, but a boolean is never a legitimate amount.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"edge {edge_id!r}: amount_cents must be an int or None, got {type(value).__name__}"
        )
    if value < 0:
        raise ValueError(f"edge {edge_id!r}: amount_cents must not be negative, got {value}")
    return value


def _normalize_currency(raw: Any) -> str:
    if not isinstance(raw, str):
        return UNKNOWN_CURRENCY
    code = raw.strip().upper()
    return code or UNKNOWN_CURRENCY


def _is_fund_flow(edge: Mapping[str, Any]) -> bool:
    kind = _pick(edge, _KIND_KEYS)
    return isinstance(kind, str) and kind.strip() == FUND_FLOW_KIND


def _is_ruled_out(edge: Mapping[str, Any]) -> bool:
    credibility = edge.get("credibility")
    return isinstance(credibility, str) and credibility.strip().lower() == RULED_OUT


class _CurrencyBucket:
    """Accumulates one currency; never mixed with another currency."""

    __slots__ = ("flow_totals", "flow_edge_ids", "flow_counts",
                 "entities", "inflow", "outflow", "unpriced", "undirected")

    def __init__(self) -> None:
        self.flow_totals: dict[tuple[str, str], int] = {}
        self.flow_edge_ids: dict[tuple[str, str], list[str]] = {}
        self.flow_counts: dict[tuple[str, str], int] = {}
        self.entities: set[str] = set()
        self.inflow: dict[str, int] = {}
        self.outflow: dict[str, int] = {}
        self.unpriced: list[str] = []
        self.undirected: list[str] = []

    def add(self, edge_id: str, from_id: str, to_id: str, amount_cents: int | None,
            directed: bool = True) -> None:
        """向当前币种桶录入一条资金流向边。

        无论有向/无向或是否填写金额，均登记端点和点对记录；仅当有向且金额非空时才计入流量总计与主体收支。
        """
        key = (from_id, to_id)
        self.flow_totals.setdefault(key, 0)
        self.flow_edge_ids.setdefault(key, []).append(edge_id)
        self.flow_counts[key] = self.flow_counts.get(key, 0) + 1
        self.entities.add(from_id)
        self.entities.add(to_id)
        if not directed:
            # An undirected fund edge has no flow direction: it is listed on its
            # endpoint pair but must never be turned into an inflow/outflow.
            # When it is also unpriced, report both facts instead of only one.
            self.undirected.append(edge_id)
            if amount_cents is None:
                self.unpriced.append(edge_id)
            return
        if amount_cents is None:
            self.unpriced.append(edge_id)
            return
        self.flow_totals[key] += amount_cents
        self.outflow[from_id] = self.outflow.get(from_id, 0) + amount_cents
        self.inflow[to_id] = self.inflow.get(to_id, 0) + amount_cents

    def to_dict(self) -> dict[str, Any]:
        """导出当前币种桶的净流向列表、主体收支平衡、正权有向环路及未定价/无向边清单。"""
        flows = [
            {
                "from_id": from_id,
                "to_id": to_id,
                "total_cents": total,
                "edge_ids": list(self.flow_edge_ids[(from_id, to_id)]),
                "count": self.flow_counts[(from_id, to_id)],
            }
            for (from_id, to_id), total in self.flow_totals.items()
        ]
        flows.sort(key=lambda flow: (-flow["total_cents"], flow["from_id"], flow["to_id"]))

        balances = []
        for entity_id in sorted(self.entities):
            inflow = self.inflow.get(entity_id, 0)
            outflow = self.outflow.get(entity_id, 0)
            balances.append({
                "entity_id": entity_id,
                "inflow_cents": inflow,
                "outflow_cents": outflow,
                "net_cents": inflow - outflow,
            })

        weights = {
            (from_id, to_id): total
            for (from_id, to_id), total in self.flow_totals.items()
            if total > 0
        }
        return {
            "flows": flows,
            "entity_balances": balances,
            "cycles": _find_cycles(weights),
            "unpriced_edge_ids": list(self.unpriced),
            "undirected_edge_ids": list(self.undirected),
        }


def _find_cycles(weights: dict[tuple[str, str], int]) -> list[dict[str, Any]]:
    """搜索所有简单有向环路并按规范轮换去重。

    每条环路仅从最小节点 ID 出发（DFS 只访问严格大于起点的节点），天然消除轮换重复并跳过自环。
    """
    adjacency: dict[str, list[str]] = {}
    for (from_id, to_id) in weights:
        adjacency.setdefault(from_id, []).append(to_id)
        adjacency.setdefault(to_id, [])
    for targets in adjacency.values():
        targets.sort()

    cycles: list[dict[str, Any]] = []
    for start in sorted(adjacency):
        # (node, path from start) — every other node in path is > start.
        stack: list[tuple[str, list[str]]] = [(start, [start])]
        while stack:
            node, path = stack.pop()
            for nxt in adjacency[node]:
                if nxt == start:
                    if len(path) < 2:  # self-loop
                        continue
                    cycle_weights = [
                        weights[(path[i], path[i + 1])] for i in range(len(path) - 1)
                    ]
                    cycle_weights.append(weights[(node, start)])
                    min_edge = min(cycle_weights) if min(cycle_weights) > 0 else 0
                    cycles.append({
                        "path": path + [start],
                        "min_edge_cents": min_edge,
                    })
                elif nxt > start and nxt not in path:
                    stack.append((nxt, path + [nxt]))

    cycles.sort(key=lambda cycle: cycle["path"])
    return cycles


def analyze_fund_flows(edges: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """按币种聚合资金流向边，返回分币种流向、主体净额与资金闭环。

    兼容关系行与导出边两种字段拼写（``id/edge_id``、``from_id/from_entity_id`` 等），
    自动过滤非 ``fund_flow`` 或 ``ruled_out`` 边（不计入 ``total_included_edges``）。
    返回 ``{"currencies": {币种: 分桶结果}, "total_included_edges": int}``，全程整数分且不混币。
    """
    buckets: dict[str, _CurrencyBucket] = {}
    included = 0

    for index, edge in enumerate(edges):
        if not _is_fund_flow(edge) or _is_ruled_out(edge):
            continue
        edge_id = _require_id(_pick(edge, _ID_KEYS), field="id/edge_id", index=index)
        from_id = _require_id(_pick(edge, _FROM_KEYS), field="from_id/from_entity_id", index=index)
        to_id = _require_id(_pick(edge, _TO_KEYS), field="to_id/to_entity_id", index=index)
        amount_cents = _require_amount_cents(edge.get("amount_cents"), edge_id=edge_id)
        currency = _normalize_currency(edge.get("currency"))
        directed = edge.get("directed", True) is not False

        included += 1
        buckets.setdefault(currency, _CurrencyBucket()).add(
            edge_id, from_id, to_id, amount_cents, directed
        )

    return {
        "currencies": {code: buckets[code].to_dict() for code in sorted(buckets)},
        "total_included_edges": included,
    }
