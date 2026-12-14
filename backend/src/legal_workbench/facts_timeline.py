"""多轨案件事实时间线服务（支持时间轴筛选、日期候选提取与同案出处校验）。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, cases, models
from .db import update_with_revision
from .errors import ErrorCode, WorkbenchError
from .source_refs import resolve_fact_source_ref
from .schemas import (
    CreateFactEventInput,
    FactDateCandidateOut,
    FactEventOut,
    FactEventTrack,
    FactTimelineOutput,
    RemoveFactEventInput,
    UpdateFactEventInput,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_source_ref(value: str | None) -> str | None:
    """日期候选写作 ``seg:<uuid>``，事件表只存裸片段 UUID；两种输入都归一。

    网页与 MCP 后续都用 ``/sources/{source_ref}`` 定位原文，该接口只接受裸 UUID，
    因此在入口处剥离前缀，避免候选一键入轨后出处无法回读。
    """
    text = (value or "").strip()
    if not text:
        return None
    if text.lower().startswith("seg:"):
        text = text[4:].strip()
    return text or None


def _event_out(row: models.CaseFactEvent) -> FactEventOut:
    return FactEventOut(
        id=row.id,
        case_id=row.case_id,
        track=row.track,  # type: ignore[arg-type]
        occurred_on=row.occurred_on,
        title=row.title,
        summary=row.summary,
        amount_cents=row.amount_cents,
        currency=row.currency,
        material_id=row.material_id,
        source_ref=row.source_ref,
        actor=row.actor,  # type: ignore[arg-type]
        review_state=row.review_state,  # type: ignore[arg-type]
        revision=row.revision,
        removed_at=row.removed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def list_events(
    session: Session,
    case_id: uuid.UUID,
    *,
    track: FactEventTrack | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> FactTimelineOutput:
    """列出指定案件的未删除事实事件，并提取活动解析版本中的日期候选。

    支持按轨道与发生日期闭区间筛选，事件按发生日、创建时间及主键稳定升序；
    同时读取当前案件已解析完成/部分完成版本的最多 100 条日期精确值作为一键入轨候选。
    """
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在")

    stmt = select(models.CaseFactEvent).where(
        models.CaseFactEvent.case_id == case_id,
        models.CaseFactEvent.removed_at.is_(None),
    )
    if track is not None:
        stmt = stmt.where(models.CaseFactEvent.track == track)
    if from_date is not None:
        stmt = stmt.where(models.CaseFactEvent.occurred_on >= from_date)
    if to_date is not None:
        stmt = stmt.where(models.CaseFactEvent.occurred_on <= to_date)

    rows = session.execute(
        stmt.order_by(
            models.CaseFactEvent.occurred_on.asc(),
            models.CaseFactEvent.created_at.asc(),
            models.CaseFactEvent.id.asc(),
        )
    ).scalars().all()

    ev_rows = session.execute(
        select(
            models.ExactValue,
            models.Material.id,
            models.Material.display_name,
        )
        .join(models.Segment, models.Segment.id == models.ExactValue.segment_id)
        .join(models.ParseRun, models.ParseRun.id == models.Segment.parse_run_id)
        .join(models.FileVersion, models.FileVersion.id == models.ParseRun.file_version_id)
        .join(models.Material, models.Material.id == models.FileVersion.material_id)
        .where(
            models.ExactValue.case_id == case_id,
            models.ExactValue.kind == "date",
            models.FileVersion.active_parse_run_id == models.ParseRun.id,
            models.ParseRun.status.in_(("complete", "partial")),
        )
        .limit(100)
    ).all()

    candidates: list[FactDateCandidateOut] = []
    for ev, mat_id, mat_name in ev_rows:
        canonical = ev.canonical_value or {}
        normalized = canonical.get("iso") or canonical.get("date") or canonical.get("value")
        candidates.append(
            FactDateCandidateOut(
                segment_id=ev.segment_id,
                material_id=mat_id,
                material_title=mat_name,
                raw_text=ev.raw_text,
                normalized_date=str(normalized) if normalized is not None else None,
                source_ref=f"seg:{ev.segment_id}",
            )
        )

    return FactTimelineOutput(
        events=[_event_out(r) for r in rows],
        date_candidates=candidates,
    )


def create_event(
    session: Session,
    payload: CreateFactEventInput,
    *,
    actor: str = "human",
) -> FactEventOut:
    """在指定案件下创建事实事件并写入审计记录。

    先对案件加写锁（校验非只读/非归档）并校验关联材料与同案出处归属；
    Agent 写入强制落为待确认状态（pending），人工写入直接确认为 confirmed，初始修订号为 0。
    """
    cases.lock_case_writable(session, payload.case_id)
    if payload.material_id is not None:
        mat = session.get(models.Material, payload.material_id)
        if mat is None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "关联材料不存在")
        if mat.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "关联材料不属于当前案件")

    title = payload.title.strip()
    if not title:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "事实标题不能为空")
    source_ref = resolve_fact_source_ref(
        session, payload.case_id, payload.source_ref, material_id=payload.material_id
    )
    review_state = "pending" if actor == "agent" else "confirmed"
    now = _now()
    row = models.CaseFactEvent(
        id=uuid.uuid4(),
        case_id=payload.case_id,
        track=payload.track,
        occurred_on=payload.occurred_on,
        title=title[:200],
        summary=(payload.summary or "").strip() or None,
        amount_cents=payload.amount_cents,
        currency=(payload.currency or "").strip().upper() or None,
        material_id=payload.material_id,
        source_ref=_normalize_source_ref(source_ref),
        actor=actor,
        review_state=review_state,
        revision=0,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        operation="fact_event.create",
        target_type="case_fact_event",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.refresh(row)
    return _event_out(row)


def update_event(
    session: Session,
    payload: UpdateFactEventInput,
    *,
    actor: str = "human",
) -> FactEventOut:
    """按期望修订号更新事实事件字段或人工复核状态。

    先加写锁并确认事件未删除且属于当前案件；summary/amount_cents/currency 按显式传参做三态更新（可显式清空）；
    只有 human 允许变更 review_state，并通过 CAS 修订号递增防并发覆盖，最后写入审计日志。
    """
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.CaseFactEvent, payload.event_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "事实事件不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "事实事件不属于当前案件")

    values: dict[str, object] = {"updated_at": _now()}
    if payload.track is not None:
        values["track"] = payload.track
    if payload.occurred_on is not None:
        values["occurred_on"] = payload.occurred_on
    if payload.title is not None:
        cleaned = payload.title.strip()
        if not cleaned:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "事实标题不能为空")
        values["title"] = cleaned[:200]
    if "summary" in payload.model_fields_set:
        values["summary"] = (payload.summary or "").strip() or None
    if "amount_cents" in payload.model_fields_set:
        values["amount_cents"] = payload.amount_cents
    if "currency" in payload.model_fields_set:
        values["currency"] = (payload.currency or "").strip().upper() or None
    if payload.review_state is not None:
        if actor != "human":
            raise WorkbenchError(ErrorCode.FORBIDDEN, "只有承办人可以确认或驳回事实事件")
        values["review_state"] = payload.review_state

    if not update_with_revision(
        session, models.CaseFactEvent, row.id, payload.expected_revision, **values
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "事实事件已被修改，请刷新后重试")

    audit.record(
        session,
        operation="fact_event.update",
        target_type="case_fact_event",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    refreshed = session.get(models.CaseFactEvent, row.id)
    assert refreshed is not None
    return _event_out(refreshed)


def remove_event(session: Session, payload: RemoveFactEventInput) -> FactEventOut:
    """按期望修订号软删除事实事件并记录审计日志。

    校验案件可写、目标存在且同案后，使用 CAS 更新 removed_at 与 updated_at；修订号不匹配时抛出 CONFLICT。
    """
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.CaseFactEvent, payload.event_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "事实事件不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "事实事件不属于当前案件")

    now = _now()
    if not update_with_revision(
        session,
        models.CaseFactEvent,
        row.id,
        payload.expected_revision,
        removed_at=now,
        updated_at=now,
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "事实事件已被修改，请刷新后重试")

    audit.record(
        session,
        operation="fact_event.remove",
        target_type="case_fact_event",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    refreshed = session.get(models.CaseFactEvent, row.id)
    assert refreshed is not None
    return _event_out(refreshed)
