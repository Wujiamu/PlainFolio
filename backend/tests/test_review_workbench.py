"""Split-screen doc review workbench HTTP, service & MCP @case_guard tests (0012)."""
from __future__ import annotations

import hashlib
import uuid

import pytest
from sqlalchemy import select

from legal_workbench import mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError

from .test_api import new_case


def _overview(client, case_id: str) -> dict:
    resp = client.get(f"/api/v1/cases/{case_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_review_workbench_scan_manual_cas_archive_and_audit(client, db, store):
    case_id = new_case(client, "TEST-ONLY 核对台甲")
    other_id = new_case(client, "TEST-ONLY 核对台乙")
    case_uuid = uuid.UUID(case_id)
    other_uuid = uuid.UUID(other_id)

    # 构造带 ExactValue(amount) 与 GraphEntity 的可扫描底稿
    def _seed_exact_and_entity():
        intake = models.Intake(
            id=uuid.uuid4(), case_id=case_uuid, request_key=uuid.uuid4().hex,
            source_label="TEST-ONLY", source_root="/tmp",
        )
        db.add(intake)
        item = models.IntakeItem(
            id=uuid.uuid4(), case_id=case_uuid, intake_id=intake.id,
            relative_source="合同.txt", status="ready",
        )
        db.add(item)
        raw = b"100000.00"
        sha = hashlib.sha256(raw).hexdigest()
        stored = store.write_immutable(f"cases/{case_uuid}/originals/{sha}/合同.txt", raw)
        so = models.StoredObject(
            id=uuid.uuid4(), case_id=case_uuid, sha256=stored.sha256,
            size=stored.size, relative_path=stored.relative_path,
        )
        db.add(so)
        mat = models.Material(
            id=uuid.uuid4(), case_id=case_uuid, intake_item_id=item.id,
            display_name="供货合同.txt",
        )
        db.add(mat)
        db.flush()
        fv = models.FileVersion(
            id=uuid.uuid4(), case_id=case_uuid, material_id=mat.id,
            stored_object_id=so.id, kind="original",
        )
        db.add(fv)
        db.flush()
        mat.original_file_version_id = fv.id
        run = models.ParseRun(
            id=uuid.uuid4(), case_id=case_uuid, file_version_id=fv.id,
            sequence=1, status="complete", parser_version="test-1",
        )
        db.add(run)
        db.flush()
        fv.active_parse_run_id = run.id
        unit = models.ParseUnit(
            id=uuid.uuid4(), case_id=case_uuid, parse_run_id=run.id,
            unit_key="page:2", status="extracted",
        )
        db.add(unit)
        db.flush()
        seg = models.Segment(
            id=uuid.uuid4(), case_id=case_uuid, parse_run_id=run.id,
            parse_unit_id=unit.id, locator={"page": 2, "unit_key": "page:2"},
            text="货款 100,000.00 元", normalized_text="货款 100,000.00 元",
        )
        db.add(seg)
        db.flush()
        ev = models.ExactValue(
            id=uuid.uuid4(), case_id=case_uuid, segment_id=seg.id,
            kind="amount", raw_text="100,000.00",
        )
        ent = models.CaseEntity(
            id=uuid.uuid4(), case_id=case_uuid, kind="organization",
            name="北京鼎新科技有限公司", created_by="human", updated_by="human",
        )
        db.add_all([ev, ent])

        # 他案材料，验证跨案拒绝
        intake_o = models.Intake(
            id=uuid.uuid4(), case_id=other_uuid, request_key=uuid.uuid4().hex,
            source_label="TEST-ONLY", source_root="/tmp",
        )
        db.add(intake_o)
        item_o = models.IntakeItem(
            id=uuid.uuid4(), case_id=other_uuid, intake_id=intake_o.id,
            relative_source="乙.txt", status="ready",
        )
        db.add(item_o)
        mat_o = models.Material(
            id=uuid.uuid4(), case_id=other_uuid, intake_item_id=item_o.id,
            display_name="乙案材料.txt",
        )
        db.add(mat_o)
        db.commit()
        return mat.id, mat_o.id

    mat_id, mat_other_id = _seed_exact_and_entity()

    doc = "原告北京鼎新科技有限公司主张被告支付货款 100,000.00 元。"
    scan_resp = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": doc},
    )
    assert scan_resp.status_code == 200, scan_resp.text
    scanned = scan_resp.json()
    assert scanned["pending_count"] == 2
    kinds = {link["anchor_kind"]: link for link in scanned["links"]}
    assert set(kinds.keys()) == {"entity", "number"}
    assert kinds["number"]["target_material_id"] == str(mat_id)
    assert kinds["number"]["page_no"] == 2

    # 幂等复扫不会产生重复记录
    rescan = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": doc},
    )
    assert rescan.status_code == 200
    assert len(rescan.json()["links"]) == 2

    # 更新确认 + 陈旧 CAS 409
    target = rescan.json()["links"][0]
    confirmed = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{target['id']}",
        json={
            "case_id": case_id,
            "link_id": target["id"],
            "expected_revision": target["revision"],
            "status": "confirmed",
            "note": "核对无误",
        },
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["confirmed_count"] == 1

    stale = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{target['id']}",
        json={
            "case_id": case_id,
            "link_id": target["id"],
            "expected_revision": 0,
            "status": "rejected",
        },
    )
    assert stale.status_code == 409

    # 跨案 target_material_id 必须被拒
    bad = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id,
            "anchor_text": "支付货款",
            "anchor_kind": "legal_relation",
            "char_start": 16,
            "char_end": 20,
            "target_material_id": str(mat_other_id),
        },
    )
    assert bad.status_code == 404
    assert bad.json()["code"] == "case_mismatch"

    # 人工创建法律关系锚点并删除
    manual = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id,
            "anchor_text": "主张被告支付货款",
            "anchor_kind": "legal_relation",
            "char_start": 14,
            "char_end": 22,
            "target_material_id": str(mat_id),
            "page_no": 2,
            "bbox": {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.1},
        },
    )
    assert manual.status_code == 200
    created_link = next(l for l in manual.json()["links"] if l["anchor_kind"] == "legal_relation")
    assert created_link["origin"] == "human"
    assert created_link["status"] == "confirmed"

    rem = client.post(
        f"/api/v1/cases/{case_id}/review-links/{created_link['id']}/remove",
        json={"case_id": case_id, "link_id": created_link["id"], "expected_revision": 0},
    )
    assert rem.status_code == 200

    # 归档后只读
    ov = _overview(client, case_id)
    assert client.post(
        f"/api/v1/cases/{case_id}/archive",
        json={"case_id": case_id, "expected_revision": ov["revision"]},
    ).status_code == 200
    assert client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": doc},
    ).status_code == 422

    ops = set(
        db.execute(
            select(models.AuditEvent.operation).where(models.AuditEvent.case_id == case_uuid)
        ).scalars().all()
    )
    assert {
        "review_link.scan",
        "review_link.create",
        "review_link.update",
        "review_link.remove",
    } <= ops


def test_review_workbench_mcp_tools_enforce_case_guard():
    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for name in ("list_review_links", "add_review_link"):
        assert getattr(tools[name].fn, "__case_guard__", False) is True
    with pytest.raises(WorkbenchError) as exc:
        tools["list_review_links"].fn(case_id=str(uuid.uuid4()))
    assert exc.value.code is ErrorCode.FORBIDDEN
