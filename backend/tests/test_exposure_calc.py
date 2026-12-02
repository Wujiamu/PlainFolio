"""Tests for the pure integer exposure arithmetic (TP-3.8A).

TEST-ONLY: the module under test is pure (no database, no files, no float), so
these tests run with ``--noconftest``.  Assertions are written from the user's
point of view — the amount a client is told to expect, the net position after
litigation cost, and whether CNY and USD ever leak into each other — rather than
from the shape of the implementation.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from legal_workbench.exposure_calc import (
    SCENARIO_KINDS,
    _validate_non_bool_int,
    compute_case_exposure_by_currency,
    compute_scenario_exposure,
)

RESULT_KEYS = {
    "gross_cents",
    "recovery_rate_bps",
    "expected_gross_cents",
    "litigation_cost_cents",
    "net_cents",
    "cost_ratio_bps",
}


def _scenario(currency="CNY", kind="baseline", rate=5000, cost=0, **extra):
    row = {
        "currency": currency,
        "scenario_kind": kind,
        "recovery_rate_bps": rate,
        "litigation_cost_cents": cost,
    }
    row.update(extra)
    return row


def test_scenario_kinds_constant_is_the_documented_triple():
    assert SCENARIO_KINDS == ("conservative", "baseline", "optimistic")


# --------------------------------------------------------------------------
# ROUND_HALF_UP boundaries
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gross_cents", "recovery_rate_bps", "expected"),
    [
        (1, 5000, 1),  # 0.5 cent rounds up, not to zero
        (3, 5000, 2),  # 1.5 cents rounds up to 2
        (5, 5000, 3),  # 2.5 cents rounds up to 3
        (1, 4999, 0),  # 0.4999 stays 0
        (2, 2500, 1),  # 0.5 -> 1
        (0, 5000, 0),
        (100_000, 0, 0),
        (100_000, 10_000, 100_000),
        (333, 10_000, 333),
        (123_457, 3333, 41_148),  # 41148.2181 -> 41148
    ],
)
def test_expected_gross_rounds_half_up(gross_cents, recovery_rate_bps, expected):
    result = compute_scenario_exposure(gross_cents, recovery_rate_bps, 0)
    assert result["expected_gross_cents"] == expected


def test_cost_ratio_rounds_half_up_in_basis_points():
    # 1 cent of cost on 20 000 cents of gross is exactly 0.5 bps -> 1 bps.
    assert compute_scenario_exposure(20_000, 5000, 1)["cost_ratio_bps"] == 1
    # 1 / 3 of a basis point stays below the half and rounds down.
    assert compute_scenario_exposure(3, 5000, 0)["cost_ratio_bps"] == 0
    # 1 cent on 3 cents of gross is 3333.33 bps -> 3333.
    assert compute_scenario_exposure(3, 5000, 1)["cost_ratio_bps"] == 3333
    # Cost equal to gross is 10 000 bps; cost above gross exceeds it.
    assert compute_scenario_exposure(1_000, 5000, 1_000)["cost_ratio_bps"] == 10_000
    assert compute_scenario_exposure(1_000, 5000, 1_500)["cost_ratio_bps"] == 15_000


def test_zero_gross_yields_zero_cost_ratio_and_negative_net():
    result = compute_scenario_exposure(0, 5000, 25_000)
    assert result["expected_gross_cents"] == 0
    assert result["cost_ratio_bps"] == 0  # a ratio against zero is undefined, not huge
    assert result["net_cents"] == -25_000


# --------------------------------------------------------------------------
# Net position
# --------------------------------------------------------------------------


def test_net_is_negative_when_cost_exceeds_expected_recovery():
    result = compute_scenario_exposure(100_000, 3000, 50_000)
    assert result["expected_gross_cents"] == 30_000
    assert result["net_cents"] == -20_000  # 倒贴诉讼成本


def test_net_subtracts_cost_from_expected_recovery():
    result = compute_scenario_exposure(1_000_000, 6500, 120_000)
    assert result["expected_gross_cents"] == 650_000
    assert result["net_cents"] == 530_000


# --------------------------------------------------------------------------
# Result shape
# --------------------------------------------------------------------------


def test_result_has_exactly_the_documented_integer_fields():
    result = compute_scenario_exposure(123_457, 3333, 9_999)
    assert set(result) == RESULT_KEYS
    assert result["gross_cents"] == 123_457
    assert result["recovery_rate_bps"] == 3333
    assert result["litigation_cost_cents"] == 9_999
    for key, value in result.items():
        assert isinstance(value, int) and not isinstance(value, bool), key


# --------------------------------------------------------------------------
# Validation: compute_scenario_exposure
# --------------------------------------------------------------------------


def test_validate_non_bool_int_accepts_plain_ints_only():
    assert _validate_non_bool_int(0, "x") == 0
    assert _validate_non_bool_int(-7, "x") == -7
    for bad in (True, False, 1.0, 0.0, Decimal("1"), "1", None, [1]):
        with pytest.raises(ValueError):
            _validate_non_bool_int(bad, "x")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"gross_cents": True},
        {"recovery_rate_bps": True},
        {"litigation_cost_cents": True},
        {"gross_cents": 100.0},
        {"recovery_rate_bps": 5000.0},
        {"litigation_cost_cents": 10.5},
        {"gross_cents": "100"},
        {"recovery_rate_bps": None},
        {"gross_cents": -1},
        {"litigation_cost_cents": -1},
        {"recovery_rate_bps": -1},
        {"recovery_rate_bps": 10_001},
    ],
)
def test_compute_scenario_exposure_rejects_invalid_arguments(kwargs):
    args = {"gross_cents": 100_000, "recovery_rate_bps": 5000, "litigation_cost_cents": 10_000}
    args.update(kwargs)
    with pytest.raises(ValueError):
        compute_scenario_exposure(**args)


# --------------------------------------------------------------------------
# Multi-currency isolation
# --------------------------------------------------------------------------


def test_currencies_are_computed_independently():
    result = compute_case_exposure_by_currency(
        {"CNY": 1_000_000, "USD": 200_000},
        [
            _scenario("CNY", "baseline", rate=5000, cost=100_000),
            _scenario("USD", "baseline", rate=10_000, cost=50_000),
        ],
    )

    assert set(result) == {"CNY", "USD"}

    cny = result["CNY"]
    assert cny["gross_cents"] == 1_000_000
    assert cny["tiers"]["baseline"]["expected_gross_cents"] == 500_000
    assert cny["tiers"]["baseline"]["net_cents"] == 400_000
    assert cny["tiers"]["baseline"]["cost_ratio_bps"] == 1_000
    assert cny["min_net_cents"] == 400_000
    assert cny["max_net_cents"] == 400_000

    usd = result["USD"]
    assert usd["gross_cents"] == 200_000
    assert usd["tiers"]["baseline"]["expected_gross_cents"] == 200_000
    assert usd["tiers"]["baseline"]["net_cents"] == 150_000  # CNY cost never leaks in
    assert usd["tiers"]["baseline"]["cost_ratio_bps"] == 2_500

    # No cross-currency total anywhere: every tier's gross is its own currency's.
    for currency, entry in result.items():
        for tier in entry["tiers"].values():
            assert tier["gross_cents"] == entry["gross_cents"], currency


def test_currency_codes_are_normalised_and_merged():
    result = compute_case_exposure_by_currency(
        {" usd ": 100_000},
        [_scenario("Usd", "baseline", rate=5000, cost=10_000)],
    )
    assert list(result) == ["USD"]
    assert result["USD"]["tiers"]["baseline"]["net_cents"] == 40_000


def test_currency_only_in_gross_map_keeps_empty_tiers():
    result = compute_case_exposure_by_currency({"CNY": 777_000}, [])
    assert result == {
        "CNY": {
            "currency": "CNY",
            "gross_cents": 777_000,
            "tiers": {},
            "min_net_cents": 777_000,
            "max_net_cents": 777_000,
        }
    }


def test_currency_only_in_scenarios_is_computed_against_zero_gross():
    result = compute_case_exposure_by_currency(
        {}, [_scenario("HKD", "optimistic", rate=9000, cost=30_000)]
    )
    entry = result["HKD"]
    assert entry["gross_cents"] == 0
    tier = entry["tiers"]["optimistic"]
    assert tier["expected_gross_cents"] == 0
    assert tier["cost_ratio_bps"] == 0
    assert tier["net_cents"] == -30_000
    assert entry["min_net_cents"] == -30_000
    assert entry["max_net_cents"] == -30_000


def test_tiers_carry_scenario_kind_note_and_net_range():
    result = compute_case_exposure_by_currency(
        {"CNY": 1_000_000},
        [
            _scenario("CNY", "conservative", rate=2000, cost=200_000, note="对方无财产"),
            _scenario("CNY", "baseline", rate=5000, cost=100_000),
            _scenario("CNY", "optimistic", rate=8000, cost=50_000, note="调解结案"),
        ],
    )
    tiers = result["CNY"]["tiers"]
    assert list(tiers) == ["conservative", "baseline", "optimistic"]
    assert tiers["conservative"]["scenario_kind"] == "conservative"
    assert tiers["conservative"]["note"] == "对方无财产"
    assert tiers["baseline"]["note"] is None
    assert tiers["optimistic"]["note"] == "调解结案"
    assert tiers["conservative"]["net_cents"] == 0
    assert tiers["baseline"]["net_cents"] == 400_000
    assert tiers["optimistic"]["net_cents"] == 750_000
    assert result["CNY"]["min_net_cents"] == 0
    assert result["CNY"]["max_net_cents"] == 750_000

    # Every tier is the single-scenario result plus the two scenario fields.
    for kind, tier in tiers.items():
        expected = compute_scenario_exposure(
            tier["gross_cents"], tier["recovery_rate_bps"], tier["litigation_cost_cents"]
        )
        assert {key: tier[key] for key in RESULT_KEYS} == expected, kind


def test_all_returned_numbers_are_plain_ints():
    result = compute_case_exposure_by_currency(
        {"CNY": 10_000, "USD": 20_000},
        [_scenario("CNY", "baseline", rate=3333, cost=1)],
    )
    for entry in result.values():
        for key in ("gross_cents", "min_net_cents", "max_net_cents"):
            assert isinstance(entry[key], int) and not isinstance(entry[key], bool), key
        for tier in entry["tiers"].values():
            for key, value in tier.items():
                if key in ("scenario_kind", "note"):
                    continue
                assert isinstance(value, int) and not isinstance(value, bool), key


# --------------------------------------------------------------------------
# Validation: compute_case_exposure_by_currency
# --------------------------------------------------------------------------


def test_unknown_scenario_kind_is_rejected():
    with pytest.raises(ValueError):
        compute_case_exposure_by_currency(
            {"CNY": 100_000}, [_scenario("CNY", "worst_case")]
        )


def test_duplicate_scenario_kind_for_same_currency_is_rejected():
    with pytest.raises(ValueError):
        compute_case_exposure_by_currency(
            {"CNY": 100_000},
            [
                _scenario("CNY", "baseline", rate=5000),
                _scenario("CNY", "baseline", rate=6000),
            ],
        )


def test_duplicate_kind_is_detected_across_currency_spellings():
    with pytest.raises(ValueError):
        compute_case_exposure_by_currency(
            {"CNY": 100_000},
            [
                _scenario("CNY", "baseline", rate=5000),
                _scenario(" cny ", "baseline", rate=6000),
            ],
        )


def test_same_kind_in_different_currencies_is_allowed():
    result = compute_case_exposure_by_currency(
        {"CNY": 100_000, "USD": 100_000},
        [
            _scenario("CNY", "baseline", rate=5000),
            _scenario("USD", "baseline", rate=7000),
        ],
    )
    assert result["CNY"]["tiers"]["baseline"]["expected_gross_cents"] == 50_000
    assert result["USD"]["tiers"]["baseline"]["expected_gross_cents"] == 70_000


@pytest.mark.parametrize(
    ("gross_map", "scenarios"),
    [
        ({"CNY": True}, []),
        ({"CNY": 100.0}, []),
        ({"CNY": -1}, []),
        ({"": 100}, []),
        ({1: 100}, []),
        ({}, [{"currency": "CNY", "scenario_kind": "baseline", "recovery_rate_bps": 5000.0, "litigation_cost_cents": 0}]),
        ({}, [_scenario("CNY", "baseline", rate=-1)]),
        ({}, [_scenario("CNY", "baseline", cost=-1)]),
        ({}, [_scenario("CNY", "baseline", rate=10_001)]),
        ({}, [{"scenario_kind": "baseline", "recovery_rate_bps": 5000, "litigation_cost_cents": 0}]),
        ({}, [{"currency": "CNY", "recovery_rate_bps": 5000, "litigation_cost_cents": 0}]),
        ({}, [{"currency": "CNY", "scenario_kind": "baseline", "litigation_cost_cents": 0}]),
        ({}, [{"currency": "CNY", "scenario_kind": "baseline", "recovery_rate_bps": 5000}]),
        ({}, [_scenario("CNY", "baseline", note=123)]),
        ({}, ["not-a-mapping"]),
    ],
)
def test_compute_case_exposure_by_currency_rejects_invalid_input(gross_map, scenarios):
    with pytest.raises(ValueError):
        compute_case_exposure_by_currency(gross_map, scenarios)


def test_conflicting_duplicate_gross_for_same_currency_is_rejected():
    with pytest.raises(ValueError):
        compute_case_exposure_by_currency({"CNY": 100, "cny": 200}, [])


def test_repeated_identical_gross_for_same_currency_collapses():
    result = compute_case_exposure_by_currency({"CNY": 100, "cny": 100}, [])
    assert list(result) == ["CNY"]
    assert result["CNY"]["gross_cents"] == 100
