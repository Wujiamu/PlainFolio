"""Evidence × Proposition 2D matrix HTTP, gap detection, CSV & MCP @case_guard tests (0011)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from legal_workbench import evidence_catalog, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import AddEvidenceGroupInput, AddEvidenceItemInput

from .factories import (build_material, create_file_version, create_intake,
                        create_intake_item, create_material, create_stored_object)
from .graph_factories import build_segment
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


def test_evidence_matrix_hides_removed_item_cells_and_restores(client):
    """软删除证据条目后，矩阵的行/格/指标/CSV 都只计可见条目；撤销目录删除后恢复。"""
    case_id = new_case(client, "TEST-ONLY 矩阵删除条目")

    # 通过正常 REST 创建证据组、条目、命题和格。
    group = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/groups",
        json={"case_id": case_id, "title": "TEST-ONLY 合同组"},
    )
    assert group.status_code == 200, group.text
    gid = group.json()["groups"][0]["id"]

    item = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/items",
        json={"case_id": case_id, "group_id": gid, "title": "TEST-ONLY 合同文本"},
    )
    assert item.status_code == 200, item.text
    ev = next(row for row in item.json()["items"] if row["group_id"] == gid)
    ev_id = ev["id"]
    ev_rev = ev["revision"]

    prop = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/propositions",
        json={"case_id": case_id, "title": "合同成立"},
    )
    assert prop.status_code == 200, prop.text
    prop_id = prop.json()["propositions"][0]["id"]

    cell = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": prop_id,
            "evidence_item_id": ev_id,
            "strength": "isolated",
        },
    )
    assert cell.status_code == 200, cell.text
    before = cell.json()
    assert [r["target_id"] for r in before["rows"] if r["target_kind"] == "evidence_item"] == [ev_id]
    assert len(before["cells"]) == 1
    assert before["cells"][0]["evidence_item_id"] == ev_id
    assert prop_id in before["isolated_proposition_ids"]
    assert prop_id not in before["blank_proposition_ids"]

    csv_before = client.get(f"/api/v1/cases/{case_id}/evidence-matrix/export")
    assert csv_before.status_code == 200
    assert "孤证" in csv_before.content.decode("utf-8-sig")

    # 软删除证据条目：历史格保留在库中，供目录撤销恢复。
    removed = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/items/{ev_id}/remove",
        json={"case_id": case_id, "item_id": ev_id, "expected_revision": ev_rev},
    )
    assert removed.status_code == 200, removed.text
    change_id = removed.json()["last_change_id"]
    assert change_id is not None

    # 响应中不得再出现该条目行/格；命题回到空白，不再算孤证或反驳。
    hidden = client.get(f"/api/v1/cases/{case_id}/evidence-matrix")
    assert hidden.status_code == 200
    hidden_body = hidden.json()
    assert all(
        r["target_id"] != ev_id
        for r in hidden_body["rows"]
        if r["target_kind"] == "evidence_item"
    )
    assert hidden_body["cells"] == []
    assert prop_id in hidden_body["blank_proposition_ids"]
    assert prop_id not in hidden_body["isolated_proposition_ids"]
    assert prop_id not in hidden_body["rebutted_proposition_ids"]

    csv_hidden = client.get(f"/api/v1/cases/{case_id}/evidence-matrix/export")
    assert csv_hidden.status_code == 200
    assert "孤证" not in csv_hidden.content.decode("utf-8-sig")

    # 目录撤销删除后，历史格随可见条目重新出现。
    reverted = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/changes/{change_id}/revert",
        json={"case_id": case_id, "change_id": change_id},
    )
    assert reverted.status_code == 200, reverted.text

    restored = client.get(f"/api/v1/cases/{case_id}/evidence-matrix").json()
    assert any(
        r["target_id"] == ev_id
        for r in restored["rows"]
        if r["target_kind"] == "evidence_item"
    )
    assert len(restored["cells"]) == 1
    assert restored["cells"][0]["evidence_item_id"] == ev_id
    assert prop_id in restored["isolated_proposition_ids"]


def _group_by_title(catalog: dict, title: str) -> dict:
    return next(row for row in catalog["groups"] if row["title"] == title)


def test_evidence_matrix_numbers_follow_catalog_and_hidden_item_write_rejected(client, db):
    """矩阵编号复用目录正式编号；已删分组中的隐藏条目不得写入格。"""
    case_id = new_case(client, "TEST-ONLY 矩阵编号跟随目录")

    first = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/groups",
        json={"case_id": case_id, "title": "TEST-ONLY 首组"},
    )
    assert first.status_code == 200, first.text
    first_id = _group_by_title(first.json(), "TEST-ONLY 首组")["id"]

    second = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/groups",
        json={"case_id": case_id, "title": "TEST-ONLY 次组"},
    )
    assert second.status_code == 200, second.text
    second_id = _group_by_title(second.json(), "TEST-ONLY 次组")["id"]

    item = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/items",
        json={"case_id": case_id, "group_id": second_id, "title": "TEST-ONLY 次组证据"},
    )
    assert item.status_code == 200, item.text
    ev = next(row for row in item.json()["items"] if row["group_id"] == second_id)
    ev_id, ev_rev = ev["id"], ev["revision"]

    prop = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/propositions",
        json={"case_id": case_id, "title": "合同成立"},
    )
    assert prop.status_code == 200, prop.text
    prop_id = prop.json()["propositions"][0]["id"]

    cell = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": prop_id,
            "evidence_item_id": ev_id,
            "strength": "direct",
        },
    )
    assert cell.status_code == 200, cell.text
    cell_row = cell.json()["cells"][0]
    assert cell_row["revision"] == 0

    # 目录给的是 证据2-1（第二组），矩阵与 CSV 必须一致。
    before = client.get(f"/api/v1/cases/{case_id}/evidence-matrix").json()
    assert next(r for r in before["rows"] if r["target_id"] == ev_id)["code"] == "证据2-1"
    csv_before = client.get(f"/api/v1/cases/{case_id}/evidence-matrix/export").content
    assert "证据2-1" in csv_before.decode("utf-8-sig")

    # 删除首个空组后，目录重排为 证据1-1；矩阵不得继续自算旧号。
    removed_group = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/groups/{first_id}/remove",
        json={"case_id": case_id, "group_id": first_id, "expected_revision": 0},
    )
    assert removed_group.status_code == 200, removed_group.text

    renumbered = client.get(f"/api/v1/cases/{case_id}/evidence-matrix").json()
    assert next(r for r in renumbered["rows"] if r["target_id"] == ev_id)["code"] == "证据1-1"
    csv_renumbered = client.get(
        f"/api/v1/cases/{case_id}/evidence-matrix/export"
    ).content.decode("utf-8-sig")
    assert "证据1-1" in csv_renumbered
    assert "证据2-1" not in csv_renumbered

    # 先删条目、再删空组，然后撤销条目删除：条目恢复但其分组仍已删除。
    removed_item = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/items/{ev_id}/remove",
        json={"case_id": case_id, "item_id": ev_id, "expected_revision": ev_rev},
    )
    assert removed_item.status_code == 200, removed_item.text
    item_change_id = removed_item.json()["last_change_id"]

    catalog = client.get(f"/api/v1/cases/{case_id}/evidence-catalog").json()
    group_rev = _group_by_title(catalog, "TEST-ONLY 次组")["revision"]
    removed_second = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/groups/{second_id}/remove",
        json={"case_id": case_id, "group_id": second_id, "expected_revision": group_rev},
    )
    assert removed_second.status_code == 200, removed_second.text
    group_change_id = removed_second.json()["last_change_id"]

    reverted = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/changes/{item_change_id}/revert",
        json={"case_id": case_id, "change_id": item_change_id},
    )
    assert reverted.status_code == 200, reverted.text

    hidden = client.get(f"/api/v1/cases/{case_id}/evidence-matrix").json()
    assert all(r["target_id"] != ev_id for r in hidden["rows"])
    assert hidden["cells"] == []

    rejected = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": prop_id,
            "evidence_item_id": ev_id,
            "strength": "rebutted",
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["code"] == "invalid_input"

    # 拒绝必须零副作用：既没有新增格，也没有改动原格。
    active_cells = db.execute(
        select(models.FactMatrixCell).where(
            models.FactMatrixCell.case_id == uuid.UUID(case_id),
            models.FactMatrixCell.removed_at.is_(None),
        )
    ).scalars().all()
    assert [(row.id, row.revision, row.strength) for row in active_cells] == [
        (uuid.UUID(cell_row["id"]), 0, "direct")
    ]

    # 恢复分组后，原格以相同 ID / 修订 / 指标回到矩阵，编号与 CSV 复现。
    restored_group = client.post(
        f"/api/v1/cases/{case_id}/evidence-catalog/changes/{group_change_id}/revert",
        json={"case_id": case_id, "change_id": group_change_id},
    )
    assert restored_group.status_code == 200, restored_group.text

    restored = client.get(f"/api/v1/cases/{case_id}/evidence-matrix").json()
    assert next(r for r in restored["rows"] if r["target_id"] == ev_id)["code"] == "证据1-1"
    assert len(restored["cells"]) == 1
    assert restored["cells"][0]["id"] == cell_row["id"]
    assert restored["cells"][0]["revision"] == 0
    assert restored["cells"][0]["strength"] == "direct"
    csv_restored = client.get(
        f"/api/v1/cases/{case_id}/evidence-matrix/export"
    ).content.decode("utf-8-sig")
    assert "证据1-1" in csv_restored
    assert "直接证明" in csv_restored


def test_evidence_matrix_mcp_guard():
    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for name in ("get_evidence_matrix", "add_matrix_proposition", "upsert_matrix_cell"):
        assert getattr(tools[name].fn, "__case_guard__", False) is True
    with pytest.raises(WorkbenchError) as exc:
        tools["get_evidence_matrix"].fn(case_id=str(uuid.uuid4()))
    assert exc.value.code is ErrorCode.FORBIDDEN


def test_matrix_cell_source_ref_validates_segment_material_and_legacy_note(client, db):
    case_id = new_case(client, "TEST-ONLY 矩阵引证甲")
    other_id = new_case(client, "TEST-ONLY 矩阵引证乙")
    case_uuid = uuid.UUID(case_id)
    other_uuid = uuid.UUID(other_id)

    mat_same = build_material(db, case_id=case_uuid)
    # 同案第二份材料（存储对象按 (case_id, sha256) 唯一，需换内容）。
    intake_id = create_intake(db, case_uuid)
    item_id = create_intake_item(db, case_uuid, intake_id, "虚构/第二份.txt")
    object_id = create_stored_object(db, case_uuid, content=b"TEST-ONLY second")
    mat_same2_id = create_material(db, case_uuid, item_id, "虚构第二份.txt")
    mat_same2_version = create_file_version(db, case_uuid, mat_same2_id, object_id)
    mat_other = build_material(db, case_id=other_uuid)
    seg_same = build_segment(
        db, case_id=case_uuid, material_id=mat_same["material_id"],
        file_version_id=mat_same["file_version_id"], text="TEST-ONLY 本案片段",
    )
    seg_same2 = build_segment(
        db, case_id=case_uuid, material_id=mat_same2_id,
        file_version_id=mat_same2_version, text="TEST-ONLY 同案另一材料片段",
    )
    seg_other = build_segment(
        db, case_id=other_uuid, material_id=mat_other["material_id"],
        file_version_id=mat_other["file_version_id"], text="TEST-ONLY 他案片段",
    )
    db.commit()

    prop = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/propositions",
        json={"case_id": case_id, "title": "引证待证事实"},
    )
    assert prop.status_code == 200, prop.text
    prop_id = prop.json()["propositions"][0]["id"]

    ok = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": prop_id,
            "material_id": str(mat_same["material_id"]),
            "strength": "direct",
            "source_ref": f"seg:{seg_same}",
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["cells"][0]["source_ref"] == f"seg:{seg_same}"

    # 跨案片段被拒，且不能把引文当成合法说明放行。
    cross = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": prop_id,
            "material_id": str(mat_same["material_id"]),
            "strength": "direct",
            "source_ref": f"seg:{seg_other}",
            "expected_revision": ok.json()["cells"][0]["revision"],
        },
    )
    assert cross.status_code == 404, cross.text
    assert cross.json()["code"] == "case_mismatch"

    # 已选材料时，片段必须来自该材料：同案另一材料的片段不能挂到本材料单元格。
    wrong_material = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": prop_id,
            "material_id": str(mat_same["material_id"]),
            "strength": "direct",
            "source_ref": f"seg:{seg_same2}",
            "expected_revision": ok.json()["cells"][0]["revision"],
        },
    )
    assert wrong_material.status_code == 404, wrong_material.text
    assert wrong_material.json()["code"] == "case_mismatch"

    # 旧式自由说明保留，不生成跳转。
    legacy = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells",
        json={
            "case_id": case_id,
            "proposition_id": prop_id,
            "material_id": str(mat_same2_id),
            "strength": "indirect",
            "source_ref": "庭审笔录第 5 页",
        },
    )
    assert legacy.status_code == 200, legacy.text
    assert any(c["source_ref"] == "庭审笔录第 5 页" for c in legacy.json()["cells"])
