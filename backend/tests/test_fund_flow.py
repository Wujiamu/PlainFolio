"""Tests for the pure fund-flow analysis (P2-H2 / TP-2.4A).

TEST-ONLY: no database, no files, no fixtures from ``conftest.py`` — the module
under test is pure, so these tests run with ``--noconftest``.
"""
from __future__ import annotations

import pytest

from legal_workbench.fund_flow import UNKNOWN_CURRENCY, analyze_fund_flows


def _edge(edge_id, from_id, to_id, amount_cents, currency: str | None = "CNY", **extra):
    edge = {
        "id": edge_id,
        "from_id": from_id,
        "to_id": to_id,
        "kind": "fund_flow",
        "credibility": "corroborated",
        "amount_cents": amount_cents,
        "currency": currency,
    }
    edge.update(extra)
    return edge


def _balances(bucket):
    return {row["entity_id"]: row for row in bucket["entity_balances"]}


def _flows(bucket):
    return {(row["from_id"], row["to_id"]): row for row in bucket["flows"]}


# ---------------------------------------------------------------- filtering

def test_skips_non_fund_flow_and_ruled_out_edges():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", 100),
        _edge("e2", "A", "B", 999, kind="control"),
        _edge("e3", "B", "A", 500, credibility="ruled_out"),
        _edge("e4", "A", "B", 42, kind="fund_flow", credibility="unverified"),
    ])
    assert result["total_included_edges"] == 2
    bucket = result["currencies"]["CNY"]
    assert _flows(bucket)[("A", "B")]["total_cents"] == 142
    assert _flows(bucket)[("A", "B")]["edge_ids"] == ["e1", "e4"]
    assert ("B", "A") not in _flows(bucket)
    assert bucket["cycles"] == []


def test_accepts_alias_key_spellings():
    result = analyze_fund_flows([
        {
            "edge_id": "e1",
            "from_entity_id": "A",
            "to_entity_id": "B",
            "relation_type": "fund_flow",
            "credibility": "corroborated",
            "amount_cents": 700,
            "currency": " cny ",
        }
    ])
    assert result["total_included_edges"] == 1
    flow = result["currencies"]["CNY"]["flows"][0]
    assert (flow["from_id"], flow["to_id"], flow["total_cents"]) == ("A", "B", 700)


def test_empty_input():
    assert analyze_fund_flows([]) == {"currencies": {}, "total_included_edges": 0}


# --------------------------------------------------------------- currencies

def test_currencies_are_bucketed_strictly_separately():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", 10_000, currency="cny"),
        _edge("e2", "A", "B", 20_000, currency="USD"),
        _edge("e3", "A", "B", 30_000, currency=None),
        _edge("e4", "B", "A", 5, currency="   "),
    ])
    currencies = result["currencies"]
    assert sorted(currencies) == sorted(["CNY", "USD", UNKNOWN_CURRENCY])

    assert currencies["CNY"]["flows"][0]["total_cents"] == 10_000
    assert currencies["USD"]["flows"][0]["total_cents"] == 20_000
    # Missing and blank currency both land in one "unknown_currency" bucket and
    # are never added to a real currency.
    unknown = _flows(currencies[UNKNOWN_CURRENCY])
    assert unknown[("A", "B")]["total_cents"] == 30_000
    assert unknown[("B", "A")]["total_cents"] == 5
    assert _balances(currencies["CNY"])["A"]["outflow_cents"] == 10_000
    assert _balances(currencies["USD"])["A"]["outflow_cents"] == 20_000


def test_same_direction_edges_merge():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", 100),
        _edge("e2", "A", "B", 250),
        _edge("e3", "A", "B", 50),
        _edge("e4", "B", "A", 500),
    ])
    bucket = result["currencies"]["CNY"]
    flows = _flows(bucket)
    assert flows[("A", "B")] == {
        "from_id": "A",
        "to_id": "B",
        "total_cents": 400,
        "edge_ids": ["e1", "e2", "e3"],
        "count": 3,
    }
    # total_cents descending: B->A (500) before A->B (400).
    assert [(row["from_id"], row["to_id"]) for row in bucket["flows"]] == [("B", "A"), ("A", "B")]


def test_flow_ordering_breaks_ties_by_endpoints():
    result = analyze_fund_flows([
        _edge("e1", "C", "D", 100),
        _edge("e2", "A", "B", 100),
        _edge("e3", "A", "B", 0),
    ])
    bucket = result["currencies"]["CNY"]
    assert [(row["from_id"], row["to_id"]) for row in bucket["flows"]] == [
        ("A", "B"), ("C", "D"),
    ]
    assert bucket["flows"][0]["total_cents"] == 100
    assert bucket["flows"][0]["count"] == 2


# ----------------------------------------------------------------- balances

def test_net_flow_conserves_value_in_every_currency():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", 100_000),
        _edge("e2", "B", "C", 60_000),
        _edge("e3", "C", "A", 25_000),
        _edge("e4", "C", "C", 5_000),          # self-transfer
        _edge("e5", "A", "C", None),           # unpriced, still a real entity pair
        _edge("e6", "D", "E", 7, currency="USD"),
    ])
    for code, bucket in result["currencies"].items():
        assert sum(row["net_cents"] for row in bucket["entity_balances"]) == 0, code
        for row in bucket["entity_balances"]:
            assert row["net_cents"] == row["inflow_cents"] - row["outflow_cents"]

    balances = _balances(result["currencies"]["CNY"])
    assert balances["A"] == {
        "entity_id": "A", "inflow_cents": 25_000, "outflow_cents": 100_000,
        "net_cents": -75_000,
    }
    assert balances["B"] == {
        "entity_id": "B", "inflow_cents": 100_000, "outflow_cents": 60_000,
        "net_cents": 40_000,
    }
    # C: in 60_000 + 5_000 (self) + ... out 25_000 + 5_000 (self)
    assert balances["C"] == {
        "entity_id": "C", "inflow_cents": 65_000, "outflow_cents": 30_000,
        "net_cents": 35_000,
    }
    assert [row["entity_id"] for row in result["currencies"]["CNY"]["entity_balances"]] == [
        "A", "B", "C",
    ]


# ------------------------------------------------------------------- cycles

def test_detects_three_node_cycle_with_min_edge_weight():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", 1_000),
        _edge("e2", "B", "C", 700),
        _edge("e3", "C", "A", 400),
    ])
    bucket = result["currencies"]["CNY"]
    assert bucket["cycles"] == [{"path": ["A", "B", "C", "A"], "min_edge_cents": 400}]
    assert _balances(bucket)["A"]["net_cents"] == -600


def test_detects_two_node_cycle_once_and_aggregates_weights():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", 600),
        _edge("e2", "A", "B", 400),
        _edge("e3", "B", "A", 300),
    ])
    cycles = result["currencies"]["CNY"]["cycles"]
    # One canonical rotation only, aggregated A->B = 1000 so min weight is 300.
    assert cycles == [{"path": ["A", "B", "A"], "min_edge_cents": 300}]


def test_reports_distinct_cycles_sorted_and_canonical():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", 500),
        _edge("e2", "B", "A", 500),
        _edge("e3", "B", "C", 300),
        _edge("e4", "C", "A", 200),
    ])
    assert result["currencies"]["CNY"]["cycles"] == [
        {"path": ["A", "B", "A"], "min_edge_cents": 500},
        {"path": ["A", "B", "C", "A"], "min_edge_cents": 200},
    ]


def test_no_cycle_through_unpriced_or_zero_amount_edges():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", None),
        _edge("e2", "B", "A", 100),
        _edge("e3", "C", "D", 0),
        _edge("e4", "D", "C", 50),
    ])
    assert result["currencies"]["CNY"]["cycles"] == []


def test_cycles_do_not_leak_between_currencies():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", 100, currency="CNY"),
        _edge("e2", "B", "A", 100, currency="USD"),
    ])
    assert result["currencies"]["CNY"]["cycles"] == []
    assert result["currencies"]["USD"]["cycles"] == []


# ----------------------------------------------------------------- unpriced

def test_unpriced_edges_are_listed_and_excluded_from_sums():
    result = analyze_fund_flows([
        _edge("e1", "A", "B", None),
        _edge("e2", "B", "C", 500),
        _edge("e3", "C", "A", None, currency="usd"),
    ])
    cny = result["currencies"]["CNY"]
    assert cny["unpriced_edge_ids"] == ["e1"]
    assert _flows(cny)[("A", "B")] == {
        "from_id": "A", "to_id": "B", "total_cents": 0, "edge_ids": ["e1"], "count": 1,
    }
    balances = _balances(cny)
    assert balances["A"] == {
        "entity_id": "A", "inflow_cents": 0, "outflow_cents": 0, "net_cents": 0,
    }
    assert sum(row["net_cents"] for row in cny["entity_balances"]) == 0
    assert cny["flows"][0]["total_cents"] == 500  # priced flow still sorts first

    assert result["currencies"]["USD"]["unpriced_edge_ids"] == ["e3"]
    assert result["total_included_edges"] == 3


def test_undirected_unpriced_edge_reports_both_and_stays_out_of_net():
    """无向且未填金额：两个清单都列出，但绝不进入任何净额。"""
    result = analyze_fund_flows([
        _edge("e1", "A", "B", None, directed=False),
        _edge("e2", "A", "B", 100),
    ])
    cny = result["currencies"]["CNY"]
    assert "e1" in cny["undirected_edge_ids"]
    assert "e1" in cny["unpriced_edge_ids"]
    balances = _balances(cny)
    assert balances["A"]["outflow_cents"] == 100
    assert balances["B"]["inflow_cents"] == 100
    # 无向边即便与有价边同端点，也不把自身金额计入净额（此处本无金额）。
    assert _flows(cny)[("A", "B")]["total_cents"] == 100
    assert sum(row["net_cents"] for row in cny["entity_balances"]) == 0


# ------------------------------------------------------------------ amounts

def test_large_integer_cents_keep_full_precision():
    big = 2 ** 53 + 1              # not representable as a float
    bigger = 10 ** 18 + 7
    result = analyze_fund_flows([
        _edge("e1", "A", "B", big),
        _edge("e2", "A", "B", bigger),
        _edge("e3", "B", "A", 1),
    ])
    bucket = result["currencies"]["CNY"]
    total = _flows(bucket)[("A", "B")]["total_cents"]
    assert isinstance(total, int)
    assert total == big + bigger
    assert _balances(bucket)["A"]["outflow_cents"] == big + bigger
    assert _balances(bucket)["A"]["net_cents"] == 1 - (big + bigger)
    assert bucket["cycles"] == [{"path": ["A", "B", "A"], "min_edge_cents": 1}]


@pytest.mark.parametrize("amount", [1.0, 0.5, "100", True, [100], {"cents": 1}])
def test_rejects_non_integer_amounts(amount):
    with pytest.raises(ValueError):
        analyze_fund_flows([_edge("e1", "A", "B", amount)])


def test_rejects_negative_amount():
    with pytest.raises(ValueError):
        analyze_fund_flows([_edge("e1", "A", "B", -1)])


def test_ignored_edges_are_not_amount_validated():
    # A non-fund-flow edge with a bogus amount must be skipped, not raise.
    result = analyze_fund_flows([_edge("e1", "A", "B", -5, kind="control")])
    assert result == {"currencies": {}, "total_included_edges": 0}


def test_missing_endpoint_raises():
    with pytest.raises(ValueError):
        analyze_fund_flows([
            {"id": "e1", "from_id": "A", "kind": "fund_flow", "amount_cents": 1},
        ])
