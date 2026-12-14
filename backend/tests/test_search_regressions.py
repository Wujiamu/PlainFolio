"""Regressions for the reproduced search defects (synthetic segments only).

Each case goes through the real service on TEST-ONLY synthetic text, so the
assertions are about observable search output rather than internal helpers.
"""
from __future__ import annotations

import pytest

from legal_workbench import analysis, materials, parsing, search, worker
from legal_workbench.db import get_engine, get_session_factory
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.parsing import pipeline
from legal_workbench.schemas import SearchMode, SearchScope, StatementKind

from . import factories


def make_text(db, store, content: str, name: str = "合同.txt") -> dict:
    built = factories.build_material_with_storage(db, store, content=content.encode(),
                                                  name=name)
    _run_id, job_id = parsing.create_parse_run(
        db, case_id=built["case_id"], file_version_id=built["file_version_id"])
    assert pipeline.process_parse_job(get_session_factory(), store, job_id) in ("complete", "partial")
    return built


def do_search(db, built, query, mode=SearchMode.LITERAL, scope=SearchScope.ORIGINALS,
              currency=None, offset=0, limit=20):
    return search.search_case(db, case_id=built["case_id"], query=query, mode=mode,
                              scope=scope, currency=currency, offset=offset, limit=limit)


# --- amount / date pagination -------------------------------------------------

AMOUNT_SEGMENT = "；".join(["100元"] * 11) + "。"
DATE_SEGMENT = "；".join(["2024年1月1日"] * 11) + "。"


def _page_all(db, built, **kwargs):
    """Walk limit=1 pages and return every hit, in the order the service emits."""
    first = do_search(db, built, limit=1, offset=0, **kwargs)
    hits = list(first.hits)
    for offset in range(1, first.total):
        page = do_search(db, built, limit=1, offset=offset, **kwargs)
        hits.extend(page.hits)
    return first.total, hits


@pytest.mark.parametrize(("query", "mode", "currency", "raw"), [
    ("100", SearchMode.AMOUNT, "CNY", "100元"),
    ("2024-01-01", SearchMode.DATE, None, "2024年1月1日"),
])
def test_single_segment_exact_values_page_into_one_complete_result(db, store, query, mode,
                                                                   currency, raw):
    built = make_text(db, store, f"{AMOUNT_SEGMENT}\n\n{DATE_SEGMENT}")
    total, hits = _page_all(db, built, query=query, mode=mode, currency=currency)

    assert total == 11, total
    assert len(hits) == 11, "limit=1 分页必须无重复、无遗漏"
    # All eleven values live in one segment, so every hit carries the same
    # source_ref and only the span (relative to the context window) differs.
    assert len({hit.source.source_ref for hit in hits}) == 1
    assert all(hit.context[hit.match_start:hit.match_end] == raw for hit in hits)
    markers = [(hit.source.source_ref, hit.context, hit.match_start, hit.match_end)
               for hit in hits]
    assert len(set(markers)) == 11, "同一段内多条金额/日期不得翻页重复"

    # One full request must return the same rows in the same order.
    whole = do_search(db, built, query=query, mode=mode, currency=currency, limit=100)
    assert [(h.source.source_ref, h.context, h.match_start, h.match_end)
            for h in whole.hits] == markers


# --- scope coverage -----------------------------------------------------------

def test_working_coverage_ignores_original_only_case(db, store):
    built = make_text(db, store, "原始条款。")
    result = do_search(db, built, "原始条款", scope=SearchScope.WORKING)
    assert result.total == 0
    assert result.coverage.complete == 0
    assert result.coverage.pending == 0
    assert result.coverage.failed == 0
    assert result.coverage.unsupported == 0


def test_working_coverage_counts_only_working_versions(db, store):
    built = make_text(db, store, "原始条款。")
    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="编辑稿.txt")
    store.managed_path(relative).write_bytes("工作副本新增条款。".encode())
    materials.register_file_version(db, store, case_id=built["case_id"],
                                    working_copy_id=working_id, expected_revision=0)
    assert worker.run_worker(get_engine(), store, once=True) == 1

    working = do_search(db, built, "新增条款", scope=SearchScope.WORKING)
    assert working.total == 1
    assert working.coverage.complete == 1
    originals = do_search(db, built, "原始条款", scope=SearchScope.ORIGINALS)
    assert originals.coverage.complete == 1


def test_unpublished_original_pending_stays_in_originals_scope(db, store):
    parsed = make_text(db, store, "已解析材料。")
    # A second material that was imported but never parsed: it has an original
    # version but no run, so it is pending only in the originals scope.
    factories.build_material_with_storage(db, store, case_id=parsed["case_id"],
                                          content=b"TEST-ONLY not parsed", name="b.txt")
    originals = do_search(db, parsed, "已解析材料", scope=SearchScope.ORIGINALS)
    assert originals.coverage.complete == 1
    assert originals.coverage.pending == 1
    working = do_search(db, parsed, "已解析材料", scope=SearchScope.WORKING)
    assert working.coverage.pending == 0
    assert working.coverage.complete == 0


# --- AND highlight ------------------------------------------------------------

def test_and_query_highlights_earliest_actual_term_with_its_own_length(db, store):
    built = make_text(db, store, "金额合计100元，已支付完毕。")
    result = do_search(db, built, "支付 金额合计")
    assert result.total == 1
    hit = result.hits[0]
    assert hit.context[hit.match_start:hit.match_end] == "金额合计"


# --- identifier boundaries ----------------------------------------------------

def test_identifier_number_suffix_and_slash_are_distinct(db, store):
    built = make_text(db, store, "编号TEST-001号；关联TEST-001/2版本；另TEST-0012、XTEST-001号。")

    numbered = do_search(db, built, "TEST-001", mode=SearchMode.IDENTIFIER)
    assert numbered.total == 1
    hit = numbered.hits[0]
    assert hit.context[hit.match_start:hit.match_end] == "TEST-001"

    compound = do_search(db, built, "TEST-001/2", mode=SearchMode.IDENTIFIER)
    assert compound.total == 1
    assert compound.hits[0].context[compound.hits[0].match_start:
                                   compound.hits[0].match_end] == "TEST-001/2"


def test_identifier_slash_before_explanatory_text_is_a_separator(db, store):
    built = make_text(db, store, "归档/TEST-002（原件）；TEST-002/（备份）；X/TEST-002；TEST-002/3。")
    result = do_search(db, built, "TEST-002", mode=SearchMode.IDENTIFIER)
    assert result.total == 2


def test_signed_fullwidth_amounts_and_explicit_currency_filter(db, store):
    built = make_text(
        db, store, "1万美元；100 USD；退款-1,234.50元；3万份；人民币１，２００．５０元；２０２６／１２／０４。",
    )
    for query, currency, expected in (
            ("1万美元", "USD", 1), ("100 USD", "USD", 1),
            ("-1234.50", "CNY", 1), ("1234.50", "CNY", 0),
            ("30000", "CNY", 0), ("1200.50", "CNY", 1)):
        assert do_search(db, built, query, mode=SearchMode.AMOUNT, currency=currency).total == expected
    assert do_search(db, built, "2026-12-04", mode=SearchMode.DATE).total == 1
    with pytest.raises(WorkbenchError) as exc:
        do_search(db, built, "1万美元", mode=SearchMode.AMOUNT, currency="CNY")
    assert exc.value.code == ErrorCode.INVALID_INPUT


# --- blank analysis query -----------------------------------------------------

@pytest.mark.parametrize(("mode", "currency"), [
    (SearchMode.LITERAL, None),
    (SearchMode.IDENTIFIER, None),
    (SearchMode.AMOUNT, "CNY"),
    (SearchMode.DATE, None),
])
def test_blank_analysis_query_is_rejected(db, store, mode, currency):
    built = make_text(db, store, "原始条款。")
    analysis.save_analysis(db, store, case_id=built["case_id"], title="虚构分析",
                           content="分析结论：合同有效。",
                           statement_kind=StatementKind.AGENT_ANALYSIS, source_refs=[])
    with pytest.raises(WorkbenchError) as exc:
        do_search(db, built, "   ", mode=mode, scope=SearchScope.ANALYSIS,
                  currency=currency)
    assert exc.value.code == ErrorCode.INVALID_INPUT
