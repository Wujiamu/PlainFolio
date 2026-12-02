"""Risk-exposure ranges and litigation cost, in exact integer cents (TP-3.8A).

Pure functions only: standard library, no database, no I/O, and no ``float``
anywhere.  Every amount is an integer number of cents and every ratio is an
integer number of basis points, so the same inputs always produce bit-identical
outputs on any machine — money must not drift because of binary floating point.

Three rules are deliberate:

* **Rounding is half-up, on exact decimals.**  ``1`` cent at ``5000`` bps is
  ``0.5`` cents and becomes ``1``, while ``3`` cents at ``5000`` bps is ``1.5``
  and becomes ``2``.  ``Decimal`` does the arithmetic; ``float`` never touches
  it.
* **A negative net is a real answer.**  When the litigation cost exceeds the
  expected recovery, ``net_cents`` goes negative (倒贴诉讼成本) instead of being
  clamped to zero; hiding that number would hide the reason to settle.
* **Currencies never mix.**  :func:`compute_case_exposure_by_currency` keys
  every result by its normalised currency (``currency.strip().upper()``) and
  computes each one from its own gross amount — no exchange rate, no grand
  total across currencies, no silent summation of CNY and USD.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

__all__ = [
    "SCENARIO_KINDS",
    "compute_case_exposure_by_currency",
    "compute_scenario_exposure",
]

#: The only scenario kinds a tier may use, in reporting order.
SCENARIO_KINDS = ("conservative", "baseline", "optimistic")

_BPS_DENOMINATOR = Decimal(10000)
_BPS_SCALE = Decimal(10000)
_ONE = Decimal("1")


def _validate_non_bool_int(value: Any, name: str) -> int:
    """Return ``value`` unchanged, or raise ``ValueError`` if it is not a real int.

    ``bool`` is rejected explicitly: ``True``/``False`` are ``int`` subclasses in
    Python, and silently treating a flag as ``1``/``0`` cents would turn a
    caller's mistake into a plausible-looking amount.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数，收到 {type(value).__name__}: {value!r}")
    return value


def _normalize_currency(currency: Any) -> str:
    if not isinstance(currency, str):
        raise ValueError(f"currency 必须是字符串，收到 {type(currency).__name__}: {currency!r}")
    normalized = currency.strip().upper()
    if not normalized:
        raise ValueError("currency 不能为空")
    return normalized


def compute_scenario_exposure(
    gross_cents: int,
    recovery_rate_bps: int,
    litigation_cost_cents: int,
) -> dict[str, int]:
    """Exposure of one scenario: expected recovery, net position and cost ratio.

    ``expected_gross_cents`` rounds half-up to whole cents; ``cost_ratio_bps``
    is the litigation cost as basis points of the gross amount, also half-up,
    and is ``0`` when the gross amount is zero (a ratio against zero is
    undefined, not infinite).
    """
    gross = _validate_non_bool_int(gross_cents, "gross_cents")
    rate = _validate_non_bool_int(recovery_rate_bps, "recovery_rate_bps")
    cost = _validate_non_bool_int(litigation_cost_cents, "litigation_cost_cents")

    if gross < 0:
        raise ValueError(f"gross_cents 不能为负数，收到 {gross}")
    if cost < 0:
        raise ValueError(f"litigation_cost_cents 不能为负数，收到 {cost}")
    if not 0 <= rate <= 10000:
        raise ValueError(f"recovery_rate_bps 必须在 0..10000 之间，收到 {rate}")

    expected_gross_cents = int(
        (Decimal(gross) * Decimal(rate) / _BPS_DENOMINATOR).quantize(
            _ONE, rounding=ROUND_HALF_UP
        )
    )
    net_cents = expected_gross_cents - cost
    if gross == 0:
        cost_ratio_bps = 0
    else:
        cost_ratio_bps = int(
            (Decimal(cost) * _BPS_SCALE / Decimal(gross)).quantize(
                _ONE, rounding=ROUND_HALF_UP
            )
        )

    return {
        "gross_cents": gross,
        "recovery_rate_bps": rate,
        "expected_gross_cents": expected_gross_cents,
        "litigation_cost_cents": cost,
        "net_cents": net_cents,
        "cost_ratio_bps": cost_ratio_bps,
    }


def compute_case_exposure_by_currency(
    currency_gross_cents: Mapping[str, int],
    scenarios: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Per-currency exposure tiers for one case.

    ``currency_gross_cents`` maps a currency to the case's gross claim amount in
    that currency.  Each scenario names its ``currency``, its ``scenario_kind``
    (one of :data:`SCENARIO_KINDS`), the ``recovery_rate_bps`` and
    ``litigation_cost_cents`` of that tier, plus an optional ``note``.

    A currency that appears only in the gross map keeps an empty ``tiers`` map
    and falls back to its gross amount for the net range; a currency that
    appears only in a scenario is computed against a gross of ``0``.  Unknown
    scenario kinds, duplicate ``(currency, scenario_kind)`` pairs, and a second
    gross amount for the same normalised currency are rejected with
    ``ValueError`` rather than silently overwritten.
    """
    gross_by_currency: dict[str, int] = {}
    for raw_currency, raw_gross in currency_gross_cents.items():
        currency = _normalize_currency(raw_currency)
        gross = _validate_non_bool_int(
            raw_gross, f"currency_gross_cents[{raw_currency!r}]"
        )
        if gross < 0:
            raise ValueError(f"币种 {currency} 的 gross_cents 不能为负数，收到 {gross}")
        if currency in gross_by_currency and gross_by_currency[currency] != gross:
            raise ValueError(f"币种 {currency} 重复且金额冲突")
        gross_by_currency[currency] = gross

    # currency -> scenario_kind -> (recovery_rate_bps, litigation_cost_cents, note)
    tiers_config: dict[str, dict[str, tuple[int, int, str | None]]] = {}
    for index, scenario in enumerate(scenarios):
        if not isinstance(scenario, Mapping):
            raise ValueError(
                f"scenarios[{index}] 必须是映射，收到 {type(scenario).__name__}"
            )
        if "currency" not in scenario:
            raise ValueError(f"scenarios[{index}] 缺少 currency")
        currency = _normalize_currency(scenario["currency"])

        kind = scenario.get("scenario_kind")
        if kind not in SCENARIO_KINDS:
            raise ValueError(
                f"scenarios[{index}] 的 scenario_kind 未知: {kind!r}，"
                f"可用值 {SCENARIO_KINDS}"
            )

        for field in ("recovery_rate_bps", "litigation_cost_cents"):
            if field not in scenario:
                raise ValueError(f"scenarios[{index}] 缺少 {field}")

        note = scenario.get("note")
        if note is not None and not isinstance(note, str):
            raise ValueError(
                f"scenarios[{index}] 的 note 必须是字符串或 None，"
                f"收到 {type(note).__name__}: {note!r}"
            )

        by_kind = tiers_config.setdefault(currency, {})
        if kind in by_kind:
            raise ValueError(f"币种 {currency} 的档位 {kind} 重复配置")

        rate = _validate_non_bool_int(
            scenario["recovery_rate_bps"],
            f"scenarios[{index}].recovery_rate_bps",
        )
        cost = _validate_non_bool_int(
            scenario["litigation_cost_cents"],
            f"scenarios[{index}].litigation_cost_cents",
        )
        by_kind[kind] = (rate, cost, note)

    result: dict[str, dict[str, Any]] = {}
    for currency in sorted(set(gross_by_currency) | set(tiers_config)):
        gross = gross_by_currency.get(currency, 0)
        tiers: dict[str, dict[str, Any]] = {}
        for kind, (rate, cost, note) in tiers_config.get(currency, {}).items():
            tier: dict[str, Any] = compute_scenario_exposure(gross, rate, cost)
            tier["scenario_kind"] = kind
            tier["note"] = note
            tiers[kind] = tier

        nets = [tier["net_cents"] for tier in tiers.values()]
        result[currency] = {
            "currency": currency,
            "gross_cents": gross,
            "tiers": tiers,
            "min_net_cents": min(nets) if nets else gross,
            "max_net_cents": max(nets) if nets else gross,
        }
    return result
