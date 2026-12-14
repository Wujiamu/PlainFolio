"""TEST-ONLY tests for the deterministic graph-topology audit (P2-G3).

Pure-function tests: no database, no fixtures, so they run with
``pytest --noconftest``.  Every rule gets a positive case, a negative case
that differs only in the structural fact being checked, and the shared
filtering rules (``ruled_out``, soft delete, alias keys) are exercised once.
"""
from __future__ import annotations

import copy

import pytest

from legal_workbench import graph_rules
from legal_workbench.graph_topology_audit import (
    BASIS_KINDS,
    DEFAULT_LARGE_FUND_CENTS,
    GUARANTEE_KIND,
    PERFORMANCE_KINDS,
    audit_graph_topology,
)

FINDING_KEYS = {
    "code", "severity", "title", "detail",
    "entity_ids", "relation_ids", "suggestion",
}
SEVERITIES = {"high", "medium", "info"}


def ent(entity_id: str, name: str | None = None, kind: str = "org", **extra) -> dict:
    row = {"id": entity_id, "name": name or entity_id, "kind": kind}
    row.update(extra)
    return row


def rel(
    relation_id: str,
    from_id: str,
    to_id: str,
    kind: str,
    *,
    amount_cents: int | None = None,
    currency: str | None = "CNY",
    credibility: str = "evidenced",
    source_count: int = 0,
    **extra,
) -> dict:
    row = {
        "id": relation_id,
        "from_id": from_id,
        "to_id": to_id,
        "kind": kind,
        "credibility": credibility,
        "amount_cents": amount_cents,
        "currency": currency,
        "source_count": source_count,
    }
    row.update(extra)
    return row


def codes(findings: list[dict]) -> list[str]:
    return [item["code"] for item in findings]


def only(findings: list[dict], code: str) -> list[dict]:
    return [item for item in findings if item["code"] == code]


# --- clean graph -------------------------------------------------------------


def test_clean_graph_returns_empty_list():
    entities = [
        ent("a", "甲公司", "org"),
        ent("b", "乙公司", "org"),
        ent("c", "张某", "person"),
    ]
    relations = [
        rel("r1", "a", "b", "contract"),
        rel("r2", "a", "b", "fund_flow", amount_cents=500_000),
        rel("r3", "c", "a", "guarantee", source_count=1),
    ]
    assert audit_graph_topology(entities, relations) == []


def test_empty_inputs_return_empty_list():
    assert audit_graph_topology([], []) == []


# --- fund_without_basis ------------------------------------------------------


def test_large_fund_flow_without_basis_is_reported():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=DEFAULT_LARGE_FUND_CENTS),
    ]
    findings = only(audit_graph_topology(entities, relations), "fund_without_basis")
    assert len(findings) == 1
    finding = findings[0]
    assert finding["severity"] == "high"
    assert finding["entity_ids"] == ["a", "b"]
    assert finding["relation_ids"] == ["r1"]
    assert "甲公司" in finding["detail"] and "乙公司" in finding["detail"]
    assert set(finding) == FINDING_KEYS


@pytest.mark.parametrize("basis_kind", BASIS_KINDS)
def test_fund_flow_with_basis_is_not_reported(basis_kind):
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=DEFAULT_LARGE_FUND_CENTS),
        rel("r2", "a", "b", basis_kind),
    ]
    assert only(
        audit_graph_topology(entities, relations), "fund_without_basis"
    ) == []


def test_cumulative_small_fund_flows_reach_threshold():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=4_000_000),
        rel("r2", "b", "a", "fund_flow", amount_cents=6_000_000),
    ]
    findings = only(audit_graph_topology(entities, relations), "fund_without_basis")
    assert len(findings) == 1
    assert findings[0]["relation_ids"] == ["r1", "r2"]
    assert findings[0]["entity_ids"] == ["a", "b"]


def test_cumulative_fund_flows_below_threshold_are_not_reported():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=4_000_000),
        rel("r2", "a", "b", "fund_flow", amount_cents=5_999_999),
    ]
    assert only(
        audit_graph_topology(entities, relations), "fund_without_basis"
    ) == []


@pytest.mark.parametrize(
    ("amount_cents", "expected"),
    [
        (DEFAULT_LARGE_FUND_CENTS - 1, 0),
        (DEFAULT_LARGE_FUND_CENTS, 1),
        (DEFAULT_LARGE_FUND_CENTS + 1, 1),
    ],
)
def test_large_fund_threshold_is_inclusive(amount_cents, expected):
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [rel("r1", "a", "b", "fund_flow", amount_cents=amount_cents)]
    findings = only(audit_graph_topology(entities, relations), "fund_without_basis")
    assert len(findings) == expected


def test_custom_large_fund_threshold_is_honoured():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [rel("r1", "a", "b", "fund_flow", amount_cents=200_000)]
    assert only(
        audit_graph_topology(entities, relations), "fund_without_basis"
    ) == []
    findings = only(
        audit_graph_topology(entities, relations, large_fund_cents=200_000),
        "fund_without_basis",
    )
    assert len(findings) == 1


def test_fund_without_basis_ignores_null_amounts():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [rel("r1", "a", "b", "fund_flow", amount_cents=None)]
    assert audit_graph_topology(entities, relations) == []


def test_mixed_currency_flows_are_not_summed_across_currencies():
    # Regression: CNY 60,000 + USD 60,000 used to be summed to 120,000 元 and
    # trip the CNY 100,000 threshold.  Amounts in different currencies must
    # never be added together, and the CNY threshold only measures CNY flows.
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=6_000_000, currency="CNY"),
        rel("r2", "b", "a", "fund_flow", amount_cents=6_000_000, currency="USD"),
    ]
    assert only(audit_graph_topology(entities, relations), "fund_without_basis") == []


def test_same_currency_flows_still_reach_threshold():
    # Two CNY flows genuinely reach 100,000 元 and must still be reported.
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=6_000_000, currency="CNY"),
        rel("r2", "b", "a", "fund_flow", amount_cents=6_000_000, currency="CNY"),
    ]
    findings = only(audit_graph_topology(entities, relations), "fund_without_basis")
    assert len(findings) == 1
    assert findings[0]["relation_ids"] == ["r1", "r2"]
    assert "120,000.00 元" in findings[0]["detail"]


def test_unknown_currency_flow_is_not_treated_as_cny():
    # Unknown currency stays unknown; a large raw minor-unit amount is never
    # measured by the CNY threshold.
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=20_000_000, currency=None),
    ]
    assert only(audit_graph_topology(entities, relations), "fund_without_basis") == []


def test_unknown_currency_is_not_added_to_a_cny_total():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=6_000_000, currency="CNY"),
        rel("r2", "b", "a", "fund_flow", amount_cents=6_000_000, currency=None),
    ]
    assert only(audit_graph_topology(entities, relations), "fund_without_basis") == []


def test_non_cny_currency_is_not_measured_by_cny_threshold():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=20_000_000, currency="USD"),
    ]
    assert only(audit_graph_topology(entities, relations), "fund_without_basis") == []


def test_basis_on_one_pair_does_not_cover_another_pair():
    entities = [ent("a"), ent("b"), ent("c")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=DEFAULT_LARGE_FUND_CENTS),
        rel("r2", "a", "b", "contract"),
        rel("r3", "b", "c", "fund_flow", amount_cents=DEFAULT_LARGE_FUND_CENTS),
    ]
    findings = only(audit_graph_topology(entities, relations), "fund_without_basis")
    assert [finding["entity_ids"] for finding in findings] == [["b", "c"]]


# --- contract_without_performance -------------------------------------------


@pytest.mark.parametrize("kind", ["contract", "debt"])
def test_contract_or_debt_without_fund_flow_is_reported(kind):
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [rel("r1", "a", "b", kind, amount_cents=3_000_000)]
    findings = only(
        audit_graph_topology(entities, relations), "contract_without_performance"
    )
    assert len(findings) == 1
    finding = findings[0]
    assert finding["severity"] == "medium"
    assert finding["relation_ids"] == ["r1"]
    assert finding["entity_ids"] == ["a", "b"]
    assert "3,000,000.00 元" not in finding["detail"]  # cents, not yuan
    assert "30,000.00 元" in finding["detail"]
    assert set(finding) == FINDING_KEYS


def test_contract_without_performance_renders_cny_as_yuan():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "contract", amount_cents=1_234_567, currency="CNY"),
    ]
    findings = only(
        audit_graph_topology(entities, relations), "contract_without_performance"
    )
    assert len(findings) == 1
    assert "12,345.67 元" in findings[0]["detail"]
    assert "USD" not in findings[0]["detail"]


def test_contract_without_performance_renders_foreign_currency_as_iso():
    # Regression: a USD contract used to be described as "12,345.67 元".
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "contract", amount_cents=1_234_567, currency="USD"),
    ]
    findings = only(
        audit_graph_topology(entities, relations), "contract_without_performance"
    )
    assert len(findings) == 1
    detail = findings[0]["detail"]
    assert "12,345.67 USD" in detail
    assert "元" not in detail


def test_contract_without_performance_states_unknown_currency():
    # Regression: an unlabelled amount must not be claimed as CNY.
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "debt", amount_cents=1_234_567, currency=None),
    ]
    findings = only(
        audit_graph_topology(entities, relations), "contract_without_performance"
    )
    assert len(findings) == 1
    detail = findings[0]["detail"]
    assert "12,345.67（未标币种）" in detail
    assert "元" not in detail


def test_contract_with_fund_flow_is_not_reported():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        rel("r1", "a", "b", "contract"),
        rel("r2", "b", "a", "fund_flow", amount_cents=1),
    ]
    assert only(
        audit_graph_topology(entities, relations), "contract_without_performance"
    ) == []


def test_contract_without_performance_ignores_other_pairs_fund_flow():
    entities = [ent("a"), ent("b"), ent("c")]
    relations = [
        rel("r1", "a", "b", "contract"),
        rel("r2", "a", "c", "fund_flow", amount_cents=1),
        rel("r3", "a", "c", "contract"),
    ]
    findings = only(
        audit_graph_topology(entities, relations), "contract_without_performance"
    )
    assert [finding["relation_ids"] for finding in findings] == [["r1"]]


# --- guarantee_without_source ------------------------------------------------


def test_guarantee_without_source_is_reported():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [rel("r1", "a", "b", "guarantee", source_count=0)]
    findings = only(
        audit_graph_topology(entities, relations), "guarantee_without_source"
    )
    assert len(findings) == 1
    assert findings[0]["severity"] == "medium"
    assert findings[0]["relation_ids"] == ["r1"]


def test_guarantee_with_source_is_not_reported():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [rel("r1", "a", "b", "guarantee", source_count=2)]
    assert only(
        audit_graph_topology(entities, relations), "guarantee_without_source"
    ) == []


def test_guarantee_source_count_defaults_to_zero_when_absent():
    entities = [ent("a", "甲公司"), ent("b", "乙公司")]
    relations = [
        {
            "id": "r1",
            "from_id": "a",
            "to_id": "b",
            "kind": "guarantee",
            "credibility": "evidenced",
            "amount_cents": None,
        }
    ]
    assert len(
        only(audit_graph_topology(entities, relations), "guarantee_without_source")
    ) == 1


def test_guarantee_sources_sequence_is_accepted_as_source_count():
    entities = [ent("a"), ent("b")]

    def guarantee(sources):
        # No explicit ``source_count`` key: the fallback must count ``sources``.
        return [{
            "id": "r1", "from_id": "a", "to_id": "b", "kind": "guarantee",
            "credibility": "evidenced", "amount_cents": None, "sources": sources,
        }]

    assert len(
        only(audit_graph_topology(entities, guarantee([])), "guarantee_without_source")
    ) == 1
    assert only(
        audit_graph_topology(entities, guarantee([{"id": "s1"}])),
        "guarantee_without_source",
    ) == []


# --- isolated_entity ---------------------------------------------------------


def test_entity_without_any_edge_is_isolated():
    entities = [
        ent("a", "甲公司"),
        ent("b", "乙公司"),
        ent("c", "张某", "person"),
    ]
    relations = [
        rel("r1", "a", "b", "contract"),
        rel("r2", "a", "b", "fund_flow", amount_cents=1),
    ]
    findings = only(audit_graph_topology(entities, relations), "isolated_entity")
    assert len(findings) == 1
    assert findings[0]["severity"] == "info"
    assert findings[0]["entity_ids"] == ["c"]
    assert findings[0]["relation_ids"] == []
    assert "张某" in findings[0]["detail"]


def test_entity_with_only_ruled_out_edge_is_isolated():
    entities = [ent("a"), ent("b"), ent("c")]
    relations = [
        rel("r1", "a", "b", "contract"),
        rel("r2", "a", "b", "fund_flow", amount_cents=1),
        rel("r3", "c", "a", "affiliate", credibility="ruled_out"),
    ]
    findings = only(audit_graph_topology(entities, relations), "isolated_entity")
    assert [finding["entity_ids"] for finding in findings] == [["c"]]


def test_removed_entity_is_not_audited():
    entities = [ent("a"), ent("b"), ent("c", removed_at="2026-01-01T00:00:00Z")]
    relations = [
        rel("r1", "a", "b", "contract"),
        rel("r2", "a", "b", "fund_flow", amount_cents=1),
    ]
    assert audit_graph_topology(entities, relations) == []


def test_removed_relation_does_not_count_as_degree():
    entities = [ent("a"), ent("b"), ent("c")]
    relations = [
        rel("r1", "a", "b", "contract"),
        rel("r2", "a", "b", "fund_flow", amount_cents=1),
        rel("r3", "c", "a", "affiliate", removed_at="2026-01-01T00:00:00Z"),
    ]
    findings = only(audit_graph_topology(entities, relations), "isolated_entity")
    assert [finding["entity_ids"] for finding in findings] == [["c"]]


# --- shared filtering --------------------------------------------------------


def test_ruled_out_fund_flow_is_ignored_for_fund_and_performance():
    entities = [ent("a"), ent("b")]
    relations = [
        rel(
            "r1", "a", "b", "fund_flow",
            amount_cents=DEFAULT_LARGE_FUND_CENTS, credibility="ruled_out",
        ),
        rel("r2", "a", "b", "contract"),
    ]
    findings = audit_graph_topology(entities, relations)
    assert codes(findings) == ["contract_without_performance"]


def test_ruled_out_basis_does_not_suppress_fund_finding():
    entities = [ent("a"), ent("b")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=DEFAULT_LARGE_FUND_CENTS),
        rel("r2", "a", "b", "contract", credibility="ruled_out"),
    ]
    findings = audit_graph_topology(entities, relations)
    assert codes(findings) == ["fund_without_basis"]


def test_ruled_out_guarantee_is_ignored():
    entities = [ent("a"), ent("b")]
    relations = [
        rel("r1", "a", "b", "guarantee", credibility="ruled_out", source_count=0),
    ]
    # Both endpoints still have an edge (the ruled-out one is not counted), so
    # the pair becomes isolated rather than producing a guarantee finding.
    findings = audit_graph_topology(entities, relations)
    assert codes(findings) == ["isolated_entity", "isolated_entity"]


def test_relation_to_unknown_entity_is_ignored():
    entities = [ent("a")]
    relations = [rel("r1", "a", "ghost", "fund_flow", amount_cents=DEFAULT_LARGE_FUND_CENTS)]
    findings = audit_graph_topology(entities, relations)
    assert codes(findings) == ["isolated_entity"]
    assert findings[0]["entity_ids"] == ["a"]


def test_alias_keys_are_supported():
    entities = [
        {"entity_id": "a", "name": "甲公司", "kind": "org"},
        {"entity_id": "b", "name": "乙公司", "kind": "org"},
    ]
    relations = [
        {
            "relation_id": "r1",
            "from_entity_id": "a",
            "to_entity_id": "b",
            "relation_type": "guarantee",
            "credibility": "suspected",
            "amount_cents": None,
            "sources": [],
        },
        {
            "relation_id": "r2",
            "from_entity_id": "a",
            "to_entity_id": "b",
            "relation_type": "fund_flow",
            "credibility": "suspected",
            "amount_cents": DEFAULT_LARGE_FUND_CENTS,
            "currency": "CNY",
            "sources": [{"id": "s1"}],
        },
    ]
    findings = audit_graph_topology(entities, relations)
    assert codes(findings) == ["fund_without_basis", "guarantee_without_source"]
    assert findings[0]["relation_ids"] == ["r2"]
    assert findings[1]["relation_ids"] == ["r1"]


# --- output contract ---------------------------------------------------------


def test_findings_are_deterministic_and_inputs_untouched():
    entities = [ent("a", "甲公司"), ent("b", "乙公司"), ent("c", "丙公司")]
    relations = [
        rel("r2", "b", "c", "debt"),
        rel("r1", "a", "b", "fund_flow", amount_cents=DEFAULT_LARGE_FUND_CENTS),
        rel("r3", "a", "b", "guarantee", source_count=0),
    ]
    before_entities = copy.deepcopy(entities)
    before_relations = copy.deepcopy(relations)

    first = audit_graph_topology(entities, relations)
    second = audit_graph_topology(list(reversed(entities)), list(reversed(relations)))

    assert entities == before_entities
    assert relations == before_relations
    assert first == second
    assert codes(first) == [
        "fund_without_basis",
        "contract_without_performance",
        "guarantee_without_source",
    ]


def test_every_finding_matches_the_documented_shape():
    entities = [ent("a"), ent("b"), ent("c"), ent("d")]
    relations = [
        rel("r1", "a", "b", "fund_flow", amount_cents=DEFAULT_LARGE_FUND_CENTS),
        rel("r2", "a", "b", "guarantee", source_count=0),
        rel("r3", "c", "a", "contract"),
    ]
    findings = audit_graph_topology(entities, relations)
    assert findings
    for finding in findings:
        assert set(finding) == FINDING_KEYS
        assert finding["severity"] in SEVERITIES
        assert isinstance(finding["entity_ids"], list)
        assert isinstance(finding["relation_ids"], list)
        assert finding["title"] and finding["detail"] and finding["suggestion"]
        assert all(isinstance(value, str) for value in finding["entity_ids"])


def test_kind_constants_stay_in_sync_with_graph_rules():
    vocabulary = {entry["value"] for entry in graph_rules.RELATION_KINDS}
    assert set(BASIS_KINDS) <= vocabulary
    assert set(PERFORMANCE_KINDS) <= vocabulary
    assert GUARANTEE_KIND in vocabulary
    assert "loan" not in vocabulary  # debt is the only debt vocabulary
