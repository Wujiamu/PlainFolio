"""Workload projection (P2-H8): hours by case and month plus a deadline calendar.

Pure aggregation over rows that the caller has already loaded, so the API, CLI
and MCP layers can share one definition of "how much work is on this case".
Hours are accumulated as :class:`~decimal.Decimal`; summing a long tail of
0.25/0.5 entries with binary floats drifts (0.1 + 0.2 != 0.3), which would show
up as a wrong billable total, so floats never enter the accumulator.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

_CENT = Decimal("0.01")


def _as_date(value: Any, field: str) -> date:
    """Normalise a ``date``/``datetime``/ISO string; reject anything else."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} 不是合法的 YYYY-MM-DD 日期: {value!r}") from None
    raise ValueError(f"{field} 不是合法的 YYYY-MM-DD 日期: {value!r}")


def _as_hours(value: Any) -> Decimal:
    """Convert one entry's hours to ``Decimal`` without a float round-trip."""
    if isinstance(value, Decimal):
        hours = value
    elif isinstance(value, (int, float, str)):
        text = value.strip() if isinstance(value, str) else str(value)
        try:
            hours = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"hours 不是合法数字: {value!r}") from None
    else:
        raise ValueError(f"hours 不是合法数字: {value!r}")
    if not hours.is_finite():
        raise ValueError(f"hours 不是合法数字: {value!r}")
    return hours


def _format_hours(total: Decimal) -> str:
    """Render a total as a two-decimal string (``"2.50"``), rounding half up."""
    return str(total.quantize(_CENT, rounding=ROUND_HALF_UP))


def _month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _parse_month(month: str) -> tuple[int, int]:
    """Validate a ``YYYY-MM`` filter and return ``(year, month)``."""
    valid = (
        isinstance(month, str)
        and len(month) == 7
        and month[4] == "-"
        and all("0" <= ch <= "9" for ch in month[:4] + month[5:])
    )
    if not valid:
        raise ValueError(f"month 必须是 YYYY-MM 格式: {month!r}")
    year, month_number = int(month[:4]), int(month[5:])
    if not 1 <= month_number <= 12:
        raise ValueError(f"month 必须是 YYYY-MM 格式: {month!r}")
    return year, month_number


def build_workload_projection(
    time_rows: Sequence[Mapping[str, Any]],
    deadlines: Sequence[Mapping[str, Any]],
    *,
    month: str | None = None,
) -> dict[str, Any]:
    """Aggregate logged hours and lay deadlines out on a calendar.

    ``by_case`` and ``by_month`` always cover every ``time_rows`` entry.
    ``calendar_days`` covers every deadline when ``month`` is ``None`` and only
    that month's deadlines otherwise; days are ascending and each day's items
    are ordered by case id then label so repeated calls are stable.
    """
    month_filter = _parse_month(month) if month is not None else None

    case_totals: dict[str, Decimal] = defaultdict(Decimal)
    case_counts: dict[str, int] = defaultdict(int)
    case_titles: dict[str, str] = {}
    month_totals: dict[str, Decimal] = defaultdict(Decimal)
    month_counts: dict[str, int] = defaultdict(int)

    for row in time_rows:
        case_id = str(row["case_id"])
        title = str(row.get("case_title") or "")
        if title and not case_titles.get(case_id):
            case_titles[case_id] = title
        hours = _as_hours(row.get("hours", 0))
        month_key = _month_key(_as_date(row.get("work_date"), "work_date"))
        case_totals[case_id] += hours
        case_counts[case_id] += 1
        month_totals[month_key] += hours
        month_counts[month_key] += 1

    by_case = [
        {
            "case_id": case_id,
            "case_title": case_titles.get(case_id, ""),
            "total_hours": _format_hours(total),
            "entry_count": case_counts[case_id],
        }
        for case_id, total in sorted(case_totals.items(), key=lambda item: (-item[1], item[0]))
    ]
    by_month = [
        {
            "month": month_key,
            "total_hours": _format_hours(total),
            "entry_count": month_counts[month_key],
        }
        for month_key, total in sorted(month_totals.items())
    ]

    days: dict[date, list[dict[str, str]]] = defaultdict(list)
    for row in deadlines:
        day = _as_date(row.get("date"), "date")
        if month_filter is not None and (day.year, day.month) != month_filter:
            continue
        label = str(row.get("label") or row.get("title") or "")
        days[day].append(
            {
                "case_id": str(row["case_id"]),
                "case_title": str(row.get("case_title") or ""),
                "label": label,
            }
        )

    calendar_days = []
    for day in sorted(days):
        items = sorted(days[day], key=lambda item: (item["case_id"], item["label"]))
        count = len(items)
        calendar_days.append(
            {
                "date": day.isoformat(),
                "count": count,
                "crowded": count >= 2,
                "items": items,
            }
        )

    return {"by_case": by_case, "by_month": by_month, "calendar_days": calendar_days}
