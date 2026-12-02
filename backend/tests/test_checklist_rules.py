"""Tests for the pure stage-checklist rules and 7/3/0-day alerts (TP-3.2A).

TEST-ONLY: the module under test is pure (no database, no files), so these tests
run with ``--noconftest``.  Assertions are written from the user's point of view
— "does a banner appear, and does it say what is still missing" — rather than
from the shape of the implementation.
"""
from __future__ import annotations

from datetime import date, datetime

import pytest

from legal_workbench.checklist_rules import (
    ALERT_TIERS,
    ALERT_WINDOW_DAYS,
    DEFAULT_STAGE_CHECKLISTS,
    STAGE_KEYS,
    evaluate_deadline_alerts,
    list_stage_templates,
    match_stage_template,
)

TODAY = date(2026, 12, 5)


def _item(title, status="pending", required=True, **extra):
    item = {"title": title, "required": required, "status": status}
    item.update(extra)
    return item


def _checklist(checklist_id="cl-1", case_id="case-1", **extra):
    row = {
        "id": checklist_id,
        "case_id": case_id,
        "stage_key": "filing",
        "title": "立案起诉核查清单",
        "items": [_item("起诉状及副本份数齐全")],
    }
    row.update(extra)
    return row


def _deadline(deadline_id="dl-1", case_id="case-1", due="2026-12-08", **extra):
    row = {
        "id": deadline_id,
        "case_id": case_id,
        "title": "立案期限",
        "due": due,
        "completed": False,
    }
    row.update(extra)
    return row


def _alerts(checklists, deadlines=(), today=TODAY):
    return evaluate_deadline_alerts(list(deadlines), list(checklists), today)


# ------------------------------------------------------------------ templates
def test_five_stage_templates_in_stable_order():
    templates = list_stage_templates()
    assert [template["stage_key"] for template in templates] == list(STAGE_KEYS)
    assert [template["stage_key"] for template in templates] == [
        "filing", "evidence", "hearing", "appeal", "execution"]
    assert len(templates) == 5


def test_keywords_cover_the_documented_stage_terms():
    expected = {
        "filing": {"立案", "起诉", "受理"},
        "evidence": {"举证", "证据"},
        "hearing": {"开庭", "庭审"},
        "appeal": {"上诉"},
        "execution": {"执行"},
    }
    by_key = {template["stage_key"]: template for template in list_stage_templates()}
    for stage_key, terms in expected.items():
        assert terms <= set(by_key[stage_key]["keywords"]), stage_key


def test_every_template_carries_a_title_and_enough_required_items():
    for template in list_stage_templates():
        assert template["title"].strip(), template["stage_key"]
        assert len(template["items"]) >= 3, template["stage_key"]
        required = [item for item in template["items"] if item["required"] is True]
        assert len(required) >= 2, template["stage_key"]
        for item in template["items"]:
            assert item["title"].strip(), template["stage_key"]
            assert isinstance(item["required"], bool)


def test_templates_are_deep_copies_so_callers_cannot_poison_defaults():
    first = list_stage_templates()
    first[0]["title"] = "被改坏的标题"
    first[0]["items"].clear()
    first[0]["keywords"].append("被改坏的关键词")
    second = list_stage_templates()
    assert second[0]["title"] != "被改坏的标题"
    assert second[0]["items"]
    assert "被改坏的关键词" not in second[0]["keywords"]
    assert DEFAULT_STAGE_CHECKLISTS[0]["title"] != "被改坏的标题"


@pytest.mark.parametrize("stage_text,stage_key", [
    ("立案", "filing"),
    ("起诉与受理", "filing"),
    ("举证期限届满", "evidence"),
    ("证据交换", "evidence"),
    ("一审开庭", "hearing"),
    ("庭审准备", "hearing"),
    ("上诉期", "appeal"),
    ("执行申请", "execution"),
])
def test_match_stage_template_picks_the_expected_default(stage_text, stage_key):
    template = match_stage_template(stage_text)
    assert template is not None, stage_text
    assert template["stage_key"] == stage_key


@pytest.mark.parametrize("stage_text", ["", "   ", "当事人沟通", "法律检索", None, 42])
def test_match_stage_template_returns_none_without_a_keyword_hit(stage_text):
    assert match_stage_template(stage_text) is None


def test_match_stage_template_ignores_blanks_inside_the_title():
    template = match_stage_template("一 审 开 庭")
    assert template is not None
    assert template["stage_key"] == "hearing"


def test_match_stage_template_prefers_the_leading_keyword_on_a_tie():
    # Both "执行" and "立案" hit once; the stage leads with 执行, so it is an
    # execution stage rather than another filing.
    execution = match_stage_template("执行立案")
    hearing = match_stage_template("开庭前证据交换")
    assert execution is not None and hearing is not None
    assert execution["stage_key"] == "execution"
    assert hearing["stage_key"] == "hearing"


def test_match_stage_template_returns_a_deep_copy():
    template = match_stage_template("立案")
    assert template is not None
    template["title"] = "被改坏的标题"
    template["items"][0]["title"] = "被改坏的条目"
    again = match_stage_template("立案")
    assert again is not None
    assert again["title"] != "被改坏的标题"
    assert again["items"][0]["title"] != "被改坏的条目"


# --------------------------------------------------------------------- alerts
def test_alert_tiers_cover_overdue_today_three_and_seven_days():
    checklists = [
        _checklist("cl-7", due_date="2026-12-12"),
        _checklist("cl-3", due_date="2026-12-08"),
        _checklist("cl-0", due_date="2026-12-05"),
        _checklist("cl-late", due_date="2026-12-03"),
    ]
    alerts = _alerts(checklists)
    by_id = {alert["checklist_id"]: alert for alert in alerts}
    assert by_id["cl-7"]["tier"] == "due_7d"
    assert by_id["cl-3"]["tier"] == "due_3d"
    assert by_id["cl-0"]["tier"] == "due_today"
    assert by_id["cl-late"]["tier"] == "overdue"
    assert by_id["cl-7"]["days_remaining"] == 7
    assert by_id["cl-3"]["days_remaining"] == 3
    assert by_id["cl-0"]["days_remaining"] == 0
    assert by_id["cl-late"]["days_remaining"] == -2
    assert set(ALERT_TIERS) == {"overdue", "due_today", "due_3d", "due_7d"}


def test_day_eight_is_outside_the_window_and_stays_silent():
    alerts = _alerts([_checklist(due_date="2026-12-13")])
    assert alerts == []
    assert ALERT_WINDOW_DAYS == 7


def test_no_alert_once_every_required_item_is_settled():
    checklists = [_checklist(due_date="2026-12-05", items=[
        _item("起诉状及副本份数齐全", "ready"),
        _item("主体资格材料", "not_applicable"),
        _item("诉讼费预交凭证", "pending", required=False),
    ])]
    assert _alerts(checklists) == []


def test_optional_pending_items_alone_do_not_raise_an_alert():
    checklists = [_checklist(due_date="2026-12-05", items=[
        _item("诉讼费预交凭证", "pending", required=False),
    ])]
    assert _alerts(checklists) == []


def test_checklist_without_items_does_not_raise_an_alert():
    assert _alerts([_checklist(due_date="2026-12-05", items=[])]) == []


def test_removed_checklist_is_skipped_even_when_the_deadline_is_close():
    checklists = [
        _checklist("cl-live", due_date="2026-12-05"),
        _checklist("cl-gone", due_date="2026-12-05", removed_at="2026-12-04T09:00:00"),
        _checklist("cl-empty-removed", due_date="2026-12-05", removed_at=""),
    ]
    assert [alert["checklist_id"] for alert in _alerts(checklists)] == [
        "cl-empty-removed", "cl-live"]


def test_removed_item_no_longer_counts_as_outstanding():
    checklists = [_checklist(due_date="2026-12-05", items=[
        _item("起诉状及副本份数齐全", "pending", removed_at="2026-12-04T09:00:00"),
        _item("诉讼费预交凭证", "pending", required=False),
    ])]
    assert _alerts(checklists) == []


def test_unknown_status_is_not_treated_as_pending():
    checklists = [_checklist(due_date="2026-12-05", items=[
        {"title": "起诉状及副本份数齐全", "required": True},
        _item("主体资格材料", "done"),
    ])]
    assert _alerts(checklists) == []


def test_borrows_the_due_date_of_the_matching_open_deadline():
    deadlines = [_deadline(due="2026-12-07", progress_node_id="node-9",
                           case_title="张三诉李四借款合同纠纷")]
    checklists = [_checklist(due_date=None, progress_node_id="node-9")]
    alert = _alerts(checklists, deadlines)[0]
    assert alert["due_date"] == "2026-12-07"
    assert alert["days_remaining"] == 2
    assert alert["tier"] == "due_3d"
    assert alert["case_title"] == "张三诉李四借款合同纠纷"


def test_borrows_by_title_and_by_stage_key_within_the_same_case():
    by_title = _alerts(
        [_checklist(due_date=None, title="立案期限")],
        [_deadline(due="2026-12-06")],
    )
    assert by_title[0]["days_remaining"] == 1

    by_stage = _alerts(
        [_checklist(due_date=None, title="法院给的清单", stage_key="hearing")],
        [_deadline(due="2026-12-06", title="开庭传票", stage_key="hearing")],
    )
    assert by_stage[0]["days_remaining"] == 1


def test_a_deadline_from_another_case_is_never_borrowed():
    deadlines = [_deadline(due="2026-12-05", case_id="case-2",
                           progress_node_id="node-9", title="立案期限")]
    checklists = [_checklist(due_date=None, case_id="case-1",
                             progress_node_id="node-9", title="立案期限")]
    assert _alerts(checklists, deadlines) == []


def test_a_completed_deadline_cannot_lend_its_date():
    deadlines = [_deadline(due="2026-12-05", progress_node_id="node-9", completed=True)]
    assert _alerts([_checklist(due_date=None, progress_node_id="node-9")], deadlines) == []


def test_the_earliest_open_deadline_wins_when_several_match():
    deadlines = [
        _deadline("dl-later", due="2026-12-20", progress_node_id="node-9"),
        _deadline("dl-sooner", due="2026-12-04", progress_node_id="node-9"),
    ]
    alert = _alerts([_checklist(due_date=None, progress_node_id="node-9")], deadlines)[0]
    assert alert["due_date"] == "2026-12-04"
    assert alert["tier"] == "overdue"


def test_the_checklist_own_due_date_beats_a_nearer_deadline():
    deadlines = [_deadline(due="2026-12-05", progress_node_id="node-9")]
    checklists = [_checklist(due_date="2026-12-30", progress_node_id="node-9")]
    assert _alerts(checklists, deadlines) == []


def test_without_any_due_date_the_checklist_is_skipped_not_guessed():
    checklists = [_checklist(due_date=None), _checklist("cl-blank", due_date="")]
    assert _alerts(checklists) == []


def test_case_title_is_empty_when_no_deadline_supplies_one():
    alert = _alerts([_checklist(due_date="2026-12-05")])[0]
    assert alert["case_title"] == ""
    assert alert["case_id"] == "case-1"
    assert alert["title"] == "立案起诉核查清单"
    assert alert["stage_key"] == "filing"


def test_pending_titles_list_exactly_what_is_still_missing():
    checklists = [_checklist(due_date="2026-12-04", items=[
        _item("起诉状及副本份数齐全"),
        _item("主体资格材料", "ready"),
        _item("管辖依据与受诉法院核对"),
        _item("诉讼费预交凭证", required=False),
    ])]
    alert = _alerts(checklists)[0]
    assert alert["pending_required_count"] == 2
    assert alert["pending_titles"] == ["起诉状及副本份数齐全", "管辖依据与受诉法院核对"]


def test_alerts_are_sorted_by_days_remaining_then_case_then_checklist():
    checklists = [
        _checklist("cl-z", case_id="case-3", due_date="2026-12-12"),
        _checklist("cl-b", case_id="case-2", due_date="2026-12-05"),
        _checklist("cl-a", case_id="case-2", due_date="2026-12-05"),
        _checklist("cl-y", case_id="case-1", due_date="2026-12-01"),
    ]
    alerts = _alerts(checklists)
    assert [(alert["days_remaining"], alert["case_id"], alert["checklist_id"])
            for alert in alerts] == [
        (-4, "case-1", "cl-y"),
        (0, "case-2", "cl-a"),
        (0, "case-2", "cl-b"),
        (7, "case-3", "cl-z"),
    ]


def test_due_date_accepts_date_objects_and_iso_strings_and_always_emits_iso():
    checklists = [
        _checklist("cl-date", due_date=date(2026, 12, 5)),
        _checklist("cl-text", due_date="2026-12-06"),
    ]
    alerts = _alerts(checklists)
    assert [alert["due_date"] for alert in alerts] == ["2026-12-05", "2026-12-06"]
    assert all(isinstance(alert["due_date"], str) for alert in alerts)
    assert all(isinstance(alert["days_remaining"], int) for alert in alerts)


def test_bad_due_date_text_is_treated_as_missing():
    assert _alerts([_checklist(due_date="不是日期")]) == []


def test_today_local_accepts_a_datetime_and_alerts_do_not_mutate_inputs():
    checklist = _checklist(due_date="2026-12-05")
    deadlines = [_deadline(due="2026-12-06", progress_node_id="node-1")]
    snapshot = repr((checklist, deadlines))
    alerts = evaluate_deadline_alerts(deadlines, [checklist], datetime(2026, 12, 5, 23, 30))
    assert alerts and alerts[0]["days_remaining"] == 0
    assert repr((checklist, deadlines)) == snapshot


def test_empty_inputs_produce_no_alerts():
    assert evaluate_deadline_alerts([], [], TODAY) == []


def test_today_local_must_be_a_date():
    with pytest.raises(TypeError):
        evaluate_deadline_alerts([], [], "2026-12-05")  # type: ignore[arg-type]
