"""Dispute-element tree HTTP, weak element detection, review & MCP @case_guard tests (0011)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from legal_workbench import dispute_tree, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.schemas import AddDisputeNodeInput

from .factories import build_material
from .graph_factories import build_segment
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
    # 先移除叶子攻防节点，才能移除其父要件（非叶操作约定）
    offense_rev = next(
        n["revision"] for n in upd.json()["nodes"] if n["id"] == str(offense_node.id)
    )
    rem_offense = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{offense_node.id}/remove",
        json={
            "case_id": case_id,
            "node_id": str(offense_node.id),
            "expected_revision": offense_rev,
        },
    )
    assert rem_offense.status_code == 200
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


def _add(client, case_id: str, **body) -> dict:
    resp = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes",
        json={"case_id": case_id, **body},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _new_id(tree: dict) -> str:
    # add_node 按 position 追加，新节点总在返回树的末尾。
    return tree["nodes"][-1]["id"]


def _node(tree: dict, node_id: str) -> dict:
    return next(n for n in tree["nodes"] if n["id"] == node_id)


def test_dispute_four_level_tree_confirmed_strong_ours_and_rejected(client, db):
    case_id = new_case(client, "TEST-ONLY 四级争点树")
    case_uuid = uuid.UUID(case_id)

    tree = _add(client, case_id, kind="claim", side="ours", title="支付货款 100 万元")
    claim_id = _new_id(tree)

    tree = _add(
        client, case_id, parent_id=claim_id, kind="element", side="ours",
        title="已履行交货义务", strength="medium",
    )
    elem_id = _new_id(tree)
    assert elem_id in tree["weak_node_ids"]

    # 标准四级：诉请 → 要件 → 焦点 → 攻防；焦点可嵌套。
    tree = _add(
        client, case_id, parent_id=elem_id, kind="issue", side="neutral",
        title="是否已经交付",
    )
    issue_id = _new_id(tree)
    tree = _add(
        client, case_id, parent_id=issue_id, kind="issue", side="neutral",
        title="交付时间是否逾期",
    )
    nested_issue_id = _new_id(tree)

    # Agent 的强我方攻防候选在嵌套焦点下，pending 时不能消除要件薄弱。
    tree = dispute_tree.add_node(
        db,
        AddDisputeNodeInput(
            case_id=case_uuid,
            parent_id=uuid.UUID(nested_issue_id),
            kind="offense",
            side="ours",
            title="对方签收单原件佐证",
            strength="strong",
        ),
        actor="agent",
    )
    offense = next(n for n in tree.nodes if n.kind == "offense")
    assert tree.pending_count == 1
    assert uuid.UUID(elem_id) in tree.weak_node_ids

    # 人工确认后，遍历要件有效子树（穿过嵌套焦点）识别强我方论证。
    reviewed = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{offense.id}/review",
        json={
            "case_id": case_id,
            "node_id": str(offense.id),
            "expected_revision": offense.revision,
            "review_state": "confirmed",
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["pending_count"] == 0
    assert elem_id not in reviewed.json()["weak_node_ids"]

    # rejected 不等同于 confirmed：被驳回的强我方论证不能消除薄弱。
    tree = _add(
        client, case_id, parent_id=claim_id, kind="element", side="ours",
        title="通知义务", strength="medium",
    )
    elem2_id = _new_id(tree)
    assert elem2_id in tree["weak_node_ids"]
    tree = dispute_tree.add_node(
        db,
        AddDisputeNodeInput(
            case_id=case_uuid,
            parent_id=uuid.UUID(elem2_id),
            kind="offense",
            side="ours",
            title="邮件通知记录",
            strength="strong",
        ),
        actor="agent",
    )
    offense2 = next(n for n in tree.nodes if n.title == "邮件通知记录")
    rejected = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{offense2.id}/review",
        json={
            "case_id": case_id,
            "node_id": str(offense2.id),
            "expected_revision": offense2.revision,
            "review_state": "rejected",
        },
    )
    assert rejected.status_code == 200, rejected.text
    assert _node(rejected.json(), str(offense2.id))["review_state"] == "rejected"
    assert elem2_id in rejected.json()["weak_node_ids"]

    # 不跨嵌套要件：子要件内的强我方论证只归属子要件。
    tree = _add(
        client, case_id, parent_id=elem2_id, kind="element", side="ours",
        title="嵌套子要件", strength="medium",
    )
    nested_elem_id = _new_id(tree)
    tree = _add(
        client, case_id, parent_id=nested_elem_id, kind="offense", side="ours",
        title="嵌套子要件强论证", strength="strong",
    )
    assert nested_elem_id not in tree["weak_node_ids"]
    assert elem2_id in tree["weak_node_ids"]

    # 已驳回的普通叶子只保留自身强度与驳回样式，不计入薄弱要件。
    rejected_leaf = _node(rejected.json(), str(offense2.id))
    assert rejected_leaf["strength"] == "strong"
    assert rejected_leaf["is_weak"] is False


def test_dispute_pending_or_rejected_issue_hides_confirmed_leaf(client, db):
    case_id = new_case(client, "TEST-ONLY 焦点门控")
    case_uuid = uuid.UUID(case_id)

    tree = _add(client, case_id, kind="claim", side="ours", title="诉请")
    claim_id = _new_id(tree)
    tree = _add(
        client, case_id, parent_id=claim_id, kind="element", side="ours",
        title="要件", strength="medium",
    )
    elem_id = _new_id(tree)
    assert elem_id in tree["weak_node_ids"]

    # Agent 建焦点与攻防候选，均待确认。
    tree = dispute_tree.add_node(
        db,
        AddDisputeNodeInput(
            case_id=case_uuid, parent_id=uuid.UUID(elem_id),
            kind="issue", side="neutral", title="待确认焦点",
        ),
        actor="agent",
    )
    issue = next(n for n in tree.nodes if n.kind == "issue")
    tree = dispute_tree.add_node(
        db,
        AddDisputeNodeInput(
            case_id=case_uuid, parent_id=issue.id,
            kind="offense", side="ours", title="已确认叶子", strength="strong",
        ),
        actor="agent",
    )
    leaf = next(n for n in tree.nodes if n.title == "已确认叶子")

    def review(node_id: str, revision: int, state: str) -> dict:
        resp = client.post(
            f"/api/v1/cases/{case_id}/disputes/nodes/{node_id}/review",
            json={
                "case_id": case_id, "node_id": node_id,
                "expected_revision": revision, "review_state": state,
            },
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    # 先确认叶，但父焦点仍待确认：遍历不能进入，要件仍薄弱。
    confirmed_leaf = review(str(leaf.id), leaf.revision, "confirmed")
    assert elem_id in confirmed_leaf["weak_node_ids"]

    # 确认焦点后，已确认叶才生效。
    confirmed_issue = review(str(issue.id), issue.revision, "confirmed")
    assert elem_id not in confirmed_issue["weak_node_ids"]

    # 驳回父焦点后，先确认的叶随之失效，要件重新薄弱。
    rejected_issue = review(str(issue.id), issue.revision + 1, "rejected")
    assert _node(rejected_issue, str(issue.id))["review_state"] == "rejected"
    assert elem_id in rejected_issue["weak_node_ids"]
    # 已确认叶本身仍是 confirmed，只是不再被有效树遍历到。
    assert _node(rejected_issue, str(leaf.id))["review_state"] == "confirmed"


def test_dispute_legacy_orphan_projected_as_root(client, db):
    case_id = new_case(client, "TEST-ONLY 旧孤儿")

    tree = _add(client, case_id, kind="claim", side="ours", title="旧父项")
    claim_id = _new_id(tree)
    tree = _add(
        client, case_id, parent_id=claim_id, kind="element", side="ours",
        title="旧子要件", strength="medium",
    )
    elem_id = _new_id(tree)

    # 模拟旧版本缺陷：父项被移除但子节点仍在，数据库记录保持原样。
    parent_row = db.get(models.DisputeNode, uuid.UUID(claim_id))
    parent_row.removed_at = datetime.now(timezone.utc)
    db.commit()
    db.expire_all()

    after = client.get(f"/api/v1/cases/{case_id}/disputes").json()
    assert [n["id"] for n in after["nodes"]] == [elem_id]
    # 投影层显式按根输出，页面可达，摘要与显示一致。
    assert _node(after, elem_id)["parent_id"] is None
    assert after["weak_node_ids"] == [elem_id]

    # 不补写数据库中的 parent_id，孤儿记录保持原样。
    db.expire_all()
    stored = db.get(models.DisputeNode, uuid.UUID(elem_id))
    assert str(stored.parent_id) == claim_id

    # 孤儿自身可正常更新，且不会牵动已移除父项的修订。
    upd = client.patch(
        f"/api/v1/cases/{case_id}/disputes/nodes/{elem_id}",
        json={
            "case_id": case_id, "node_id": elem_id,
            "expected_revision": _node(after, elem_id)["revision"],
            "title": "旧子要件（已改名）",
        },
    )
    assert upd.status_code == 200, upd.text
    assert _node(upd.json(), elem_id)["parent_id"] is None


def test_dispute_remove_parent_with_children_rejected_keeps_revision(client):
    case_id = new_case(client, "TEST-ONLY 非叶删除")
    tree = _add(client, case_id, kind="claim", side="ours", title="诉请根节点")
    claim_id = _new_id(tree)
    tree = _add(
        client, case_id, parent_id=claim_id, kind="element", side="ours",
        title="要件子节点", strength="medium",
    )
    elem_id = _new_id(tree)
    tree = _add(
        client, case_id, parent_id=elem_id, kind="issue", side="neutral",
        title="焦点孙节点",
    )
    issue_id = _new_id(tree)
    before = _node(tree, claim_id)
    assert before["revision"] == 0

    # 有活动子节点时拒绝移除，并返回结构化错误。
    blocked = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{claim_id}/remove",
        json={"case_id": case_id, "node_id": claim_id, "expected_revision": before["revision"]},
    )
    assert blocked.status_code == 422
    body = blocked.json()
    assert body["code"] == "invalid_input"
    assert body["details"]["child_ids"] == [elem_id]
    assert body["details"]["child_count"] == 1

    # 树与修订号保持不变，摘要与节点一致，没有产生孤儿。
    after = client.get(f"/api/v1/cases/{case_id}/disputes").json()
    assert {n["id"] for n in after["nodes"]} == {claim_id, elem_id, issue_id}
    assert _node(after, claim_id)["revision"] == before["revision"]
    assert after["weak_node_ids"] == [elem_id]
    assert after["pending_count"] == 0

    # 自叶向根逐层移除后才允许移除父项。
    issue_rev = _node(after, issue_id)["revision"]
    assert client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{issue_id}/remove",
        json={"case_id": case_id, "node_id": issue_id, "expected_revision": issue_rev},
    ).status_code == 200
    elem_rev = _node(after, elem_id)["revision"]
    assert client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{elem_id}/remove",
        json={"case_id": case_id, "node_id": elem_id, "expected_revision": elem_rev},
    ).status_code == 200
    final = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes/{claim_id}/remove",
        json={"case_id": case_id, "node_id": claim_id, "expected_revision": before["revision"]},
    )
    assert final.status_code == 200, final.text
    assert final.json()["nodes"] == []
    assert final.json()["weak_node_ids"] == []
    assert final.json()["pending_count"] == 0


def test_dispute_tree_mcp_guard():
    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for name in ("get_dispute_tree", "add_dispute_node"):
        assert getattr(tools[name].fn, "__case_guard__", False) is True
    with pytest.raises(WorkbenchError) as exc:
        tools["get_dispute_tree"].fn(case_id=str(uuid.uuid4()))
    assert exc.value.code is ErrorCode.FORBIDDEN


def test_dispute_node_source_ref_validates_segment_and_keeps_legacy_note(client, db):
    case_id = new_case(client, "TEST-ONLY 争点引证甲")
    other_id = new_case(client, "TEST-ONLY 争点引证乙")
    case_uuid = uuid.UUID(case_id)
    other_uuid = uuid.UUID(other_id)

    mat_same = build_material(db, case_id=case_uuid)
    mat_other = build_material(db, case_id=other_uuid)
    seg_same = build_segment(
        db, case_id=case_uuid, material_id=mat_same["material_id"],
        file_version_id=mat_same["file_version_id"], text="TEST-ONLY 本案片段",
    )
    seg_other = build_segment(
        db, case_id=other_uuid, material_id=mat_other["material_id"],
        file_version_id=mat_other["file_version_id"], text="TEST-ONLY 他案片段",
    )
    db.commit()

    ok = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes",
        json={
            "case_id": case_id,
            "kind": "issue",
            "side": "neutral",
            "title": "引证节点",
            "source_ref": f"seg:{seg_same}",
        },
    )
    assert ok.status_code == 200, ok.text
    node = next(n for n in ok.json()["nodes"] if n["title"] == "引证节点")
    assert node["source_ref"] == f"seg:{seg_same}"

    cross = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes",
        json={
            "case_id": case_id,
            "kind": "issue",
            "side": "neutral",
            "title": "跨案引证",
            "source_ref": f"seg:{seg_other}",
        },
    )
    assert cross.status_code == 404, cross.text
    assert cross.json()["code"] == "case_mismatch"

    legacy = client.post(
        f"/api/v1/cases/{case_id}/disputes/nodes",
        json={
            "case_id": case_id,
            "kind": "issue",
            "side": "neutral",
            "title": "旧式说明",
            "source_ref": "起诉状第 2 页",
        },
    )
    assert legacy.status_code == 200, legacy.text
    legacy_node = next(n for n in legacy.json()["nodes"] if n["title"] == "旧式说明")
    assert legacy_node["source_ref"] == "起诉状第 2 页"

    # 更新路径同样校验，他案片段被拒且不落库。
    bad = client.patch(
        f"/api/v1/cases/{case_id}/disputes/nodes/{legacy_node['id']}",
        json={
            "case_id": case_id,
            "node_id": legacy_node["id"],
            "expected_revision": legacy_node["revision"],
            "source_ref": str(seg_other),
        },
    )
    assert bad.status_code == 404, bad.text
    assert bad.json()["code"] == "case_mismatch"
