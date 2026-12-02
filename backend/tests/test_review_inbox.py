"""Tests for the unified Agent pending-review inbox (TP-2.1A)."""
from __future__ import annotations

import io
import uuid

import pypdfium2 as pdfium

from legal_workbench import analysis, claims, evidence_catalog, graph, inbox, mcp_server, progress, source_notes
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import (
    AddClaimGroupInput,
    AddClaimItemInput,
    AddEntityInput,
    AddEvidenceGroupInput,
    AddEvidenceItemInput,
    AddNodeInput,
    CreateAnnotationInput,
    StatementKind,
)
from legal_workbench.storage import Storage

from .factories import build_material_with_storage, create_case
from .graph_factories import build_segment


def test_review_inbox_aggregates_six_domains_and_filters(db, client, tmp_path, monkeypatch):
    case_id = create_case(db)
    other_case_id = create_case(db)
    db.commit()

    doc = pdfium.PdfDocument.new()
    doc.new_page(200, 200)
    pdf_buf = io.BytesIO()
    doc.save(pdf_buf)
    doc.close()
    pdf_bytes = pdf_buf.getvalue()

    store = Storage(root=tmp_path / "data")
    built = build_material_with_storage(db, store, case_id=case_id, content=pdf_bytes, name="原件.pdf")
    built["segment_id"] = build_segment(
        db, case_id=case_id, material_id=built["material_id"], file_version_id=built["file_version_id"],
    )
    other_built = build_material_with_storage(db, store, case_id=other_case_id, content=pdf_bytes, name="他案原件.pdf")
    db.commit()

    # 1. annotations (agent pending) + human note (excluded)
    source_notes.create_annotation(
        db,
        CreateAnnotationInput(
            case_id=case_id,
            file_version_id=built["file_version_id"],
            kind="interpretation",
            body="TEST-ONLY 待复核标注",
            page=1,
        ),
        author="agent",
        storage=store,
    )
    source_notes.create_annotation(
        db,
        CreateAnnotationInput(
            case_id=case_id,
            file_version_id=built["file_version_id"],
            kind="interpretation",
            body="TEST-ONLY 人工标注不应出现",
            page=1,
        ),
        author="human",
        storage=store,
    )
    # 2. analyses (pending)
    analysis.save_analysis(
        db,
        store,
        case_id=case_id,
        title="TEST-ONLY 待审分析",
        content="正文内容",
        statement_kind=StatementKind.AGENT_ANALYSIS,
        source_refs=[built["segment_id"]],
    )
    # 3. progress (agent pending)
    progress.add_node(
        db,
        AddNodeInput(case_id=case_id, kind="program", title="TEST-ONLY 一审", request_key="inbox-p1"),
        actor="agent",
        entry="mcp",
    )
    # 4. graph (agent pending)
    graph.add_entity(
        db,
        AddEntityInput(case_id=case_id, name="TEST-ONLY 甲公司", kind="org", request_key="inbox-g1"),
        actor="agent",
        entry="mcp",
    )
    # 5. evidence (agent pending)
    evidence_catalog.add_group(
        db,
        AddEvidenceGroupInput(case_id=case_id, title="第一组", request_key="inbox-e1"),
        actor="agent",
        entry="mcp",
    )
    # 6. claims (agent pending)
    claims.add_group(
        db,
        AddClaimGroupInput(case_id=case_id, title="本金请求", currency="CNY", request_key="inbox-c1"),
        actor="agent",
        entry="mcp",
    )
    # 他案待复核条目绝不可串案
    source_notes.create_annotation(
        db,
        CreateAnnotationInput(
            case_id=other_case_id,
            file_version_id=other_built["file_version_id"],
            kind="transcription",
            body="TEST-ONLY 他案标注",
        ),
        author="agent",
        storage=store,
    )
    db.commit()

    full = inbox.list_pending_reviews(db, case_id)
    assert full.total == 6
    assert full.filtered_total == 6
    assert full.counts_by_domain == {
        "annotations": 1,
        "analyses": 1,
        "progress": 1,
        "graph": 1,
        "evidence": 1,
        "claims": 1,
    }
    assert all("他案" not in item.summary for item in full.items)

    ann_item = next(i for i in full.items if i.domain == "annotations")
    assert ann_item.file_version_id == built["file_version_id"]
    assert ann_item.page == 1

    ana_item = next(i for i in full.items if i.domain == "analyses")
    assert ana_item.source_ref == built["segment_id"]
    assert ana_item.file_version_id == built["file_version_id"]
    assert ana_item.expected_revision == 0

    # 按域筛选
    only_graph = inbox.list_pending_reviews(db, case_id, domain="graph")
    assert only_graph.total == 6
    assert only_graph.filtered_total == 1
    assert only_graph.items[0].domain == "graph"

    # 模块裁剪
    trimmed = inbox.list_pending_reviews(db, case_id, enabled_modules=("core", "progress"))
    assert trimmed.counts_by_domain == {"progress": 1}
    assert trimmed.total == 1

    # HTTP 路由验证
    monkeypatch.delenv("LWB_ENABLED_MODULES", raising=False)
    res = client.get(f"/api/v1/cases/{case_id}/review-inbox")
    assert res.status_code == 200, res.text
    assert res.json()["total"] == 6

    res_filtered = client.get(f"/api/v1/cases/{case_id}/review-inbox?domain=claims")
    assert res_filtered.status_code == 200
    assert res_filtered.json()["filtered_total"] == 1


def test_review_inbox_mcp_enforces_case_fence(db):
    case_id = create_case(db)
    db.commit()
    # 默认 deny_all 下必须拒绝
    try:
        mcp_server.list_pending_reviews(case_id=str(case_id))
    except WorkbenchError as exc:
        assert exc.code is ErrorCode.FORBIDDEN
        assert "agent-grant" in exc.message
    else:
        raise AssertionError("expected FORBIDDEN under deny_all")
