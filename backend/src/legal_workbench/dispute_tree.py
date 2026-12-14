"""争点要件攻防树服务（支持诉请/要件/焦点/攻防树维护、孤儿根投影与薄弱要件判定）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, cases, models
from .db import update_with_revision
from .errors import ErrorCode, WorkbenchError
from .source_refs import resolve_fact_source_ref
from .schemas import (
    AddDisputeNodeInput,
    DisputeNodeOut,
    DisputeTreeOutput,
    RemoveDisputeNodeInput,
    ReviewDisputeNodeInput,
    UpdateDisputeNodeInput,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _subtree_has_strong_confirmed_ours(
    node_id: uuid.UUID,
    children_by_parent: dict[uuid.UUID | None, list[models.DisputeNode]],
) -> bool:
    """要件有效子树内是否存在已确认的强我方论证。

    标准四级树为 诉请→要件→焦点→双方攻防，焦点自身还可嵌套，因此不能只看
    直接子节点。遍历时只穿过 ``confirmed`` 的焦点：``pending`` / ``rejected``
    焦点尚未生效，其下即使有已确认的强论证也不计入（驳回父焦点后，先确认的
    叶子随之失效）。遇到嵌套要件即止步：每个要件只对自己的子树负责，避免子
    要件的论证错误地消除父要件的薄弱标记。
    """
    stack = list(children_by_parent.get(node_id, []))
    while stack:
        child = stack.pop()
        if child.kind == "element":
            continue
        if child.kind == "issue" and child.review_state != "confirmed":
            # 未确认或已驳回的焦点不生效，其下已确认的叶也一并失效。
            continue
        if (
            child.kind in ("offense", "defense")
            and child.side == "ours"
            and child.strength == "strong"
            and child.review_state == "confirmed"
        ):
            return True
        stack.extend(children_by_parent.get(child.id, []))
    return False


def _compute_tree_output(
    rows: list[models.DisputeNode],
) -> DisputeTreeOutput:
    """构建争点树输出投影并计算薄弱要件与待确认计数。

    父节点已软删除的历史遗留孤儿在投影层按根节点展示，不回写数据库；仅对已确认的要件判定薄弱状态。
    """
    # 旧版本曾允许删除父项而留下孤儿：这些记录的 parent_id 仍指向已移除的行，
    # 若原样输出，页面从根遍历不到它们，而摘要仍在计数。这里只在投影层把
    # 「已无活动父」的节点显式按根输出，不改写数据库记录，也不给隐藏孤儿补写
    # 任何附属状态；移除保护已阻止新的孤儿产生。
    active_ids = {row.id for row in rows}
    projected_parent: dict[uuid.UUID, uuid.UUID | None] = {}
    for row in rows:
        parent_id = row.parent_id
        if parent_id is None or parent_id == row.id or parent_id not in active_ids:
            projected_parent[row.id] = None
        else:
            projected_parent[row.id] = parent_id

    children_by_parent: dict[uuid.UUID | None, list[models.DisputeNode]] = {}
    for row in rows:
        children_by_parent.setdefault(projected_parent[row.id], []).append(row)

    nodes_out: list[DisputeNodeOut] = []
    weak_ids: list[uuid.UUID] = []
    pending_count = 0

    for row in rows:
        # 薄弱统计只针对实际有效的要件：已驳回或待确认的要件尚未进入有效树，
        # 普通叶子只保留自身强度与驳回样式，不产生「薄弱要件」标记。
        is_effective_element = row.kind == "element" and row.review_state == "confirmed"
        is_weak = is_effective_element and (
            row.strength == "weak"
            or not _subtree_has_strong_confirmed_ours(row.id, children_by_parent)
        )
        if is_weak:
            weak_ids.append(row.id)
        if row.review_state == "pending":
            pending_count += 1
        nodes_out.append(
            DisputeNodeOut(
                id=row.id,
                case_id=row.case_id,
                parent_id=projected_parent[row.id],
                kind=row.kind,  # type: ignore[arg-type]
                side=row.side,  # type: ignore[arg-type]
                title=row.title,
                summary=row.summary,
                strength=row.strength,  # type: ignore[arg-type]
                claim_item_id=row.claim_item_id,
                source_ref=row.source_ref,
                actor=row.actor,  # type: ignore[arg-type]
                review_state=row.review_state,  # type: ignore[arg-type]
                position=row.position,
                revision=row.revision,
                is_weak=is_weak,
            )
        )
    return DisputeTreeOutput(
        nodes=nodes_out,
        weak_node_ids=weak_ids,
        pending_count=pending_count,
    )


def get_tree(session: Session, case_id: uuid.UUID) -> DisputeTreeOutput:
    """读取案件有效争点树并计算薄弱要件与待确认计数。

    按 position、创建时间及主键稳定排序；父节点已软删除的历史遗留孤儿在投影层按根节点输出，不改写原库记录。
    """
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在")
    rows = list(
        session.execute(
            select(models.DisputeNode)
            .where(
                models.DisputeNode.case_id == case_id,
                models.DisputeNode.removed_at.is_(None),
            )
            .order_by(
                models.DisputeNode.position.asc(),
                models.DisputeNode.created_at.asc(),
                models.DisputeNode.id.asc(),
            )
        ).scalars().all()
    )
    return _compute_tree_output(rows)


def add_node(
    session: Session,
    payload: AddDisputeNodeInput,
    *,
    actor: str = "human",
) -> DisputeTreeOutput:
    """在指定案件下新增争点树节点并写入审计日志。

    校验案件可写、父节点及关联诉请金额项均存在且属于当前案件、同案出处合法；
    Agent 新增强制标为 pending，人工新增直接标为 confirmed，未指定位置时追加到末尾。
    """
    cases.lock_case_writable(session, payload.case_id)
    if payload.parent_id is not None:
        parent = session.get(models.DisputeNode, payload.parent_id)
        if parent is None or parent.removed_at is not None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "父争点节点不存在")
        if parent.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "父争点节点不属于当前案件")

    if payload.claim_item_id is not None:
        claim_item = session.get(models.ClaimItem, payload.claim_item_id)
        if claim_item is None or claim_item.removed_at is not None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "关联诉请金额项不存在")
        if claim_item.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "关联诉请金额项不属于当前案件")

    title = payload.title.strip()
    if not title:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "争点节点标题不能为空")

    source_ref = resolve_fact_source_ref(session, payload.case_id, payload.source_ref)

    position = payload.position
    if position is None:
        max_pos = session.execute(
            select(func.coalesce(func.max(models.DisputeNode.position), -1)).where(
                models.DisputeNode.case_id == payload.case_id,
                models.DisputeNode.removed_at.is_(None),
            )
        ).scalar_one()
        position = int(max_pos) + 1

    now = _now()
    row = models.DisputeNode(
        id=uuid.uuid4(),
        case_id=payload.case_id,
        parent_id=payload.parent_id,
        kind=payload.kind,
        side=payload.side,
        title=title[:200],
        summary=(payload.summary or "").strip() or None,
        strength=payload.strength,
        claim_item_id=payload.claim_item_id,
        source_ref=source_ref,
        actor=actor,
        review_state="pending" if actor == "agent" else "confirmed",
        position=position,
        revision=0,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        operation="dispute.add_node",
        target_type="dispute_node",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    return get_tree(session, payload.case_id)


def update_node(session: Session, payload: UpdateDisputeNodeInput) -> DisputeTreeOutput:
    """按期望修订号更新争点节点内容、立场、强度或出处。

    summary、strength、source_ref 支持显式传 None 清空（通过 model_fields_set 区分未传与显式清空），
    使用 CAS 更新防并发覆盖，并在写入审计后返回最新整棵树。
    """
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.DisputeNode, payload.node_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "争点节点不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "争点节点不属于当前案件")

    values: dict[str, object] = {"updated_at": _now()}
    if payload.title is not None:
        cleaned = payload.title.strip()
        if not cleaned:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "争点节点标题不能为空")
        values["title"] = cleaned[:200]
    if "summary" in payload.model_fields_set:
        values["summary"] = (payload.summary or "").strip() or None
    if payload.side is not None:
        values["side"] = payload.side
    if "strength" in payload.model_fields_set:
        values["strength"] = payload.strength
    if "source_ref" in payload.model_fields_set:
        values["source_ref"] = resolve_fact_source_ref(
            session, payload.case_id, payload.source_ref
        )

    if not update_with_revision(
        session, models.DisputeNode, row.id, payload.expected_revision, **values
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "争点节点已被修改，请刷新后重试")

    audit.record(
        session,
        operation="dispute.update_node",
        target_type="dispute_node",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return get_tree(session, payload.case_id)


def _active_child_ids(
    session: Session, case_id: uuid.UUID, parent_id: uuid.UUID
) -> list[uuid.UUID]:
    return list(
        session.execute(
            select(models.DisputeNode.id)
            .where(
                models.DisputeNode.case_id == case_id,
                models.DisputeNode.parent_id == parent_id,
                models.DisputeNode.removed_at.is_(None),
            )
            .order_by(
                models.DisputeNode.position.asc(),
                models.DisputeNode.created_at.asc(),
                models.DisputeNode.id.asc(),
            )
        ).scalars().all()
    )


def remove_node(session: Session, payload: RemoveDisputeNodeInput) -> DisputeTreeOutput:
    """按期望修订号软删除争点叶子节点。

    先校验修订号，再拒绝移除仍存在未删除子节点的父节点（避免制造孤儿），随后通过 CAS 写入 removed_at。
    """
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.DisputeNode, payload.node_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "争点节点不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "争点节点不属于当前案件")

    # 沿用进度树的非叶操作约定：先校验修订，再拒绝移除仍有活动子节点的父项，
    # 避免留下页面无法渲染、但摘要仍计数的孤儿节点。
    if row.revision != payload.expected_revision:
        raise WorkbenchError(ErrorCode.CONFLICT, "争点节点已被修改，请刷新后重试")
    child_ids = _active_child_ids(session, payload.case_id, row.id)
    if child_ids:
        raise WorkbenchError(
            ErrorCode.INVALID_INPUT,
            "请先移除子节点",
            details={
                "child_ids": [str(child_id) for child_id in child_ids],
                "child_count": len(child_ids),
            },
        )

    now = _now()
    if not update_with_revision(
        session,
        models.DisputeNode,
        row.id,
        payload.expected_revision,
        removed_at=now,
        updated_at=now,
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "争点节点已被修改，请刷新后重试")

    audit.record(
        session,
        operation="dispute.remove_node",
        target_type="dispute_node",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return get_tree(session, payload.case_id)


def review_node(
    session: Session,
    payload: ReviewDisputeNodeInput,
    *,
    actor: str = "human",
) -> DisputeTreeOutput:
    """人工复核争点节点的确认或驳回状态。

    仅允许 human 调用；先锁案件并验证节点同案且未删除，再通过 CAS 更新 review_state 与审计记录。
    """
    if actor != "human":
        raise WorkbenchError(ErrorCode.FORBIDDEN, "只有承办人可以确认或驳回争点节点")
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.DisputeNode, payload.node_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "争点节点不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "争点节点不属于当前案件")

    if not update_with_revision(
        session,
        models.DisputeNode,
        row.id,
        payload.expected_revision,
        review_state=payload.review_state,
        updated_at=_now(),
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "争点节点已被修改，请刷新后重试")

    audit.record(
        session,
        operation="dispute.review_node",
        target_type="dispute_node",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return get_tree(session, payload.case_id)
