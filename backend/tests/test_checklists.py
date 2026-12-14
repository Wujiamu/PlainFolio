"""Stage checklists HTTP, service & MCP @case_guard tests (0010, TEST-ONLY)."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from legal_workbench import checklists, mcp_server, models, progress
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import AddNodeInput, NodeChanges, NodeRevisionInput, UpdateNodeInput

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


# --- 节点日期作为期限来源（0.1.1 复审：progress_node_id 漏警） -----------------

def _add_node(db, case_id, title, *, date_end=None, state=None, kind="stage"):
    return progress.add_node(
        db,
        AddNodeInput(case_id=case_id, kind=kind, title=title,
                     date_end=date_end, state=state),
        actor="human", entry="local-web",
    )


def _node_of(snapshot, title):
    return next(n for n in snapshot.nodes if n.title == title)


def _init(client, case_id, stage_key, *, node_id=None, due=None, title=None):
    body = {"case_id": case_id, "stage_key": stage_key}
    if node_id is not None:
        body["progress_node_id"] = str(node_id)
    if due is not None:
        body["due_date"] = due.isoformat() if hasattr(due, "isoformat") else due
    if title is not None:
        body["title"] = title
    resp = client.post(f"/api/v1/cases/{case_id}/checklists/init", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _alerts_of(client, case_id):
    resp = client.get(f"/api/v1/cases/{case_id}/alerts")
    assert resp.status_code == 200, resp.text
    return resp.json()["alerts"]


def test_node_date_end_alerts_per_linked_node_not_first_200_or_title(client, db):
    """同案两个带日期节点各自借自己的 date_end；标题相同也不串。"""
    case_id = new_case(client, "TEST-ONLY 节点期限甲")
    case_uuid = uuid.UUID(case_id)
    today = checklists._local_today()

    first = _node_of(_add_node(db, case_uuid, "一审开庭", date_end=today + timedelta(days=2)),
                     "一审开庭")
    second = _node_of(_add_node(db, case_uuid, "二审开庭", date_end=today + timedelta(days=5)),
                      "二审开庭")

    cl_first = _init(client, case_id, "hearing", node_id=first.id, title="一审开庭")
    cl_second = _init(client, case_id, "hearing", node_id=second.id, title="二审开庭")

    alerts = {a["checklist_id"]: a for a in _alerts_of(client, case_id)}
    assert alerts[cl_first["id"]]["due_date"] == (today + timedelta(days=2)).isoformat()
    assert alerts[cl_first["id"]]["tier"] == "due_3d"
    assert alerts[cl_second["id"]]["due_date"] == (today + timedelta(days=5)).isoformat()
    assert alerts[cl_second["id"]]["tier"] == "due_7d"

    # 首页聚合也应同时看到两条，而不是只看到一条或按标题认错。
    dash = client.get("/api/v1/dashboard/alerts").json()["alerts"]
    dash_ids = {a["checklist_id"] for a in dash}
    assert {cl_first["id"], cl_second["id"]} <= dash_ids

    # 办结第一个节点：只撤掉它自己的告警；第二个节点与显式期限不受影响。
    progress.update_node(
        db,
        UpdateNodeInput(case_id=case_uuid, node_id=first.id, expected_revision=first.revision,
                        changes=NodeChanges(state="completed")),
        actor="human", entry="local-web",
    )
    remaining = {a["checklist_id"]: a for a in _alerts_of(client, case_id)}
    assert cl_first["id"] not in remaining
    assert remaining[cl_second["id"]]["due_date"] == (today + timedelta(days=5)).isoformat()

    # 改期：第二个节点的告警日期跟随节点 date_end，而不是停在旧值。
    latest_second = _node_of(progress.get_progress(db, case_uuid), "二审开庭")
    progress.update_node(
        db,
        UpdateNodeInput(case_id=case_uuid, node_id=second.id,
                        expected_revision=latest_second.revision,
                        changes=NodeChanges(date_end=today + timedelta(days=1))),
        actor="human", entry="local-web",
    )
    moved = {a["checklist_id"]: a for a in _alerts_of(client, case_id)}
    assert moved[cl_second["id"]]["due_date"] == (today + timedelta(days=1)).isoformat()
    assert moved[cl_second["id"]]["tier"] == "due_3d"

    # 删除第二个节点：不再借任何日期发告警。
    latest_second = _node_of(progress.get_progress(db, case_uuid), "二审开庭")
    progress.remove_node(
        db,
        NodeRevisionInput(case_id=case_uuid, node_id=second.id,
                          expected_revision=latest_second.revision),
        actor="human", entry="local-web",
    )
    assert _alerts_of(client, case_id) == []


def test_explicit_due_date_wins_over_node_date(client, db):
    case_id = new_case(client, "TEST-ONLY 显式期限优先")
    case_uuid = uuid.UUID(case_id)
    today = checklists._local_today()
    node = _node_of(_add_node(db, case_uuid, "一审开庭", date_end=today + timedelta(days=1)),
                    "一审开庭")
    cl = _init(client, case_id, "hearing", node_id=node.id,
               due=today + timedelta(days=30))
    assert _alerts_of(client, case_id) == []
    assert cl["due_date"] == (today + timedelta(days=30)).isoformat()


def test_node_title_alone_never_links_a_checklist(client, db):
    """没有 progress_node_id 时，同名标题不是主 ID：不借节点日期。"""
    case_id = new_case(client, "TEST-ONLY 标题不猜")
    case_uuid = uuid.UUID(case_id)
    today = checklists._local_today()
    _add_node(db, case_uuid, "一审开庭", date_end=today + timedelta(days=1))
    _init(client, case_id, "hearing", title="一审开庭")
    assert _alerts_of(client, case_id) == []


def test_two_nodes_sharing_a_title_alert_by_id_only(client, db):
    """两个同名节点各自借自己的 date_end；手工同名期限照常独立告警。"""
    case_id = new_case(client, "TEST-ONLY 同名节点")
    case_uuid = uuid.UUID(case_id)
    today = checklists._local_today()

    first_snap = _add_node(db, case_uuid, "开庭", date_end=today + timedelta(days=2))
    first = _node_of(first_snap, "开庭")
    second_snap = _add_node(db, case_uuid, "开庭", date_end=today + timedelta(days=6))
    second = next(n for n in second_snap.nodes if n.title == "开庭" and n.id != first.id)
    assert first.id != second.id

    cl_first = _init(client, case_id, "hearing", node_id=first.id, title="开庭")
    cl_second = _init(client, case_id, "hearing", node_id=second.id, title="开庭")
    alerts = {a["checklist_id"]: a for a in _alerts_of(client, case_id)}
    assert alerts[cl_first["id"]]["due_date"] == (today + timedelta(days=2)).isoformat()
    assert alerts[cl_second["id"]]["due_date"] == (today + timedelta(days=6)).isoformat()

    # 独立手工期限即使与节点同名，也仍然按自己的日期告警（不被节点顶替）。
    cl_manual = _init(client, case_id, "hearing", title="开庭",
                      due=today + timedelta(days=1))
    merged = {a["checklist_id"]: a for a in _alerts_of(client, case_id)}
    assert merged[cl_manual["id"]]["due_date"] == (today + timedelta(days=1)).isoformat()
    assert merged[cl_manual["id"]]["tier"] == "due_3d"
    assert merged[cl_first["id"]]["due_date"] == (today + timedelta(days=2)).isoformat()

    # 办结第一个节点：它自己的清单静默，且不回落命中同名的手工期限。
    progress.update_node(
        db,
        UpdateNodeInput(case_id=case_uuid, node_id=first.id, expected_revision=first.revision,
                        changes=NodeChanges(state="completed")),
        actor="human", entry="local-web",
    )
    after = {a["checklist_id"]: a for a in _alerts_of(client, case_id)}
    assert cl_first["id"] not in after
    assert after[cl_second["id"]]["due_date"] == (today + timedelta(days=6)).isoformat()
    assert after[cl_manual["id"]]["due_date"] == (today + timedelta(days=1)).isoformat()


def test_checklist_routes_follow_the_progress_module_switch(client, monkeypatch):
    case_id = new_case(client, "TEST-ONLY 模块门禁")
    monkeypatch.setenv("LWB_ENABLED_MODULES", "core")
    for path in ("checklists", "alerts"):
        resp = client.get(f"/api/v1/cases/{case_id}/{path}")
        assert resp.status_code == 404, resp.text
        assert resp.json()["code"] == "not_found"
        assert "progress" in resp.json()["message"]
    # 独立案件期限看板仍属核心，不随 progress 关闭。
    assert client.get("/api/v1/dashboard/deadlines").status_code == 200

    monkeypatch.setenv("LWB_ENABLED_MODULES", "all")
    assert client.get(f"/api/v1/cases/{case_id}/checklists").status_code == 200
    assert client.get(f"/api/v1/cases/{case_id}/alerts").status_code == 200
