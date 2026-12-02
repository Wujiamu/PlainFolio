"""Dispute-element tree HTTP, weak element detection, review & MCP @case_guard tests (0011)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from legal_workbench import dispute_tree, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import AddDisputeNodeInput

from .test_api import new_case


def _overview(client, case_id: str) -> dict:
    resp = client.get(f"/api/v1/cases/{case_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_dispute_tree_weak_detection_review_cas_and_archive(client, db):
    case_id = new_case(client, "TEST-ONLY 争点树甲")
    other_id = new_case(client, "TEST-ONLY 争点树乙")
    case_uuid = uuid.UUID(case_id)

    # 他案建一个根节点，验证跨案 parent_id 被拒
    other_root = client.post(
        f"/api/v1/cases/{other_id}/disputes/nodes",
        json={"case_id": other_id, "kind": "claim", "side": "ours", "title": "他案诉请"},
    ).json()["nodes"][0]["id"]

    bad_parent = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes",
        json={
            "case_id": case_id,
            "parent_id": other_root,
            "kind": "element",
            "side": "ours",
            "title": "串案要件",
        },
    )
    assert bad_parent.status_code == 404
    assert bad_parent.json()["code"] == "case_mismatch"

    # 本案根节点 -> 要件 -> Agent 强我方攻防候选（pending）
    r_claim = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes",
        json={"case_id": case_id, "kind": "claim", "side": "ours", "title": "支付货款 100 万元"},
    )
    assert r_claim.status_code == 200
    claim_node_id = r_claim.json()["nodes"][0]["id"]

    r_elem = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes",
        json={
            "case_id": case_id,
            "parent_id": claim_node_id,
            "kind": "element",
            "side": "ours",
            "title": "已履行交货义务",
            "strength": "medium",
        },
    )
    assert r_elem.status_code == 200
    elem_id = next(n["id"] for n in r_elem.json()["nodes"] if n["kind"] == "element")
    # 尚未有 confirmed strong 我方子节点，应标为薄弱要件
    assert elem_id in r_elem.json()["weak_node_ids"]

    # Agent 添加强攻防候选（pending 不消除薄弱，直到人工确认）
    agent_tree = dispute_tree.add_node(
        db,
        AddDisputeNodeInput(
            case_id=case_uuid,
            parent_id=uuid.UUID(elem_id),
            kind="offense",
            side="ours",
            title="对方签收单原件佐证",
            strength="strong",
        ),
        actor="agent",
    )
    assert agent_tree.pending_count == 1
    assert uuid.UUID(elem_id) in agent_tree.weak_node_ids
    offense_node = next(n for n in agent_tree.nodes if n.kind == "offense")
    db.rollback()

    # 人工确认该 Agent 节点后，要件变为非薄弱
    reviewed = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{offense_node.id}/review",
        json={
            "case_id": case_id,
            "node_id": str(offense_node.id),
            "expected_revision": offense_node.revision,
            "review_state": "confirmed",
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["pending_count"] == 0
    assert elem_id not in reviewed.json()["weak_node_ids"]

    # CAS 冲突检查 & 更新 / 删除
    elem_rev = next(n["revision"] for n in reviewed.json()["nodes"] if n["id"] == elem_id)
    stale = client.patch(
        f"/api/v1/cases/{case_id}/disputes/nodes/{elem_id}",
        json={
            "case_id": case_id,
            "node_id": elem_id,
            "expected_revision": elem_rev + 1,
            "title": "陈旧修改",
        },
    )
    assert stale.status_code == 409

    upd = client.patch(
        f"/api/v1/cases/{case_id}/disputes/nodes/{elem_id}",
        json={
            "case_id": case_id,
            "node_id": elem_id,
            "expected_revision": elem_rev,
            "title": "已实际交货并经签收",
        },
    )
    assert upd.status_code == 200
    new_rev = next(n["revision"] for n in upd.json()["nodes"] if n["id"] == elem_id)
    rem = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{elem_id}/remove",
        json={"case_id": case_id, "node_id": elem_id, "expected_revision": new_rev},
    )
    assert rem.status_code == 200

    # 归档只读
    ov = _overview(client, case_id)
    assert client.post(
        f"/api/v1/cases/{case_id}/archive",
        json={"case_id": case_id, "expected_revision": ov["revision"]},
    ).status_code == 200
    assert client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes",
        json={"case_id": case_id, "kind": "issue", "side": "neutral", "title": "归档后新增"},
    ).status_code == 422

    ops = set(
        db.execute(
            select(models.AuditEvent.operation).where(models.AuditEvent.case_id == case_uuid)
        ).scalars().all()
    )
    assert {
        "dispute.add_node",
        "dispute.update_node",
        "dispute.remove_node",
        "dispute.review_node",
    } <= ops


def test_dispute_tree_mcp_guard():
    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for name in ("get_dispute_tree", "add_dispute_node"):
        assert getattr(tools[name].fn, "__case_guard__", False) is True
    with pytest.raises(WorkbenchError) as exc:
        tools["get_dispute_tree"].fn(case_id=str(uuid.uuid4()))
    assert exc.value.code is ErrorCode.FORBIDDEN
