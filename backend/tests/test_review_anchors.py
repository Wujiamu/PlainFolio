"""Tests for deterministic review-desk anchor matching (TP-3.12A).

TEST-ONLY: the module under test is pure (standard library only, no database,
no files), so these tests run with ``--noconftest``.  Assertions are written
from the reviewer's point of view -- which span of the document gets
highlighted, and which evidence rows that highlight points back to -- rather
than from the shape of the implementation.
"""
from __future__ import annotations

from legal_workbench.review_anchors import (
    ANCHOR_KINDS,
    extract_deterministic_anchors,
)

DOC = (
    "借款合同约定：甲方北京鼎新科技有限公司应于 2026年10月15日 前向乙方支付"
    "人民币 1,250,000.00 元；双方确认案号为 (2026)京0105民初12345号。"
)


def _spans(anchors):
    return [(anchor["char_start"], anchor["char_end"]) for anchor in anchors]


def _texts(anchors):
    return [anchor["anchor_text"] for anchor in anchors]


def test_anchor_kinds_lists_every_supported_kind():
    assert ANCHOR_KINDS == ("number", "date", "entity", "identifier", "legal_relation")


def test_extracts_amount_date_identifier_and_entity_spans():
    anchors = extract_deterministic_anchors(
        DOC,
        [
            {
                "kind": "amount",
                "raw_text": "1,250,000.00",
                "source_ref": "ev-amount",
                "material_id": "mat-3",
                "page_no": 2,
            },
            {"kind": "date", "raw_text": "2026年10月15日", "source_ref": "ev-date"},
            {
                "kind": "identifier",
                "raw_text": "(2026)京0105民初12345号",
                "source_ref": "ev-case",
            },
        ],
        [
            {
                "name": "北京鼎新科技有限公司",
                "source_refs": ["ev-entity"],
                "material_id": "mat-4",
                "page_no": 1,
            },
        ],
    )

    assert [anchor["anchor_kind"] for anchor in anchors] == [
        "entity",
        "date",
        "number",
        "identifier",
    ]
    assert [anchor["anchor_text"] for anchor in anchors] == [
        "北京鼎新科技有限公司",
        "2026年10月15日",
        "1,250,000.00",
        "(2026)京0105民初12345号",
    ]
    for anchor in anchors:
        assert set(anchor) == {
            "char_start",
            "char_end",
            "anchor_text",
            "anchor_kind",
            "candidate_source_refs",
            "target_material_id",
            "page_no",
        }
        assert anchor["anchor_text"] == DOC[anchor["char_start"]:anchor["char_end"]]

    by_kind = {anchor["anchor_kind"]: anchor for anchor in anchors}

    assert by_kind["number"]["char_start"] == DOC.index("1,250,000.00")
    assert by_kind["number"]["candidate_source_refs"] == ["ev-amount"]
    assert by_kind["number"]["target_material_id"] == "mat-3"
    assert by_kind["number"]["page_no"] == 2

    # The stored phrase is surrounded by spaces in the document; the anchor
    # covers the phrase itself, not the padding.
    assert by_kind["date"]["char_start"] == DOC.index("2026年10月15日")
    assert by_kind["date"]["candidate_source_refs"] == ["ev-date"]
    assert by_kind["date"]["target_material_id"] is None
    assert by_kind["date"]["page_no"] is None

    assert by_kind["identifier"]["char_start"] == DOC.index("(2026)京0105民初12345号")
    assert by_kind["identifier"]["candidate_source_refs"] == ["ev-case"]

    assert by_kind["entity"]["char_start"] == DOC.index("北京鼎新科技有限公司")
    assert by_kind["entity"]["candidate_source_refs"] == ["ev-entity"]
    assert by_kind["entity"]["target_material_id"] == "mat-4"
    assert by_kind["entity"]["page_no"] == 1


def test_entity_alias_matches_where_the_full_name_does_not():
    text = "鼎新公司（以下简称“鼎新”）确认收到款项。"
    anchors = extract_deterministic_anchors(
        text,
        [],
        [{"name": "鼎新公司", "aliases": ["鼎新"], "source_refs": ["ev-e1"]}],
    )

    second = text.index("鼎新", 1)
    assert _spans(anchors) == [(0, 4), (second, second + 2)]
    assert _texts(anchors) == ["鼎新公司", "鼎新"]
    assert {anchor["anchor_kind"] for anchor in anchors} == {"entity"}
    assert [anchor["candidate_source_refs"] for anchor in anchors] == [
        ["ev-e1"],
        ["ev-e1"],
    ]


def test_longest_entity_name_wins_over_its_prefix():
    text = "甲方北京某某科技有限公司盖章确认。"
    anchors = extract_deterministic_anchors(
        text,
        [],
        [
            {"name": "北京某某", "source_refs": ["ev-short"]},
            {"name": "北京某某科技有限公司", "source_refs": ["ev-long"]},
        ],
    )

    start = text.index("北京某某科技有限公司")
    assert _spans(anchors) == [(start, start + len("北京某某科技有限公司"))]
    assert anchors[0]["anchor_text"] == "北京某某科技有限公司"
    assert anchors[0]["anchor_kind"] == "entity"
    assert anchors[0]["candidate_source_refs"] == ["ev-long"]


def test_longest_date_wins_over_its_month_prefix():
    text = "付款期限为2026年10月15日，逾期按日万分之五计息。"
    anchors = extract_deterministic_anchors(
        text,
        [
            {"kind": "date", "raw_text": "2026年10月", "source_ref": "ev-month"},
            {"kind": "date", "raw_text": "2026年10月15日", "source_ref": "ev-day"},
        ],
        [],
    )

    assert _texts(anchors) == ["2026年10月15日"]
    assert anchors[0]["candidate_source_refs"] == ["ev-day"]


def test_repeated_phrase_yields_one_anchor_per_occurrence_in_text_order():
    text = "北京鼎新科技有限公司与北京鼎新科技有限公司签订协议。"
    anchors = extract_deterministic_anchors(
        text, [], [{"name": "北京鼎新科技有限公司", "source_refs": ["ev-e1"]}]
    )

    first = text.index("北京鼎新科技有限公司")
    second = text.index("北京鼎新科技有限公司", first + 1)
    assert _spans(anchors) == [
        (first, first + 10),
        (second, second + 10),
    ]
    assert _texts(anchors) == ["北京鼎新科技有限公司", "北京鼎新科技有限公司"]
    assert anchors[0]["char_end"] <= anchors[1]["char_start"]


def test_overlapping_occurrences_of_one_phrase_keep_the_leftmost():
    anchors = extract_deterministic_anchors("AAAA", [], [{"name": "AAA"}])

    assert _spans(anchors) == [(0, 3)]
    assert anchors[0]["anchor_text"] == "AAA"


def test_results_are_sorted_by_position_even_when_the_longer_match_comes_later():
    text = "2026年10月15日付1,250,000.00元。"
    anchors = extract_deterministic_anchors(
        text,
        [
            {"kind": "date", "raw_text": "2026年10月15日"},
            {"kind": "amount", "raw_text": "1,250,000.00"},
        ],
        [],
    )

    assert [anchor["anchor_kind"] for anchor in anchors] == ["date", "number"]
    assert _spans(anchors) == [(0, 11), (12, 24)]


def test_identifier_outranks_number_and_entity_on_the_same_span():
    text = "凭证号 12345678 已入账。"
    anchors = extract_deterministic_anchors(
        text,
        [
            {"kind": "amount", "raw_text": "12345678", "source_ref": "ev-number"},
            {"kind": "identifier", "raw_text": "12345678", "source_ref": "ev-identifier"},
        ],
        [{"name": "12345678", "source_refs": ["ev-entity"]}],
    )

    assert len(anchors) == 1
    assert anchors[0]["anchor_kind"] == "identifier"
    assert anchors[0]["anchor_text"] == "12345678"
    assert anchors[0]["candidate_source_refs"] == ["ev-identifier"]


def test_same_span_in_two_materials_pairs_metadata_with_the_chosen_ref():
    """One amount found in material A p.2 and material B p.7.

    Both refs must survive, but the reported material/page must belong to the
    same candidate the caller persists (the sorted-first ref, here ``a``), not
    to whichever row happened to be read first.
    """
    text = "货款 100.00 元。"
    anchors = extract_deterministic_anchors(
        text,
        [
            {
                "kind": "amount", "raw_text": "100.00", "source_ref": "b",
                "material_id": "mat-a", "page_no": 2,
            },
            {
                "kind": "amount", "raw_text": "100.00", "source_ref": "a",
                "material_id": "mat-b", "page_no": 7,
            },
        ],
        [],
    )

    assert len(anchors) == 1
    anchor = anchors[0]
    assert anchor["candidate_source_refs"] == ["a", "b"]
    assert anchor["target_material_id"] == "mat-b"
    assert anchor["page_no"] == 7


def test_same_span_from_several_evidence_rows_merges_refs_and_keeps_first_metadata():
    text = "转账金额 500,000.00 元，收款方已确认。"
    anchors = extract_deterministic_anchors(
        text,
        [
            {"kind": "amount", "raw_text": "500,000.00", "source_ref": "ev-b"},
            {"kind": "amount", "raw_text": " 500,000.00 ", "source_ref": "ev-a"},
            {"kind": "amount", "raw_text": "500,000.00", "source_ref": "ev-b"},
            {"kind": "amount", "raw_text": "500,000.00", "material_id": "mat-7", "page_no": 4},
            {"kind": "amount", "raw_text": "500,000.00", "material_id": "mat-8", "page_no": 9},
        ],
        [],
    )

    assert len(anchors) == 1
    anchor = anchors[0]
    assert anchor["candidate_source_refs"] == ["ev-a", "ev-b"]
    assert anchor["target_material_id"] == "mat-7"
    assert anchor["page_no"] == 4


def test_entity_name_and_alias_on_the_same_span_merge_source_refs():
    anchors = extract_deterministic_anchors(
        "鼎新公司确认。",
        [],
        [
            {"name": "鼎新公司", "source_refs": ["ev-2"]},
            {"name": "鼎新公司", "aliases": ["鼎新公司"], "source_refs": ["ev-1"]},
        ],
    )

    assert len(anchors) == 1
    assert anchors[0]["anchor_text"] == "鼎新公司"
    assert anchors[0]["candidate_source_refs"] == ["ev-1", "ev-2"]


def test_page_zero_is_kept_as_a_real_page_number():
    anchors = extract_deterministic_anchors(
        "案号(2026)京0105民初1号。",
        [
            {
                "kind": "identifier",
                "raw_text": "(2026)京0105民初1号",
                "material_id": "mat-1",
                "page_no": 0,
            }
        ],
        [],
    )

    assert anchors[0]["page_no"] == 0
    assert anchors[0]["target_material_id"] == "mat-1"


def test_blank_source_ref_and_material_id_are_treated_as_absent():
    anchors = extract_deterministic_anchors(
        "金额 9,999.00 元",
        [{"kind": "amount", "raw_text": "9,999.00", "source_ref": "  ", "material_id": ""}],
        [],
    )

    assert anchors[0]["candidate_source_refs"] == []
    assert anchors[0]["target_material_id"] is None


def test_empty_and_single_character_phrases_are_ignored():
    text = "甲方与乙方于1号签订合同，金额9元。"
    anchors = extract_deterministic_anchors(
        text,
        [
            {"kind": "amount", "raw_text": "9"},
            {"kind": "identifier", "raw_text": ""},
            {"kind": "date", "raw_text": "   "},
            {"kind": "amount", "raw_text": " 1 "},
        ],
        [
            {"name": "甲"},
            {"name": "乙", "aliases": ["甲"]},
            {"name": " "},
            {"aliases": [""]},
        ],
    )

    assert anchors == []


def test_unknown_exact_value_kinds_are_ignored():
    anchors = extract_deterministic_anchors(
        "违约金按日万分之五计算。",
        [{"kind": "legal_relation", "raw_text": "违约金", "source_ref": "ev-x"}],
        [],
    )

    assert anchors == []


def test_empty_document_yields_no_anchors():
    anchors = extract_deterministic_anchors(
        "",
        [{"kind": "amount", "raw_text": "1,000.00"}],
        [{"name": "鼎新公司"}],
    )

    assert anchors == []


def test_malformed_entries_do_not_raise():
    # Callers assemble these lists from mixed evidence sources; a stray
    # non-mapping row must be skipped, not crash the review desk.
    anchors = extract_deterministic_anchors(
        "北京鼎新科技有限公司",
        [
            {"kind": "amount", "raw_text": None},
            {"kind": None, "raw_text": "鼎新"},
            "not-a-mapping",  # pyright: ignore[reportArgumentType]
        ],
        [{"name": None}, {"aliases": "北京鼎新科技有限公司"}],
    )

    assert _texts(anchors) == ["北京鼎新科技有限公司"]
