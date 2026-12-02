"""Dispute-element attack/defense tree service (TP-3.7)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, cases, models
from .db import update_with_revision
from .errors import ErrorCode, WorkbenchError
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


def _compute_tree_output(
    rows: list[models.DisputeNode],
) -> DisputeTreeOutput:
    children_by_parent: dict[uuid.UUID | None, list[models.DisputeNode]] = {}
    for row in rows:
        children_by_parent.setdefault(row.parent_id, []).append(row)

    nodes_out: list[DisputeNodeOut] = []
    weak_ids: list[uuid.UUID] = []
    pending_count = 0

    for row in rows:
        children = children_by_parent.get(row.id, [])
        has_strong_confirmed_ours = any(
            child.side == "ours"
            and child.strength == "strong"
            and child.review_state == "confirmed"
            for child in children
        )
        is_weak = bool(
            row.strength == "weak"
            or (row.kind == "element" and not has_strong_confirmed_ours)
        )
        if is_weak:
            weak_ids.append(row.id)
        if row.review_state == "pending":
            pending_count += 1
        nodes_out.append(
            DisputeNodeOut(
                id=row.id,
                case_id=row.case_id,
                parent_id=row.parent_id,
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
        source_ref=(payload.source_ref or "").strip() or None,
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
        values["source_ref"] = (payload.source_ref or "").strip() or None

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


def remove_node(session: Session, payload: RemoveDisputeNodeInput) -> DisputeTreeOutput:
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.DisputeNode, payload.node_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "争点节点不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "争点节点不属于当前案件")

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
