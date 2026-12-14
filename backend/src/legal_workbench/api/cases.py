"""Case endpoints."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import cases, checklists, facts_timeline, inbox, time_entries
from ..config import load_settings
from ..schemas import (ArchiveCaseInput, CaseAlertsOutput, CaseChecklistsOutput,
                       CaseMetadataInput, CaseOverview, CaseScheduleInput,
                       CreateCaseInput, CreateCaseOutput, CreateFactEventInput,
                       DashboardDeadlinesOutput, DashboardOutput, FactEventOut,
                       FactEventTrack, FactTimelineOutput, InitChecklistInput,
                       ListCasesOutput, RemoveChecklistItemInput, RemoveFactEventInput,
                       ReviewInboxDomain, ReviewInboxOutput, StageChecklistOut,
                       UpdateChecklistItemInput, UpdateFactEventInput,
                       WorkloadProjectionOutput)
from ..errors import ErrorCode, WorkbenchError
from .ids import uuid_of
from .deps import Guarded, get_db, require_module

router = APIRouter(prefix="/api/v1", tags=["cases"], dependencies=[Guarded])

# 阶段核查清单与其告警属于 progress 功能面：模块关闭时整组 404，而不是返回
# 一份前端无法维护的清单。``/dashboard/deadlines`` 是独立的案件期限看板，
# 保持核心可用。
_checklists_gate = [Depends(require_module("progress"))]


@router.post("/cases", response_model=CreateCaseOutput)
def create_case(payload: CreateCaseInput,
                session: Session = Depends(get_db)) -> CreateCaseOutput:
    return cases.create_case(
        session,
        title=payload.title,
        description=payload.description,
        case_number=payload.case_number,
        plaintiff=payload.plaintiff,
        defendant=payload.defendant,
        work_status=payload.work_status,
    )


@router.get("/cases", response_model=ListCasesOutput)
def list_cases(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
               archived: bool | None = Query(None),
               q: str | None = Query(None, max_length=200),
               work_status: str | None = Query(None),
               deadline_filter: str | None = Query(None),
               sort_by: str = Query("created_at"),
               sort_dir: str = Query("asc"),
               session: Session = Depends(get_db)) -> ListCasesOutput:
    return cases.list_cases(
        session, offset=offset, limit=limit, archived=archived,
        q=q, work_status=work_status, deadline_filter=deadline_filter,
        sort_by=sort_by, sort_dir=sort_dir,
    )


@router.get("/dashboard", response_model=DashboardOutput)
def dashboard(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
              q: str | None = Query(None, max_length=200),
              work_status: str | None = Query(None),
              deadline_filter: str | None = Query(None),
              sort_by: str = Query("next_due"),
              sort_dir: str = Query("asc"),
              session: Session = Depends(get_db)) -> DashboardOutput:
    return cases.dashboard(
        session, offset=offset, limit=limit,
        q=q, work_status=work_status, deadline_filter=deadline_filter,
        sort_by=sort_by, sort_dir=sort_dir,
    )


@router.get("/dashboard/deadlines", response_model=DashboardDeadlinesOutput)
def dashboard_deadlines(session: Session = Depends(get_db)) -> DashboardDeadlinesOutput:
    """首页期限时间轴：全部未归档案件的期限，不分页（不受 /dashboard 50 条限制）。"""
    return cases.dashboard_deadlines(session)


@router.get("/dashboard/workload", response_model=WorkloadProjectionOutput)
def dashboard_workload(
    month: str | None = Query(None, max_length=7),
    session: Session = Depends(get_db),
) -> WorkloadProjectionOutput:
    """P2-H8: 跨案工时负荷与期限月历密度投影（只读）。"""
    return time_entries.get_workload_projection(session, month=month)


@router.get("/cases/{case_id}", response_model=CaseOverview)
def get_case(case_id: str, session: Session = Depends(get_db)) -> CaseOverview:
    return cases.get_case(session, uuid_of(case_id, "case_id"))


@router.patch("/cases/{case_id}/metadata", response_model=CaseOverview)
def update_metadata(case_id: str, payload: CaseMetadataInput,
                    session: Session = Depends(get_db)) -> CaseOverview:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    return cases.update_metadata(session, payload)


@router.patch("/cases/{case_id}/schedule", response_model=CaseOverview)
def update_schedule(case_id: str, payload: CaseScheduleInput,
                    session: Session = Depends(get_db)) -> CaseOverview:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    return cases.update_schedule(session, payload)


@router.post("/cases/{case_id}/archive", response_model=CaseOverview)
def archive_case(case_id: str, payload: ArchiveCaseInput,
                 session: Session = Depends(get_db)) -> CaseOverview:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    return cases.archive_case(session, payload)


@router.post("/cases/{case_id}/unarchive", response_model=CaseOverview)
def unarchive_case(case_id: str, payload: ArchiveCaseInput,
                   session: Session = Depends(get_db)) -> CaseOverview:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    return cases.unarchive_case(session, payload)


@router.get("/cases/{case_id}/review-inbox", response_model=ReviewInboxOutput)
def review_inbox(
    case_id: str,
    domain: ReviewInboxDomain | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_db),
) -> ReviewInboxOutput:
    return inbox.list_pending_reviews(
        session,
        uuid_of(case_id, "case_id"),
        domain=domain,
        enabled_modules=load_settings().enabled_modules,
        offset=offset,
        limit=limit,
    )


@router.get("/dashboard/alerts", response_model=CaseAlertsOutput)
def dashboard_alerts(session: Session = Depends(get_db)) -> CaseAlertsOutput:
    return checklists.list_deadline_alerts(session)


@router.get("/cases/{case_id}/alerts", response_model=CaseAlertsOutput,
            dependencies=_checklists_gate)
def case_alerts(case_id: str, session: Session = Depends(get_db)) -> CaseAlertsOutput:
    return checklists.list_deadline_alerts(session, case_id=uuid_of(case_id, "case_id"))


@router.get("/cases/{case_id}/checklists", response_model=CaseChecklistsOutput,
            dependencies=_checklists_gate)
def list_checklists(case_id: str, session: Session = Depends(get_db)) -> CaseChecklistsOutput:
    return checklists.list_case_checklists(session, uuid_of(case_id, "case_id"))


@router.post("/cases/{case_id}/checklists/init", response_model=StageChecklistOut,
             dependencies=_checklists_gate)
def init_checklist(
    case_id: str,
    payload: InitChecklistInput,
    session: Session = Depends(get_db),
) -> StageChecklistOut:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    return checklists.init_checklist(session, payload)


@router.patch(
    "/cases/{case_id}/checklists/{checklist_id}/items/{item_id}",
    response_model=StageChecklistOut,
    dependencies=_checklists_gate,
)
def update_checklist_item(
    case_id: str,
    checklist_id: str,
    item_id: str,
    payload: UpdateChecklistItemInput,
    session: Session = Depends(get_db),
) -> StageChecklistOut:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    if uuid_of(checklist_id, "checklist_id") != payload.checklist_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核查清单标识不一致")
    if uuid_of(item_id, "item_id") != payload.item_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核查项标识不一致")
    return checklists.update_item(session, payload)


@router.post(
    "/cases/{case_id}/checklists/{checklist_id}/items/{item_id}/remove",
    response_model=StageChecklistOut,
    dependencies=_checklists_gate,
)
def remove_checklist_item(
    case_id: str,
    checklist_id: str,
    item_id: str,
    payload: RemoveChecklistItemInput,
    session: Session = Depends(get_db),
) -> StageChecklistOut:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    if uuid_of(checklist_id, "checklist_id") != payload.checklist_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核查清单标识不一致")
    if uuid_of(item_id, "item_id") != payload.item_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核查项标识不一致")
    return checklists.remove_item(session, payload)


@router.get("/cases/{case_id}/fact-events", response_model=FactTimelineOutput)
def list_fact_events(
    case_id: str,
    track: FactEventTrack | None = Query(None),
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
    session: Session = Depends(get_db),
) -> FactTimelineOutput:
    return facts_timeline.list_events(
        session,
        uuid_of(case_id, "case_id"),
        track=track,
        from_date=from_date,
        to_date=to_date,
    )


@router.post("/cases/{case_id}/fact-events", response_model=FactEventOut)
def create_fact_event(
    case_id: str,
    payload: CreateFactEventInput,
    session: Session = Depends(get_db),
) -> FactEventOut:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    return facts_timeline.create_event(session, payload, actor="human")


@router.patch("/cases/{case_id}/fact-events/{event_id}", response_model=FactEventOut)
def update_fact_event(
    case_id: str,
    event_id: str,
    payload: UpdateFactEventInput,
    session: Session = Depends(get_db),
) -> FactEventOut:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    if uuid_of(event_id, "event_id") != payload.event_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "事实事件标识不一致")
    return facts_timeline.update_event(session, payload, actor="human")


@router.post("/cases/{case_id}/fact-events/{event_id}/remove", response_model=FactEventOut)
def remove_fact_event(
    case_id: str,
    event_id: str,
    payload: RemoveFactEventInput,
    session: Session = Depends(get_db),
) -> FactEventOut:
    if uuid_of(case_id, "case_id") != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")
    if uuid_of(event_id, "event_id") != payload.event_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "事实事件标识不一致")
    return facts_timeline.remove_event(session, payload)
