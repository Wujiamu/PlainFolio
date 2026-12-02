"""Evidence × Proposition 2D matrix HTTP, gap detection, CSV & MCP @case_guard tests (0011)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from legal_workbench import evidence_catalog, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import AddEvidenceGroupInput, AddEvidenceItemInput

from .factories import build_material
from .test_api import new_case


def _overview(client, case_id: str) -> dict:
    resp = client.get(f"/api/v1/cases/{case_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_evidence_matrix_gaps_csv_cross_case_and_archive(client, db):
    case_id = new_case(client, "TEST-ONLY 矩阵甲")
    other_id = new_case(client, "TEST-ONLY 矩阵乙")
    case_uuid = uuid.UUID(case_id)
    other_uuid = uuid.UUID(other_id)

    mat1 = build_material(db, case_id=case_uuid)
    mat_other = build_material(db, case_id=other_uuid)
    db.commit()

    ws = evidence_catalog.add_group(
        db, AddEvidenceGroupInput(case_id=case_uuid, title="合同证据组"),
        actor="human", entry="local-web",
    )
    gid = ws.groups[0].id
    ws = evidence_catalog.add_item(
        db, AddEvidenceItemInput(case_id=case_uuid, group_id=gid, title="=EV_ITEM"),
        actor="human", entry="local-web",
    )
    ev_id = ws.items[0].id
    db.rollback()

    # 添加两列待证事实
    r1 = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/propositions",
        json={"case_id": case_id, "title": "合同成立"},
    )
    assert r1.status_code == 200, r1.text
    r2 = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/propositions",
        json={"case_id": case_id, "title": "履行交付"},
    )
    assert r2.status_code == 200, r2.text
    m = r2.json()
    p1 = m["propositions"][0]["id"]
    p2 = m["propositions"][1]["id"]
    assert set(m["blank_proposition_ids"]) == {p1, p2}

    # 跨案材料绑定必须被拒
    bad = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": p1,
            "material_id": str(mat_other["material_id"]),
            "strength": "direct",
        },
    )
    assert bad.status_code == 404
    assert bad.json()["code"] == "case_mismatch"

    # p1 放 1 个孤证单元格；p2 保留空白；再给 p1 上另一 material 标为 rebutted
    c1 = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": p1,
            "evidence_item_id": str(ev_id),
            "strength": "isolated",
            "note": "=MALICIOUS_CELL",
        },
    )
    assert c1.status_code == 200, c1.text
    m1 = c1.json()
    assert p1 in m1["isolated_proposition_ids"]
    assert p2 in m1["blank_proposition_ids"]

    c2 = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": p1,
            "material_id": str(mat1["material_id"]),
            "strength": "rebutted",
        },
    )
    assert c2.status_code == 200
    assert p1 in c2.json()["rebutted_proposition_ids"]

    # CSV 导出防公式注入
    csv_resp = client.get(f"/api/v1/cases/{case_id}/evidence-matrix/export")
    assert csv_resp.status_code == 200
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "'=EV_ITEM" in csv_text
    assert "'=MALICIOUS_CELL" not in csv_text  # prefixed with 孤证（=MALICIOUS_CELL）, starts with 孤

    # 移除一个单元格（CAS）
    cell_id = c2.json()["cells"][0]["id"]
    cell_rev = c2.json()["cells"][0]["revision"]
    rem = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells/{cell_id}/remove",
        json={"case_id": case_id, "cell_id": cell_id, "expected_revision": cell_rev},
    )
    assert rem.status_code == 200, rem.text

    # 已删除单元格若仍携带旧 expected_revision，不得静默重建，必须返回 409 冲突
    stale_upsert = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": p1,
            "evidence_item_id": str(ev_id),
            "strength": "direct",
            "expected_revision": cell_rev,
        },
    )
    assert stale_upsert.status_code == 409, stale_upsert.text

    # 归档只读
    ov = _overview(client, case_id)
    assert client.post(
        f"/api/v1/cases/{case_id}/archive",
        json={"case_id": case_id, "expected_revision": ov["revision"]},
    ).status_code == 200
    assert client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/propositions",
        json={"case_id": case_id, "title": "归档后新增"},
    ).status_code == 422

    ops = set(
        db.execute(
            select(models.AuditEvent.operation).where(models.AuditEvent.case_id == case_uuid)
        ).scalars().all()
    )
    assert {"fact_matrix.add_proposition", "fact_matrix.upsert_cell", "fact_matrix.remove_cell"} <= ops


def test_evidence_matrix_mcp_guard():
    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for name in ("get_evidence_matrix", "add_matrix_proposition", "upsert_matrix_cell"):
        assert getattr(tools[name].fn, "__case_guard__", False) is True
    with pytest.raises(WorkbenchError) as exc:
        tools["get_evidence_matrix"].fn(case_id=str(uuid.uuid4()))
    assert exc.value.code is ErrorCode.FORBIDDEN
