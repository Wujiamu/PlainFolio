"""Agent 矩阵写入必须先经承办人确认（0014_matrix_agent_proposals）。

覆盖真实入口：MCP 工具（actor=agent）提案 → 网页 HTTP 接受/驳回；正式矩阵、
缺口统计与 CSV 只在接受后变化。全部 TEST-ONLY 合成数据，真实 PostgreSQL。
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from legal_workbench import evidence_catalog, evidence_matrix, mcp_server, models
from legal_workbench.db import get_session_factory
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import AddEvidenceGroupInput, AddEvidenceItemInput

from .factories import build_material
from .graph_factories import build_segment
from .test_api import new_case

pytestmark = pytest.mark.usefixtures("agent_access_open")


def _matrix(client, case_id: str) -> dict:
    resp = client.get(f"/api/v1/cases/{case_id}/evidence-matrix")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _seed(client, db, title="TEST-ONLY 矩阵提案"):
    """一列待证事实 + 一个证据条目 + 一条案卷材料 + 一个真实片段。"""
    case_id = new_case(client, title)
    case_uuid = uuid.UUID(case_id)
    mat = build_material(db, case_id=case_uuid)
    segment_id = build_segment(
        db, case_id=case_uuid, material_id=mat["material_id"],
        file_version_id=mat["file_version_id"], text="TEST-ONLY 合同正文")
    db.commit()

    ws = evidence_catalog.add_group(
        db, AddEvidenceGroupInput(case_id=case_uuid, title="合同证据组"),
        actor="human", entry="local-web",
    )
    ws = evidence_catalog.add_item(
        db, AddEvidenceItemInput(case_id=case_uuid, group_id=ws.groups[0].id, title="供货合同"),
        actor="human", entry="local-web",
    )
    ev_id = str(ws.items[0].id)
    db.rollback()

    created = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/propositions",
                          json={"case_id": case_id, "title": "合同成立"})
    assert created.status_code == 200, created.text
    prop_id = created.json()["propositions"][0]["id"]
    return case_id, prop_id, ev_id, str(segment_id)


def _pending(matrix: dict) -> list[dict]:
    return matrix["pending_proposals"]


def test_agent_proposal_does_not_touch_official_matrix(client, db):
    case_id, prop_id, ev_id, _ = _seed(client, db)

    result = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "direct", evidence_item_id=ev_id, note="=AGENT_NOTE",
    )
    assert result["cells"] == []
    assert result["pending_count"] == 1
    proposal = _pending(result)[0]
    assert proposal["actor"] == "agent" and proposal["entry"] == "mcp"
    assert proposal["kind"] == "cell" and proposal["status"] == "pending"
    assert proposal["payload"]["strength"] == "direct"
    assert proposal["target_snapshot"] is None

    # 正式矩阵与缺口统计不变，CSV 也不含提案内容。
    official = _matrix(client, case_id)
    assert official["cells"] == []
    assert official["blank_proposition_ids"] == [prop_id]
    csv_text = client.get(f"/api/v1/cases/{case_id}/evidence-matrix/export").content.decode("utf-8-sig")
    assert "AGENT_NOTE" not in csv_text


def test_agent_proposition_proposal_is_pending_only(client, db):
    case_id, prop_id, _, _ = _seed(client, db)
    result = mcp_server.add_matrix_proposition(case_id, "被告已收货未付款", "交付")
    assert [p["title"] for p in result["propositions"]] == ["合同成立"]
    assert result["pending_count"] == 1
    proposal = _pending(result)[0]
    assert proposal["kind"] == "proposition"
    assert proposal["payload"]["title"] == "被告已收货未付款"
    assert _matrix(client, case_id)["propositions"][0]["id"] == prop_id


def test_human_accept_writes_matrix_and_statistics(client, db):
    case_id, prop_id, ev_id, _ = _seed(client, db)
    pending = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "isolated", evidence_item_id=ev_id, note="孤证待补",
    )["pending_proposals"][0]

    accepted = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{pending['id']}/accept",
        json={"case_id": case_id, "proposal_id": pending["id"]},
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["pending_proposals"] == [] and body["pending_count"] == 0
    assert len(body["cells"]) == 1
    cell = body["cells"][0]
    assert cell["strength"] == "isolated" and cell["note"] == "孤证待补"
    assert body["isolated_proposition_ids"] == [prop_id]
    assert body["blank_proposition_ids"] == []
    csv_text = client.get(f"/api/v1/cases/{case_id}/evidence-matrix/export").content.decode("utf-8-sig")
    assert "孤证" in csv_text

    # 重复接受：已处理，不二次写入。
    again = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{pending['id']}/accept",
        json={"case_id": case_id, "proposal_id": pending["id"]},
    )
    assert again.status_code == 409 and again.json()["code"] == "conflict"
    assert len(_matrix(client, case_id)["cells"]) == 1


def test_accept_rejects_stale_proposal_without_overwrite(client, db):
    case_id, prop_id, ev_id, _ = _seed(client, db)
    # 先由人工建立正式格。
    created = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id,
        "evidence_item_id": ev_id, "strength": "indirect", "note": "人工初稿",
    })
    assert created.status_code == 200, created.text
    cell = created.json()["cells"][0]

    pending = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "direct", evidence_item_id=ev_id,
        note="Agent 修订", expected_revision=cell["revision"],
    )["pending_proposals"][0]
    assert pending["target_snapshot"]["revision"] == cell["revision"]

    # 人工在提案之后又改了一次：提案过期。
    updated = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id, "evidence_item_id": ev_id,
        "strength": "isolated", "note": "人工最终稿", "expected_revision": cell["revision"],
    })
    assert updated.status_code == 200, updated.text

    stale = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{pending['id']}/accept",
        json={"case_id": case_id, "proposal_id": pending["id"]},
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "conflict"
    body = _matrix(client, case_id)
    assert body["cells"][0]["strength"] == "isolated"
    assert body["cells"][0]["note"] == "人工最终稿"
    assert body["pending_count"] == 1  # 提案仍在，等待驳回

    rejected = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{pending['id']}/reject",
        json={"case_id": case_id, "proposal_id": pending["id"]},
    )
    assert rejected.status_code == 200
    assert rejected.json()["pending_count"] == 0
    assert rejected.json()["cells"][0]["note"] == "人工最终稿"


def test_accept_rejects_proposal_whose_cell_was_deleted(client, db):
    case_id, prop_id, ev_id, _ = _seed(client, db)
    created = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id,
        "evidence_item_id": ev_id, "strength": "indirect",
    }).json()
    cell = created["cells"][0]
    pending = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "direct", evidence_item_id=ev_id,
        expected_revision=cell["revision"],
    )["pending_proposals"][0]

    removed = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/cells/{cell['id']}/remove",
        json={"case_id": case_id, "cell_id": cell["id"], "expected_revision": cell["revision"]},
    )
    assert removed.status_code == 200

    stale = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{pending['id']}/accept",
        json={"case_id": case_id, "proposal_id": pending["id"]},
    )
    assert stale.status_code == 409, stale.text
    assert _matrix(client, case_id)["cells"] == []


def test_cross_case_proposal_is_rejected(client, db):
    case_a, prop_a, ev_a, _ = _seed(client, db, "TEST-ONLY 提案甲")
    case_b, _, _, _ = _seed(client, db, "TEST-ONLY 提案乙")
    pending = mcp_server.upsert_matrix_cell(
        case_a, prop_a, "direct", evidence_item_id=ev_a,
    )["pending_proposals"][0]

    # 路径与请求体一致，但提案属于他案：服务层归属守卫拒绝。
    cross = client.post(
        f"/api/v1/cases/{case_b}/evidence-matrix/proposals/{pending['id']}/accept",
        json={"case_id": case_b, "proposal_id": pending["id"]},
    )
    assert cross.status_code == 404 and cross.json()["code"] == "case_mismatch"
    # 路径与请求体不一致时先被入口拦截。
    mismatch = client.post(
        f"/api/v1/cases/{case_b}/evidence-matrix/proposals/{pending['id']}/accept",
        json={"case_id": case_a, "proposal_id": pending["id"]},
    )
    assert mismatch.status_code == 404 and mismatch.json()["code"] == "case_mismatch"
    assert _matrix(client, case_b)["cells"] == []
    assert _matrix(client, case_a)["cells"] == []


def test_omitted_note_and_source_ref_are_preserved(client, db):
    case_id, prop_id, ev_id, segment_id = _seed(client, db)
    created = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id, "evidence_item_id": ev_id,
        "strength": "indirect", "note": "原备注", "source_ref": segment_id,
    }).json()
    cell = created["cells"][0]

    # Agent 只改 strength，不提供 note/source_ref：提案里不应出现这两个字段。
    proposal = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "direct", evidence_item_id=ev_id,
        expected_revision=cell["revision"],
    )["pending_proposals"][0]
    assert set(proposal["payload"]) == {
        "proposition_id", "evidence_item_id", "material_id", "strength",
    }
    accepted = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{proposal['id']}/accept",
        json={"case_id": case_id, "proposal_id": proposal["id"]},
    )
    assert accepted.status_code == 200, accepted.text
    live = accepted.json()["cells"][0]
    assert live["strength"] == "direct"
    assert live["note"] == "原备注"
    assert live["source_ref"] == segment_id

    # 显式清空走 clear_note。
    cleared = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "direct", evidence_item_id=ev_id,
        expected_revision=live["revision"], clear_note=True,
    )["pending_proposals"][0]
    assert cleared["payload"]["note"] is None
    accepted = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{cleared['id']}/accept",
        json={"case_id": case_id, "proposal_id": cleared["id"]},
    ).json()
    assert accepted["cells"][0]["note"] is None
    assert accepted["cells"][0]["source_ref"] == segment_id


def test_source_ref_must_resolve_to_same_case_segment(client, db):
    """提交与接受都重新校验出处：跨案、不存在的片段被拒。"""
    case_id, prop_id, ev_id, segment_id = _seed(client, db, "TEST-ONLY 出处甲")
    other_case, _, _, other_segment = _seed(client, db, "TEST-ONLY 出处乙")

    # 跨案片段：提交阶段即被拒。
    with pytest.raises(WorkbenchError) as exc:
        mcp_server.upsert_matrix_cell(
            case_id, prop_id, "direct", evidence_item_id=ev_id, source_ref=other_segment)
    assert exc.value.code is ErrorCode.CASE_MISMATCH

    # 不存在的片段：拒绝而不是把它写成死跳转。
    with pytest.raises(WorkbenchError) as exc:
        mcp_server.upsert_matrix_cell(
            case_id, prop_id, "direct", evidence_item_id=ev_id, source_ref=str(uuid.uuid4()))
    assert exc.value.code is ErrorCode.NOT_FOUND

    # 合法同案片段：接受后原样写入。
    created = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id, "evidence_item_id": ev_id,
        "strength": "indirect", "source_ref": segment_id,
    })
    assert created.status_code == 200, created.text
    assert created.json()["cells"][0]["source_ref"] == segment_id
    assert _matrix(client, other_case)["cells"] == []


def test_existing_cell_requires_expected_revision(client, db):
    """既有格不提供 revision 时拒绝写入，不静默按当前 revision 覆盖；新建可省略。"""
    case_id, prop_id, ev_id, _ = _seed(client, db)
    created = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id,
        "evidence_item_id": ev_id, "strength": "indirect",
    })
    assert created.status_code == 200, created.text

    # 人工直接写入口：不带 revision 的既有格更新被拒。
    no_rev = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id,
        "evidence_item_id": ev_id, "strength": "direct",
    })
    assert no_rev.status_code == 422
    assert no_rev.json()["code"] == "invalid_input"

    # Agent 提交入口：既有格不带 revision 同样被拒。
    with pytest.raises(WorkbenchError) as exc:
        mcp_server.upsert_matrix_cell(case_id, prop_id, "rebutted", evidence_item_id=ev_id)
    assert exc.value.code is ErrorCode.INVALID_INPUT

    # 带正确 revision 则成功。
    ok = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id, "evidence_item_id": ev_id,
        "strength": "direct", "expected_revision": 0,
    })
    assert ok.status_code == 200, ok.text


def test_stale_expected_revision_is_rejected_at_proposal_time(client, db):
    case_id, prop_id, ev_id, _ = _seed(client, db)
    created = client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id,
        "evidence_item_id": ev_id, "strength": "indirect",
    }).json()
    cell = created["cells"][0]
    client.post(f"/api/v1/cases/{case_id}/evidence-matrix/cells", json={
        "case_id": case_id, "proposition_id": prop_id, "evidence_item_id": ev_id,
        "strength": "direct", "expected_revision": cell["revision"],
    })
    with pytest.raises(WorkbenchError) as exc:
        mcp_server.upsert_matrix_cell(
            case_id, prop_id, "rebutted", evidence_item_id=ev_id,
            expected_revision=cell["revision"],
        )
    assert exc.value.code is ErrorCode.CONFLICT


def test_accept_and_reject_are_human_only(client, db):
    case_id, prop_id, ev_id, _ = _seed(client, db)
    pending = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "direct", evidence_item_id=ev_id,
    )["pending_proposals"][0]

    session = get_session_factory()()
    try:
        with pytest.raises(WorkbenchError) as exc:
            evidence_matrix.accept_proposal(
                session, uuid.UUID(case_id), uuid.UUID(pending["id"]), actor="agent")
        assert exc.value.code is ErrorCode.FORBIDDEN
        with pytest.raises(WorkbenchError) as exc:
            evidence_matrix.reject_proposal(
                session, uuid.UUID(case_id), uuid.UUID(pending["id"]), actor="agent")
        assert exc.value.code is ErrorCode.FORBIDDEN
    finally:
        session.rollback()
        session.close()


def test_archived_case_blocks_proposal_and_accept(client, db):
    case_id, prop_id, ev_id, _ = _seed(client, db)
    pending = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "direct", evidence_item_id=ev_id,
    )["pending_proposals"][0]

    revision = client.get(f"/api/v1/cases/{case_id}").json()["revision"]
    assert client.post(f"/api/v1/cases/{case_id}/archive",
                       json={"case_id": case_id, "expected_revision": revision}).status_code == 200
    with pytest.raises(WorkbenchError) as exc:
        mcp_server.upsert_matrix_cell(case_id, prop_id, "direct", evidence_item_id=ev_id)
    assert exc.value.code is ErrorCode.INVALID_INPUT
    blocked = client.post(
        f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{pending['id']}/accept",
        json={"case_id": case_id, "proposal_id": pending["id"]},
    )
    assert blocked.status_code == 422


def test_audit_records_proposal_lifecycle(client, db):
    case_id, prop_id, ev_id, _ = _seed(client, db)
    pending = mcp_server.upsert_matrix_cell(
        case_id, prop_id, "direct", evidence_item_id=ev_id,
    )["pending_proposals"][0]
    client.post(f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{pending['id']}/accept",
                json={"case_id": case_id, "proposal_id": pending["id"]})
    second = mcp_server.add_matrix_proposition(case_id, "待驳回列")["pending_proposals"][0]
    client.post(f"/api/v1/cases/{case_id}/evidence-matrix/proposals/{second['id']}/reject",
                json={"case_id": case_id, "proposal_id": second["id"]})

    ops = set(db.execute(
        select(models.AuditEvent.operation).where(
            models.AuditEvent.case_id == uuid.UUID(case_id))
    ).scalars().all())
    assert {
        "fact_matrix.propose_cell", "fact_matrix.accept_proposal",
        "fact_matrix.propose_proposition", "fact_matrix.reject_proposal",
    } <= ops


def test_mcp_tool_schema_has_expected_revision():
    import asyncio

    async def schemas() -> dict[str, dict]:
        return {tool.name: tool.inputSchema for tool in await mcp_server.server.list_tools()}

    props = asyncio.run(schemas())["upsert_matrix_cell"]["properties"]
    assert "expected_revision" in props
    assert "clear_note" in props and "clear_source" in props
