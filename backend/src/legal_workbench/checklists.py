"""阶段兜底材料核查清单与 7/3/0 天到期预警服务（含办案进度节点期限联动）。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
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


#: 节点状态一旦落到这些值，该节点对应的事项就不再需要提醒。
#: ``occurred`` 是「事件」类节点的办结态，其余为阶段/程序/工作的办结或取消态。
_CLOSED_NODE_STATES = frozenset({"completed", "skipped", "cancelled", "done", "occurred"})


def _shanghai_date(value: datetime | None) -> date | None:
    """节点日期按上海日历取日，与 ``_local_today`` 同一口径。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo("Asia/Shanghai")).date()


def _progress_node_deadlines(
    session: Session,
    case_ids: list[uuid.UUID],
    case_titles: dict[uuid.UUID, str],
) -> list[dict[str, object]]:
    """把同案活动节点的 ``date_end`` / ``date_start`` 投影成可借用的期限。

    节点是期限的稳定来源：键固定为 ``(case_id, progress_node_id)``，标题不参与
    匹配，因此同名的独立手工期限不会被节点覆盖，也不会被节点顶替。已完成、
    已取消的节点仍给出日期但标 ``completed=True``，交给规则层跳过；已删除的
    节点不提供日期。绑定节点的清单只认节点这一条路径，不回落标题/阶段。
    """
    if not case_ids:
        return []
    nodes = session.execute(
        select(models.ProgressNode).where(
            models.ProgressNode.case_id.in_(case_ids),
            models.ProgressNode.removed_at.is_(None),
        )
    ).scalars().all()
    deadlines: list[dict[str, object]] = []
    for node in nodes:
        due = _shanghai_date(node.date_end or node.date_start)
        if due is None:
            continue
        deadlines.append({
            "case_id": str(node.case_id),
            "case_title": case_titles.get(node.case_id, ""),
            "progress_node_id": str(node.id),
            "due": due,
            "completed": node.state in _CLOSED_NODE_STATES,
        })
    return deadlines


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
    """将核查清单主表及其按 position 排序的活动核查项装配为输出模型。"""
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
    """列出案件未删除的阶段核查清单、核查项及内置阶段模板列表。"""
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
    """按模板或自定义核查项初始化阶段核查清单并写入审计。

    若关联办案进度节点，校验节点存在、未删除且同案；支持显式传入核查项或按 stage_key 自动匹配模板。
    """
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
    """按期望修订号更新核查项状态、关联材料、备注、标题或必选标记。

    支持 ``clear_material`` 清除材料绑定，``note`` 通过 ``model_fields_set`` 支持显式清空；
    采用 CAS 修订校验防并发覆盖，完成后返回所属清单的最新全貌。
    """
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
    """按期望修订号软删除核查清单中的指定核查项并写入审计记录。"""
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
    """计算活动案件（或指定未归档案件）的 7/3/0 天到期预警列表。

    以上海本地日历日为基准合并手工期限与进度节点期限；已归档案件不产生预警，
    绑定了进度节点的清单只认 ``progress_node_id`` 对应期限，不回落匹配同名手工期限。
    """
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
    # 节点期限与手工期限并列存在：节点项只带 progress_node_id，手工项保留标题。
    deadlines.extend(_progress_node_deadlines(session, case_ids, case_titles))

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

    checklist_dicts: list[dict[str, object]] = []
    # 绑定节点的清单只认 progress_node_id：匹配副本去掉标题与阶段，节点办结或
    # 删除后不会回落命中同名手工期限；标题/阶段在评估后按 id 原样还原。
    node_bound: dict[uuid.UUID, tuple[str, str]] = {}
    for cl in checklists:
        entry: dict[str, object] = {
            "id": str(cl.id),
            "case_id": str(cl.case_id),
            "progress_node_id": str(cl.progress_node_id) if cl.progress_node_id else None,
            "stage_key": cl.stage_key,
            "title": cl.title,
            "due_date": cl.due_date,
            "items": items_by_cl.get(cl.id, []),
        }
        if cl.progress_node_id is not None:
            node_bound[cl.id] = (cl.title, cl.stage_key)
            entry["title"] = ""
            entry["stage_key"] = ""
        checklist_dicts.append(entry)

    raw_alerts = checklist_rules.evaluate_deadline_alerts(
        deadlines=deadlines,
        checklists=checklist_dicts,
        today_local=today,
    )
    for raw in raw_alerts:
        original = node_bound.get(uuid.UUID(str(raw["checklist_id"])))
        if original is not None:
            raw["title"], raw["stage_key"] = original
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
