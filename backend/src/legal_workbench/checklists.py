"""Stage fallback document checklists & 7/3/0-day deadline alerts (TP-3.2B)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, cases, checklist_rules, models
from .db import update_with_revision
from .errors import ErrorCode, WorkbenchError
from .schemas import (
    CaseAlertsOutput,
    CaseChecklistsOutput,
    ChecklistAlertOut,
    ChecklistTemplateItemOut,
    ChecklistTemplateOut,
    InitChecklistInput,
    RemoveChecklistItemInput,
    StageChecklistItemOut,
    StageChecklistOut,
    UpdateChecklistItemInput,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _local_today():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def _item_out(row: models.StageChecklistItem) -> StageChecklistItemOut:
    return StageChecklistItemOut(
        id=row.id,
        case_id=row.case_id,
        checklist_id=row.checklist_id,
        title=row.title,
        required=row.required,
        status=row.status,  # type: ignore[arg-type]
        linked_material_id=row.linked_material_id,
        note=row.note,
        position=row.position,
        revision=row.revision,
        removed_at=row.removed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _checklist_out(
    session: Session,
    checklist: models.StageChecklist,
    items: list[models.StageChecklistItem] | None = None,
) -> StageChecklistOut:
    if items is None:
        items = list(
            session.execute(
                select(models.StageChecklistItem)
                .where(
                    models.StageChecklistItem.case_id == checklist.case_id,
                    models.StageChecklistItem.checklist_id == checklist.id,
                    models.StageChecklistItem.removed_at.is_(None),
                )
                .order_by(
                    models.StageChecklistItem.position.asc(),
                    models.StageChecklistItem.created_at.asc(),
                    models.StageChecklistItem.id.asc(),
                )
            ).scalars().all()
        )
    return StageChecklistOut(
        id=checklist.id,
        case_id=checklist.case_id,
        progress_node_id=checklist.progress_node_id,
        stage_key=checklist.stage_key,
        title=checklist.title,
        due_date=checklist.due_date,
        revision=checklist.revision,
        removed_at=checklist.removed_at,
        created_at=checklist.created_at,
        updated_at=checklist.updated_at,
        items=[_item_out(item) for item in items],
    )


def _templates_out() -> list[ChecklistTemplateOut]:
    return [
        ChecklistTemplateOut(
            stage_key=tpl["stage_key"],
            title=tpl["title"],
            keywords=list(tpl["keywords"]),
            items=[
                ChecklistTemplateItemOut(title=item["title"], required=bool(item["required"]))
                for item in tpl["items"]
            ],
        )
        for tpl in checklist_rules.list_stage_templates()
    ]


def list_case_checklists(session: Session, case_id: uuid.UUID) -> CaseChecklistsOutput:
    case = session.get(models.Case, case_id)
    if case is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在")
    checklists = session.execute(
        select(models.StageChecklist)
        .where(
            models.StageChecklist.case_id == case_id,
            models.StageChecklist.removed_at.is_(None),
        )
        .order_by(
            models.StageChecklist.due_date.asc().nulls_last(),
            models.StageChecklist.created_at.asc(),
            models.StageChecklist.id.asc(),
        )
    ).scalars().all()
    items = session.execute(
        select(models.StageChecklistItem)
        .where(
            models.StageChecklistItem.case_id == case_id,
            models.StageChecklistItem.removed_at.is_(None),
        )
        .order_by(
            models.StageChecklistItem.position.asc(),
            models.StageChecklistItem.created_at.asc(),
            models.StageChecklistItem.id.asc(),
        )
    ).scalars().all()
    items_by_checklist: dict[uuid.UUID, list[models.StageChecklistItem]] = {}
    for item in items:
        items_by_checklist.setdefault(item.checklist_id, []).append(item)
    return CaseChecklistsOutput(
        checklists=[
            _checklist_out(session, cl, items_by_checklist.get(cl.id, []))
            for cl in checklists
        ],
        templates=_templates_out(),
    )


def _find_template(stage_key: str) -> dict | None:
    cleaned = stage_key.strip()
    for tpl in checklist_rules.list_stage_templates():
        if tpl["stage_key"] == cleaned:
            return tpl
    return checklist_rules.match_stage_template(cleaned)


def init_checklist(session: Session, payload: InitChecklistInput) -> StageChecklistOut:
    cases.lock_case_writable(session, payload.case_id)
    if payload.progress_node_id is not None:
        node = session.get(models.ProgressNode, payload.progress_node_id)
        if node is None or node.removed_at is not None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "关联的办案进度节点不存在")
        if node.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "办案进度节点不属于当前案件")

    tpl = _find_template(payload.stage_key)
    raw_items: list[tuple[str, bool]] = []
    if payload.items:
        for entry in payload.items:
            title = entry.title.strip()
            if not title:
                raise WorkbenchError(ErrorCode.INVALID_INPUT, "核查项标题不能为空")
            raw_items.append((title, bool(entry.required)))
    elif tpl is not None:
        raw_items = [(item["title"], bool(item["required"])) for item in tpl["items"]]
    else:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "未找到匹配的阶段模板，请提供核查项")

    stage_key = tpl["stage_key"] if tpl is not None else payload.stage_key.strip()
    title = (payload.title or "").strip() or (tpl["title"] if tpl is not None else stage_key)
    if not title:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "核查清单标题不能为空")

    now = _utc_now()
    checklist = models.StageChecklist(
        id=uuid.uuid4(),
        case_id=payload.case_id,
        progress_node_id=payload.progress_node_id,
        stage_key=stage_key,
        title=title[:200],
        due_date=payload.due_date,
        revision=0,
        created_at=now,
        updated_at=now,
    )
    session.add(checklist)
    session.flush()

    created_items: list[models.StageChecklistItem] = []
    for position, (item_title, required) in enumerate(raw_items):
        item = models.StageChecklistItem(
            id=uuid.uuid4(),
            case_id=payload.case_id,
            checklist_id=checklist.id,
            title=item_title[:200],
            required=required,
            status="pending",
            position=position,
            revision=0,
            created_at=now,
            updated_at=now,
        )
        session.add(item)
        created_items.append(item)

    session.flush()
    audit.record(
        session,
        operation="checklist.create",
        target_type="stage_checklist",
        target_id=checklist.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.refresh(checklist)
    for item in created_items:
        session.refresh(item)
    return _checklist_out(session, checklist, created_items)


def _load_item_for_write(
    session: Session,
    case_id: uuid.UUID,
    checklist_id: uuid.UUID,
    item_id: uuid.UUID,
) -> tuple[models.StageChecklist, models.StageChecklistItem]:
    checklist = session.get(models.StageChecklist, checklist_id)
    if checklist is None or checklist.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "核查清单不存在")
    if checklist.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核查清单不属于当前案件")

    item = session.get(models.StageChecklistItem, item_id)
    if item is None or item.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "核查项不存在")
    if item.case_id != case_id or item.checklist_id != checklist_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核查项不属于当前清单或案件")
    return checklist, item


def update_item(session: Session, payload: UpdateChecklistItemInput) -> StageChecklistOut:
    cases.lock_case_writable(session, payload.case_id)
    checklist, item = _load_item_for_write(
        session, payload.case_id, payload.checklist_id, payload.item_id
    )
    values: dict[str, object] = {"updated_at": _utc_now()}

    if payload.status is not None:
        if payload.status not in models.CHECKLIST_ITEM_STATUSES:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, f"不支持的核查状态：{payload.status}")
        values["status"] = payload.status

    if payload.clear_material:
        values["linked_material_id"] = None
    elif payload.linked_material_id is not None:
        mat = session.get(models.Material, payload.linked_material_id)
        if mat is None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "关联材料不存在")
        if mat.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "关联材料不属于当前案件")
        values["linked_material_id"] = payload.linked_material_id

    if "note" in payload.model_fields_set:
        cleaned_note = (payload.note or "").strip()
        values["note"] = cleaned_note or None

    if payload.title is not None:
        cleaned_title = payload.title.strip()
        if not cleaned_title:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "核查项标题不能为空")
        values["title"] = cleaned_title[:200]

    if payload.required is not None:
        values["required"] = bool(payload.required)

    updated = update_with_revision(
        session,
        models.StageChecklistItem,
        item.id,
        payload.expected_revision,
        **values,
    )
    if not updated:
        raise WorkbenchError(ErrorCode.CONFLICT, "核查项已被修改，请刷新后重试")

    audit.record(
        session,
        operation="checklist.update_item",
        target_type="stage_checklist_item",
        target_id=item.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return _checklist_out(session, checklist)


def remove_item(session: Session, payload: RemoveChecklistItemInput) -> StageChecklistOut:
    cases.lock_case_writable(session, payload.case_id)
    checklist, item = _load_item_for_write(
        session, payload.case_id, payload.checklist_id, payload.item_id
    )
    now = _utc_now()
    updated = update_with_revision(
        session,
        models.StageChecklistItem,
        item.id,
        payload.expected_revision,
        removed_at=now,
        updated_at=now,
    )
    if not updated:
        raise WorkbenchError(ErrorCode.CONFLICT, "核查项已被修改，请刷新后重试")

    audit.record(
        session,
        operation="checklist.remove_item",
        target_type="stage_checklist_item",
        target_id=item.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return _checklist_out(session, checklist)


def list_deadline_alerts(
    session: Session,
    *,
    case_id: uuid.UUID | None = None,
) -> CaseAlertsOutput:
    today = _local_today()
    case_stmt = select(models.Case).where(models.Case.archived_at.is_(None))
    if case_id is not None:
        target = session.get(models.Case, case_id)
        if target is None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在")
        if target.archived_at is not None:
            return CaseAlertsOutput(as_of=today, alerts=[])
        case_stmt = select(models.Case).where(models.Case.id == case_id)

    active_cases = session.execute(case_stmt).scalars().all()
    if not active_cases:
        return CaseAlertsOutput(as_of=today, alerts=[])

    case_titles = {row.id: row.title for row in active_cases}
    case_ids = list(case_titles.keys())

    deadlines_feed = cases.dashboard_deadlines(session)
    deadlines = [
        {
            "case_id": str(item.case_id),
            "case_title": item.case_title,
            "due": item.due,
            "completed": item.completed,
            "title": item.title,
            "stage": case.stage if (case := next((c for c in active_cases if c.id == item.case_id), None)) else None,
        }
        for item in deadlines_feed.items
        if item.case_id in case_titles
    ]

    checklists = session.execute(
        select(models.StageChecklist)
        .where(
            models.StageChecklist.case_id.in_(case_ids),
            models.StageChecklist.removed_at.is_(None),
        )
    ).scalars().all()
    items = session.execute(
        select(models.StageChecklistItem)
        .where(
            models.StageChecklistItem.case_id.in_(case_ids),
            models.StageChecklistItem.removed_at.is_(None),
        )
        .order_by(models.StageChecklistItem.position.asc(), models.StageChecklistItem.created_at.asc())
    ).scalars().all()
    items_by_cl: dict[uuid.UUID, list[dict[str, object]]] = {}
    for item in items:
        items_by_cl.setdefault(item.checklist_id, []).append(
            {"title": item.title, "required": item.required, "status": item.status}
        )

    checklist_dicts = [
        {
            "id": str(cl.id),
            "case_id": str(cl.case_id),
            "stage_key": cl.stage_key,
            "title": cl.title,
            "due_date": cl.due_date,
            "items": items_by_cl.get(cl.id, []),
        }
        for cl in checklists
    ]

    raw_alerts = checklist_rules.evaluate_deadline_alerts(
        deadlines=deadlines,
        checklists=checklist_dicts,
        today_local=today,
    )
    alerts = [
        ChecklistAlertOut(
            case_id=uuid.UUID(str(a["case_id"])),
            case_title=str(a.get("case_title") or case_titles.get(uuid.UUID(str(a["case_id"])), "")),
            checklist_id=uuid.UUID(str(a["checklist_id"])),
            stage_key=str(a["stage_key"]),
            title=str(a["title"]),
            due_date=a["due_date"],
            days_remaining=int(a["days_remaining"]),
            tier=a["tier"],
            pending_required_count=int(a["pending_required_count"]),
            pending_titles=[str(t) for t in a["pending_titles"]],
        )
        for a in raw_alerts
    ]
    return CaseAlertsOutput(as_of=today, alerts=alerts)
