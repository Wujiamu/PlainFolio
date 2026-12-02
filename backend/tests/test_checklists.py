"""Stage checklists HTTP, service & MCP @case_guard tests (0010, TEST-ONLY)."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from legal_workbench import checklists, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError

from .factories import build_material
from .test_api import new_case


def _overview(client, case_id: str) -> dict:
    resp = client.get(f"/api/v1/cases/{case_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_checklist_lifecycle_cas_cross_case_material_and_alerts(client, db):
    case_id = new_case(client, "TEST-ONLY 阶段核查甲")
    other_case_id = new_case(client, "TEST-ONLY 阶段核查乙")
    case_uuid = uuid.UUID(case_id)
    other_uuid = uuid.UUID(other_case_id)

    mat_same = build_material(db, case_id=case_uuid)
    mat_other = build_material(db, case_id=other_uuid)
    db.commit()

    listed = client.get(f"/api/v1/cases/{case_id}/checklists")
    assert listed.status_code == 200, listed.text
    assert listed.json()["checklists"] == []
    assert any(t["stage_key"] == "filing" for t in listed.json()["templates"])

    today = checklists._local_today()
    due = (today + timedelta(days=2)).isoformat()
    init_resp = client.post(
        f"/api/v1/cases/{case_id}/checklists/init",
        json={"case_id": case_id, "stage_key": "filing", "due_date": due},
    )
    assert init_resp.status_code == 200, init_resp.text
    cl = init_resp.json()
    assert cl["stage_key"] == "filing"
    assert len(cl["items"]) >= 3

    # 跨案材料绑定必须被拒（404 case_mismatch）
    first_item = cl["items"][0]
    bad_mat = client.patch(
        f"/api/v1/cases/{case_id}/checklists/{cl['id']}/items/{first_item['id']}",
        json={
            "case_id": case_id,
            "checklist_id": cl["id"],
            "item_id": first_item["id"],
            "expected_revision": first_item["revision"],
            "linked_material_id": str(mat_other["material_id"]),
        },
    )
    assert bad_mat.status_code == 404, bad_mat.text
    assert bad_mat.json()["code"] == "case_mismatch"

    # 3 天内告警应触发，并带上 case_title 与未完成必交标题
    case_alerts = client.get(f"/api/v1/cases/{case_id}/alerts")
    assert case_alerts.status_code == 200, case_alerts.text
    alerts_data = case_alerts.json()["alerts"]
    assert len(alerts_data) == 1
    assert alerts_data[0]["tier"] == "due_3d"
    assert alerts_data[0]["case_title"] == "TEST-ONLY 阶段核查甲"
    assert alerts_data[0]["pending_required_count"] >= 1

    dash_alerts = client.get("/api/v1/dashboard/alerts")
    assert dash_alerts.status_code == 200, dash_alerts.text
    assert any(a["checklist_id"] == cl["id"] for a in dash_alerts.json()["alerts"])

    # 更新第 1 项为 ready + 绑定本案材料，验证 revision 自增与陈旧版本 409
    updated_resp = client.patch(
        f"/api/v1/cases/{case_id}/checklists/{cl['id']}/items/{first_item['id']}",
        json={
            "case_id": case_id,
            "checklist_id": cl["id"],
            "item_id": first_item["id"],
            "expected_revision": first_item["revision"],
            "status": "ready",
            "linked_material_id": str(mat_same["material_id"]),
            "note": "已盖章确认",
        },
    )
    assert updated_resp.status_code == 200, updated_resp.text
    updated_item = next(i for i in updated_resp.json()["items"] if i["id"] == first_item["id"])
    assert updated_item["status"] == "ready"
    assert updated_item["linked_material_id"] == str(mat_same["material_id"])
    assert updated_item["revision"] == first_item["revision"] + 1

    stale_resp = client.patch(
        f"/api/v1/cases/{case_id}/checklists/{cl['id']}/items/{first_item['id']}",
        json={
            "case_id": case_id,
            "checklist_id": cl["id"],
            "item_id": first_item["id"],
            "expected_revision": first_item["revision"],
            "status": "pending",
        },
    )
    assert stale_resp.status_code == 409, stale_resp.text
    assert stale_resp.json()["code"] == "conflict"

    # 把其余必交项全部置为 ready / not_applicable 后告警自动消除
    current = updated_resp.json()
    for item in current["items"]:
        if item["required"] and item["status"] == "pending":
            r = client.patch(
                f"/api/v1/cases/{case_id}/checklists/{cl['id']}/items/{item['id']}",
                json={
                    "case_id": case_id,
                    "checklist_id": cl["id"],
                    "item_id": item["id"],
                    "expected_revision": item["revision"],
                    "status": "ready",
                },
            )
            assert r.status_code == 200, r.text

    cleared = client.get(f"/api/v1/cases/{case_id}/alerts")
    assert cleared.status_code == 200
    assert cleared.json()["alerts"] == []

    # 软删除非必交/某一项
    latest = client.get(f"/api/v1/cases/{case_id}/checklists").json()["checklists"][0]
    victim = latest["items"][-1]
    removed = client.post(
        f"/api/v1/cases/{case_id}/checklists/{cl['id']}/items/{victim['id']}/remove",
        json={
            "case_id": case_id,
            "checklist_id": cl["id"],
            "item_id": victim["id"],
            "expected_revision": victim["revision"],
        },
    )
    assert removed.status_code == 200, removed.text
    assert all(i["id"] != victim["id"] for i in removed.json()["items"])

    # 审计闭集检查
    ops = set(
        db.execute(
            select(models.AuditEvent.operation).where(models.AuditEvent.case_id == case_uuid)
        ).scalars().all()
    )
    assert {"checklist.create", "checklist.update_item", "checklist.remove_item"} <= ops


def test_checklist_archived_case_readonly(client):
    case_id = new_case(client, "TEST-ONLY 归档核查")
    cl = client.post(
        f"/api/v1/cases/{case_id}/checklists/init",
        json={"case_id": case_id, "stage_key": "filing"},
    ).json()
    ov = _overview(client, case_id)
    assert client.post(
        f"/api/v1/cases/{case_id}/archive",
        json={"case_id": case_id, "expected_revision": ov["revision"]},
    ).status_code == 200

    denied_init = client.post(
        f"/api/v1/cases/{case_id}/checklists/init",
        json={"case_id": case_id, "stage_key": "hearing"},
    )
    assert denied_init.status_code == 422
    assert denied_init.json()["code"] == "invalid_input"

    item = cl["items"][0]
    denied_upd = client.patch(
        f"/api/v1/cases/{case_id}/checklists/{cl['id']}/items/{item['id']}",
        json={
            "case_id": case_id,
            "checklist_id": cl["id"],
            "item_id": item["id"],
            "expected_revision": item["revision"],
            "status": "ready",
        },
    )
    assert denied_upd.status_code == 422


def test_checklist_mcp_tools_enforce_case_guard():
    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for name in ("list_case_checklists", "init_case_checklist", "update_checklist_item"):
        assert name in tools
        assert getattr(tools[name].fn, "__case_guard__", False) is True

    unauthorized_case = str(uuid.uuid4())
    with pytest.raises(WorkbenchError) as exc1:
        tools["list_case_checklists"].fn(case_id=unauthorized_case)
    assert exc1.value.code is ErrorCode.FORBIDDEN

    with pytest.raises(WorkbenchError) as exc2:
        tools["init_case_checklist"].fn(case_id=unauthorized_case, stage_key="filing")
    assert exc2.value.code is ErrorCode.FORBIDDEN
