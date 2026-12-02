"""Workload projection is a pure function, so these tests need no database."""
from datetime import date
from decimal import Decimal

import pytest

from legal_workbench import workload


def _time(case_id, case_title, work_date, hours):
    return {"case_id": case_id, "case_title": case_title, "work_date": work_date, "hours": hours}


def _deadline(case_id, case_title, day, label=None, title=None):
    row = {"case_id": case_id, "case_title": case_title, "date": day}
    if label is not None:
        row["label"] = label
    if title is not None:
        row["title"] = title
    return row


def test_empty_input_returns_empty_sections():
    assert workload.build_workload_projection([], []) == {
        "by_case": [],
        "by_month": [],
        "calendar_days": [],
    }


def test_hours_accumulate_as_decimal_without_drift():
    rows = [
        _time("c1", "甲案", "2026-12-01", "0.25"),
        _time("c1", "甲案", "2026-12-02", Decimal("0.25")),
        _time("c1", "甲案", "2026-12-03", 0.25),
        _time("c1", "甲案", "2026-12-04", "0.25"),
        _time("c1", "甲案", "2026-12-05", "0.25"),
        _time("c1", "甲案", "2026-12-06", "0.25"),
        _time("c1", "甲案", "2026-12-07", "0.25"),
        _time("c1", "甲案", "2026-12-08", "0.25"),
        _time("c1", "甲案", "2026-12-09", "0.25"),
        _time("c1", "甲案", "2026-12-10", "0.25"),
    ]
    projection = workload.build_workload_projection(rows, [])
    assert projection["by_case"][0]["total_hours"] == "2.50"
    assert projection["by_case"][0]["entry_count"] == 10
    assert projection["by_month"][0]["total_hours"] == "2.50"


def test_tenths_do_not_pick_up_binary_noise():
    rows = [
        _time("c1", "甲案", "2026-01-01", "0.1"),
        _time("c1", "甲案", "2026-01-02", "0.1"),
        _time("c1", "甲案", "2026-01-03", "0.1"),
    ]
    assert workload.build_workload_projection(rows, [])["by_case"][0]["total_hours"] == "0.30"


def test_hours_accept_int_and_render_two_decimals():
    rows = [
        _time("c1", "甲案", "2026-12-01", 2),
        _time("c2", "乙案", "2026-12-01", "1.5"),
        _time("c3", "丙案", "2026-12-01", Decimal("0.125")),
    ]
    totals = {
        item["case_id"]: item["total_hours"]
        for item in workload.build_workload_projection(rows, [])["by_case"]
    }
    assert totals == {"c1": "2.00", "c2": "1.50", "c3": "0.13"}


def test_by_case_sorted_by_total_hours_descending():
    rows = [
        _time("c1", "甲案", "2026-12-01", "1.5"),
        _time("c2", "乙案", "2026-12-01", "3"),
        _time("c3", "丙案", "2026-12-01", "2.25"),
        _time("c3", "丙案", "2026-12-02", "0.25"),
        _time("c4", "丁案", "2026-12-01", "3"),
    ]
    by_case = workload.build_workload_projection(rows, [])["by_case"]
    assert [item["case_id"] for item in by_case] == ["c2", "c4", "c3", "c1"]
    assert [item["total_hours"] for item in by_case] == ["3.00", "3.00", "2.50", "1.50"]
    assert by_case[2]["entry_count"] == 2
    assert by_case[2]["case_title"] == "丙案"


def test_by_month_sorted_ascending_across_years():
    rows = [
        _time("c1", "甲案", "2026-12-31", "1"),
        _time("c1", "甲案", "2026-02-01", "2"),
        _time("c2", "乙案", "2025-12-01", "3"),
        _time("c2", "乙案", "2026-02-15", "4"),
    ]
    by_month = workload.build_workload_projection(rows, [])["by_month"]
    assert [item["month"] for item in by_month] == ["2025-12", "2026-02", "2026-12"]
    assert by_month[1] == {"month": "2026-02", "total_hours": "6.00", "entry_count": 2}


def test_same_day_deadlines_are_crowded():
    deadlines = [
        _deadline("c2", "乙案", "2026-12-20", label="上诉期届满"),
        _deadline("c1", "甲案", "2026-12-20", label="举证期限"),
        _deadline("c1", "甲案", "2026-12-25", label="开庭"),
    ]
    calendar = workload.build_workload_projection([], deadlines)["calendar_days"]
    assert [day["date"] for day in calendar] == ["2026-12-20", "2026-12-25"]
    crowded, quiet = calendar
    assert crowded["count"] == 2 and crowded["crowded"] is True
    assert quiet["count"] == 1 and quiet["crowded"] is False
    assert [item["case_id"] for item in crowded["items"]] == ["c1", "c2"]
    assert crowded["items"][0] == {"case_id": "c1", "case_title": "甲案", "label": "举证期限"}


def test_deadline_label_falls_back_to_title_and_accepts_date_objects():
    deadlines = [
        _deadline("c1", "甲案", date(2026, 12, 1), title="答辩期"),
        _deadline("c2", "乙案", "2026-12-02", label="", title="补正通知"),
    ]
    calendar = workload.build_workload_projection([], deadlines)["calendar_days"]
    assert calendar[0]["items"][0]["label"] == "答辩期"
    assert calendar[1]["items"][0]["label"] == "补正通知"


def test_month_filter_only_trims_calendar_days():
    rows = [
        _time("c1", "甲案", "2026-11-30", "2"),
        _time("c1", "甲案", "2026-12-01", "3"),
    ]
    deadlines = [
        _deadline("c1", "甲案", "2026-11-15", label="十一月期限"),
        _deadline("c1", "甲案", "2026-12-15", label="十二月期限"),
        _deadline("c1", "甲案", "2027-01-05", label="次年期限"),
    ]
    projection = workload.build_workload_projection(rows, deadlines, month="2026-12")
    assert [day["date"] for day in projection["calendar_days"]] == ["2026-12-15"]
    assert [item["month"] for item in projection["by_month"]] == ["2026-11", "2026-12"]
    assert [item["total_hours"] for item in projection["by_case"]] == ["5.00"]


def test_month_filter_with_no_deadlines_is_empty_not_error():
    projection = workload.build_workload_projection([], [], month="2026-12")
    assert projection["calendar_days"] == []


def test_empty_month_filter_keeps_every_deadline():
    deadlines = [
        _deadline("c1", "甲案", "2026-11-15", label="十一月期限"),
        _deadline("c1", "甲案", "2026-12-15", label="十二月期限"),
    ]
    calendar = workload.build_workload_projection([], deadlines)["calendar_days"]
    assert [day["date"] for day in calendar] == ["2026-11-15", "2026-12-15"]


@pytest.mark.parametrize("bad_month", ["2026-13", "2026-00", "2026-1", "2026/12", "26-12", "", "2026-12-01", "abcd-12", "2026-12 "])
def test_invalid_month_raises_value_error(bad_month):
    with pytest.raises(ValueError):
        workload.build_workload_projection([], [], month=bad_month)


def test_invalid_dates_and_hours_raise_value_error():
    with pytest.raises(ValueError):
        workload.build_workload_projection([_time("c1", "甲案", "2026-13-01", "1")], [])
    with pytest.raises(ValueError):
        workload.build_workload_projection([_time("c1", "甲案", "2026-12-01", "两小时")], [])
    with pytest.raises(ValueError):
        workload.build_workload_projection([], [_deadline("c1", "甲案", "2026-12-01x")])
