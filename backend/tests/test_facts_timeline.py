"""Multi-track case fact timeline HTTP, service & MCP @case_guard tests (0011)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from legal_workbench import facts_timeline, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError

from .factories import build_material
from .test_api import new_case


def _overview(client, case_id: str) -> dict:
    resp = client.get(f"/api/v1/cases/{case_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_fact_timeline_crud_cas_cross_case_and_audit(client, db):
    case_id = new_case(client, "TEST-ONLY 事实时间线甲")
    other_id = new_case(client, "TEST-ONLY 事实时间线乙")
    case_uuid = uuid.UUID(case_id)
    other_uuid = uuid.UUID(other_id)

    mat_same = build_material(db, case_id=case_uuid)
    mat_other = build_material(db, case_id=other_uuid)
    db.commit()

    bad = client.post(
        f"/api/v1/cases/{case_id}/fact-events",
        json={
            "case_id": case_id,
            "track": "contract",
            "occurred_on": "2026-10-01",
            "title": "串案材料应拒",
            "material_id": str(mat_other["material_id"]),
        },
    )
    assert bad.status_code == 404, bad.text
    assert bad.json()["code"] == "case_mismatch"

    created = client.post(
        f"/api/v1/cases/{case_id}/fact-events",
        json={
            "case_id": case_id,
            "track": "contract",
            "occurred_on": "2026-10-01",
            "title": "签订供货合同",
            "amount_cents": 500000,
            "currency": "cny",
            "material_id": str(mat_same["material_id"]),
        },
    )
    assert created.status_code == 200, created.text
    ev = created.json()
    assert ev["currency"] == "CNY"
    assert ev["review_state"] == "confirmed"
    assert ev["revision"] == 0

    listed = client.get(f"/api/v1/cases/{case_id}/fact-events", params={"track": "contract"})
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["events"]) == 1

    upd = client.patch(
        f"/api/v1/cases/{case_id}/fact-events/{ev['id']}",
        json={
            "case_id": case_id,
            "event_id": ev["id"],
            "expected_revision": ev["revision"],
            "title": "签订供货合同（补充条款）",
        },
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["revision"] == 1

    stale = client.patch(
        f"/api/v1/cases/{case_id}/fact-events/{ev['id']}",
        json={
            "case_id": case_id,
            "event_id": ev["id"],
            "expected_revision": 0,
            "title": "陈旧修改",
        },
    )
    assert stale.status_code == 409, stale.text

    rem = client.post(
        f"/api/v1/cases/{case_id}/fact-events/{ev['id']}/remove",
        json={"case_id": case_id, "event_id": ev["id"], "expected_revision": 1},
    )
    assert rem.status_code == 200, rem.text
    assert client.get(f"/api/v1/cases/{case_id}/fact-events").json()["events"] == []

    # 归档只读保护
    ov = _overview(client, case_id)
    assert client.post(
        f"/api/v1/cases/{case_id}/archive",
        json={"case_id": case_id, "expected_revision": ov["revision"]},
    ).status_code == 200
    denied = client.post(
        f"/api/v1/cases/{case_id}/fact-events",
        json={
            "case_id": case_id,
            "track": "fund",
            "occurred_on": "2026-10-05",
            "title": "归档后写入",
        },
    )
    assert denied.status_code == 422

    ops = set(
        db.execute(
            select(models.AuditEvent.operation).where(models.AuditEvent.case_id == case_uuid)
        ).scalars().all()
    )
    assert {"fact_event.create", "fact_event.update", "fact_event.remove"} <= ops


def test_fact_timeline_agent_pending_and_mcp_guard(client, db):
    from legal_workbench.schemas import CreateFactEventInput

    case_id = new_case(client, "TEST-ONLY 事实时间线Agent")
    out = facts_timeline.create_event(
        db,
        CreateFactEventInput(
            case_id=uuid.UUID(case_id),
            track="communication",
            occurred_on="2026-10-12",  # type: ignore[arg-type]
            title="微信催款记录",
        ),
        actor="agent",
    )
    assert out.review_state == "pending"

    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for name in ("list_fact_events", "add_fact_event"):
        assert getattr(tools[name].fn, "__case_guard__", False) is True
    with pytest.raises(WorkbenchError) as exc:
        tools["list_fact_events"].fn(case_id=str(uuid.uuid4()))
    assert exc.value.code is ErrorCode.FORBIDDEN
