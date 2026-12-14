"""Multi-track case fact timeline HTTP, service & MCP @case_guard tests (0011)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from legal_workbench import facts_timeline, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import CreateFactEventInput

from .factories import (build_material, create_file_version, create_intake,
                        create_intake_item, create_material, create_stored_object)
from .graph_factories import build_segment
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


def test_fact_event_amount_cents_is_strict_but_keeps_negative_values(client, db):
    case_id = new_case(client, "TEST-ONLY 事实金额严格")

    for bad in (True, False, 1.5, "100", 2**53, -(2**53)):
        resp = client.post(
            f"/api/v1/cases/{case_id}/fact-events",
            json={
                "case_id": case_id,
                "track": "fund",
                "occurred_on": "2026-10-01",
                "title": "非法金额",
                "amount_cents": bad,
            },
        )
        assert resp.status_code == 422, (bad, resp.text)

    # 既有业务允许负数（冲抵/退款），严格整数不应误伤历史合法负值。
    created = client.post(
        f"/api/v1/cases/{case_id}/fact-events",
        json={
            "case_id": case_id,
            "track": "fund",
            "occurred_on": "2026-10-02",
            "title": "退款冲抵",
            "amount_cents": -500000,
        },
    )
    assert created.status_code == 200, created.text
    ev = created.json()
    assert ev["amount_cents"] == -500000

    for bad in (True, 0.5, "1"):
        resp = client.patch(
            f"/api/v1/cases/{case_id}/fact-events/{ev['id']}",
            json={
                "case_id": case_id,
                "event_id": ev["id"],
                "expected_revision": ev["revision"],
                "amount_cents": bad,
            },
        )
        assert resp.status_code == 422, (bad, resp.text)

    updated = client.patch(
        f"/api/v1/cases/{case_id}/fact-events/{ev['id']}",
        json={
            "case_id": case_id,
            "event_id": ev["id"],
            "expected_revision": ev["revision"],
            "amount_cents": -750000,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["amount_cents"] == -750000


def test_fact_event_source_ref_validates_segments_and_keeps_legacy_notes(client, db):
    case_id = new_case(client, "TEST-ONLY 事实引证甲")
    other_id = new_case(client, "TEST-ONLY 事实引证乙")
    case_uuid = uuid.UUID(case_id)
    other_uuid = uuid.UUID(other_id)

    mat_same = build_material(db, case_id=case_uuid)
    # 同案第二份材料：存储对象按 (case_id, sha256) 唯一，必须换一份内容。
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

    def _create(**extra):
        return client.post(
            f"/api/v1/cases/{case_id}/fact-events",
            json={
                "case_id": case_id,
                "track": "contract",
                "occurred_on": "2026-10-03",
                "title": "引证测试",
                **extra,
            },
        )

    # 裸 UUID 与 seg:UUID 都按实际片段校验，并规范为 seg:UUID。
    for raw in (str(seg_same), f"seg:{seg_same}"):
        ok = _create(source_ref=raw, material_id=str(mat_same["material_id"]))
        assert ok.status_code == 200, (raw, ok.text)
        assert ok.json()["source_ref"] == str(seg_same)

    # 他案片段、不存在的片段一律拒绝，不能被当成有效引文。
    cross = _create(source_ref=f"seg:{seg_other}")
    assert cross.status_code == 404, cross.text
    assert cross.json()["code"] == "case_mismatch"
    assert _create(source_ref=str(seg_other)).status_code == 404
    assert _create(source_ref=f"seg:{uuid.uuid4()}").status_code == 404

    # 已选材料时，片段必须来自该材料。
    wrong_material = _create(
        source_ref=str(seg_same2), material_id=str(mat_same["material_id"])
    )
    assert wrong_material.status_code == 404, wrong_material.text
    assert wrong_material.json()["code"] == "case_mismatch"

    # 旧式自由说明原样保留，不生成虚假跳转。
    legacy = _create(source_ref="合同第 3 页第 2 段")
    assert legacy.status_code == 200, legacy.text
    assert legacy.json()["source_ref"] == "合同第 3 页第 2 段"

    # 形似引文但结构残缺（seg: 后不是 UUID）直接拒绝，避免留下死链。
    broken = _create(source_ref="seg:not-a-uuid")
    assert broken.status_code == 422, broken.text


def test_fact_event_source_ref_via_mcp_is_case_scoped(client, db, agent_access_open):
    case_id = new_case(client, "TEST-ONLY 事实引证MCP甲")
    other_id = new_case(client, "TEST-ONLY 事实引证MCP乙")
    other_uuid = uuid.UUID(other_id)

    mat_other = build_material(db, case_id=other_uuid)
    seg_other = build_segment(
        db, case_id=other_uuid, material_id=mat_other["material_id"],
        file_version_id=mat_other["file_version_id"], text="TEST-ONLY 他案片段",
    )
    db.commit()

    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    with pytest.raises(WorkbenchError) as exc:
        tools["add_fact_event"].fn(
            case_id=case_id,
            track="contract",
            occurred_on="2026-10-04",
            title="跨案引证",
            source_ref=f"seg:{seg_other}",
        )
    assert exc.value.code is ErrorCode.CASE_MISMATCH


def test_fact_event_source_ref_accepts_candidate_prefix(client, db):
    """日期候选的 seg:<uuid> 与保存后裸 UUID 必须互操作：入轨后可按 /sources 回读原文。"""
    from tests.graph_factories import build_segment

    case_id = new_case(client, "TEST-ONLY 事实出处归一")
    case_uuid = uuid.UUID(case_id)
    built = build_material(db, case_id=case_uuid)
    db.commit()
    segment_id = build_segment(
        db, case_id=case_uuid, material_id=built["material_id"],
        file_version_id=built["file_version_id"], text="TEST-ONLY 催告原文", page=4,
    )
    db.commit()

    created = client.post(
        f"/api/v1/cases/{case_id}/fact-events",
        json={
            "case_id": case_id,
            "track": "communication",
            "occurred_on": "2026-10-15",
            "title": "催告函送达",
            "material_id": str(built["material_id"]),
            "source_ref": f"seg:{segment_id}",
        },
    )
    assert created.status_code == 200, created.text
    event = created.json()
    # 落库只存裸片段 UUID，网页「查原文」与 MCP read_source 才可定位。
    assert event["source_ref"] == str(segment_id)

    read = client.get(f"/api/v1/cases/{case_id}/sources/{event['source_ref']}")
    assert read.status_code == 200, read.text
    assert read.json()["file_version_id"] == str(built["file_version_id"])
    assert read.json()["locator"]["page"] == 4
