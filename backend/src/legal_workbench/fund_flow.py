"""Fund-flow net-flow and cycle analysis (P2-H2 / TP-2.4A).

Pure functions only: no database, no I/O.  Callers hand in graph edges and get
back a fully aggregated per-currency view.

Rules enforced here (they are the reason this module exists):

* Only ``kind == "fund_flow"`` edges with ``credibility != "ruled_out"`` are
  analysed; every other edge is skipped silently.
* Amounts are integer cents from end to end.  Nothing in this module ever
  builds a ``float``; a non-``int`` or negative ``amount_cents`` raises
  ``ValueError`` instead of being coerced.
* Amounts are bucketed strictly per currency (normalised to upper case without
  surrounding blanks, missing/blank -> ``"unknown_currency"``).  Amounts of
  different currencies are never added together.
* An edge whose ``amount_cents`` is ``None`` does not contribute to any sum; its
  id lands in the bucket's ``unpriced_edge_ids``.  The flow direction is still
  reported: the ``(from_id, to_id)`` pair stays in ``flows`` (with the priced
  total, i.e. ``0`` when nothing on that pair is priced) and both endpoints stay
  in ``entity_balances`` with zero amounts.
* Cycles are searched on the aggregated directed graph built from edges with a
  positive total, so ``min_edge_cents`` is the smallest aggregated edge weight on
  the loop (``0`` if a loop edge has no positive weight).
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
                 "entities", "inflow", "outflow", "unpriced")

    def __init__(self) -> None:
        self.flow_totals: dict[tuple[str, str], int] = {}
        self.flow_edge_ids: dict[tuple[str, str], list[str]] = {}
        self.flow_counts: dict[tuple[str, str], int] = {}
        self.entities: set[str] = set()
        self.inflow: dict[str, int] = {}
        self.outflow: dict[str, int] = {}
        self.unpriced: list[str] = []

    def add(self, edge_id: str, from_id: str, to_id: str, amount_cents: int | None) -> None:
        key = (from_id, to_id)
        self.flow_totals.setdefault(key, 0)
        self.flow_edge_ids.setdefault(key, []).append(edge_id)
        self.flow_counts[key] = self.flow_counts.get(key, 0) + 1
        self.entities.add(from_id)
        self.entities.add(to_id)
        if amount_cents is None:
            self.unpriced.append(edge_id)
            return
        self.flow_totals[key] += amount_cents
        self.outflow[from_id] = self.outflow.get(from_id, 0) + amount_cents
        self.inflow[to_id] = self.inflow.get(to_id, 0) + amount_cents

    def to_dict(self) -> dict[str, Any]:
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
        }


def _find_cycles(weights: dict[tuple[str, str], int]) -> list[dict[str, Any]]:
    """All simple directed cycles, one canonical rotation each.

    Each cycle is reported starting from its smallest node id (the DFS only
    visits nodes strictly greater than the start), so rotations cannot appear
    twice.  Self-loops are not reported: they are not flows between entities.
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
    """Aggregate ``fund_flow`` edges into per-currency flows, balances and cycles.

    ``edges`` may use either key spelling per field (``id``/``edge_id``,
    ``from_id``/``from_entity_id``, ``to_id``/``to_entity_id``,
    ``kind``/``relation_type``).  Edges that are not ``fund_flow`` or that are
    ``ruled_out`` are ignored and not counted in ``total_included_edges``.

    Returns ``{"currencies": {code: bucket}, "total_included_edges": int}`` where
    each bucket holds ``flows``, ``entity_balances``, ``cycles`` and
    ``unpriced_edge_ids``.  Amounts are integer cents throughout; currencies are
    never summed across each other.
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

        included += 1
        buckets.setdefault(currency, _CurrencyBucket()).add(
            edge_id, from_id, to_id, amount_cents
        )

    return {
        "currencies": {code: buckets[code].to_dict() for code in sorted(buckets)},
        "total_included_edges": included,
    }
