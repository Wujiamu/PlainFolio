"""Billable-hour HTTP endpoints (actor=human, entry=local-web).

Timer start/stop, manual entries, soft delete, day view + per-title summary.
Writes are rejected while the case is archived.
"""
from __future__ import annotations

from datetime import date
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from .. import time_entries
from ..errors import ErrorCode, WorkbenchError
from ..schemas import (AddTimeEntryInput, ExportCaseTimeInput, RateCategoriesOutput,
                       RemoveTimeEntryInput, SaveRateCategoryInput, StartTimerInput,
                       StopTimerInput, TimeDayOutput, TimeEntryOut)
from .deps import Guarded, get_db, require_module
from .ids import uuid_of

router = APIRouter(prefix="/api/v1", tags=["time"],
                   dependencies=[Guarded, Depends(require_module("time"))])

def _check_case(path_value: str, body_value) -> None:
    if uuid_of(path_value, "case_id") != body_value:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "案件标识不一致")


@router.get("/cases/{case_id}/time", response_model=TimeDayOutput)
def get_day(case_id: str, work_date: date = Query(...),
            session: Session = Depends(get_db)) -> TimeDayOutput:
    return time_entries.day(session, uuid_of(case_id, "case_id"), work_date)


@router.post("/cases/{case_id}/time/start", response_model=TimeEntryOut)
def start_timer(case_id: str, payload: StartTimerInput,
                session: Session = Depends(get_db)) -> TimeEntryOut:
    _check_case(case_id, payload.case_id)
    return time_entries.start_timer(session, payload)


@router.post("/cases/{case_id}/time/entries/{entry_id}/stop", response_model=TimeEntryOut)
def stop_timer(case_id: str, entry_id: str, payload: StopTimerInput,
               session: Session = Depends(get_db)) -> TimeEntryOut:
    _check_case(case_id, payload.case_id)
    if uuid_of(entry_id, "entry_id") != payload.entry_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "工时记录标识不一致")
    return time_entries.stop_timer(session, payload)


@router.post("/cases/{case_id}/time/entries", response_model=TimeEntryOut)
def add_manual(case_id: str, payload: AddTimeEntryInput,
               session: Session = Depends(get_db)) -> TimeEntryOut:
    _check_case(case_id, payload.case_id)
    return time_entries.add_manual(session, payload)


@router.post("/cases/{case_id}/time/entries/{entry_id}/remove", response_model=TimeEntryOut)
def remove_entry(case_id: str, entry_id: str, payload: RemoveTimeEntryInput,
                 session: Session = Depends(get_db)) -> TimeEntryOut:
    _check_case(case_id, payload.case_id)
    if uuid_of(entry_id, "entry_id") != payload.entry_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "工时记录标识不一致")
    return time_entries.remove_entry(session, payload)


@router.get("/time/rates", response_model=RateCategoriesOutput)
def list_rates(session: Session = Depends(get_db)) -> RateCategoriesOutput:
    return time_entries.list_rate_categories(session)


@router.post("/time/rates", response_model=RateCategoriesOutput)
def save_rate(payload: SaveRateCategoryInput,
              session: Session = Depends(get_db)) -> RateCategoriesOutput:
    return time_entries.save_rate_category(session, payload)


@router.get("/cases/{case_id}/time/export")
def export_case_time(
    case_id: str,
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
    rate_category: str | None = Query(None, max_length=64),
    fmt: Literal["csv"] = Query("csv"),
    session: Session = Depends(get_db),
) -> Response:
    payload = ExportCaseTimeInput(
        case_id=uuid_of(case_id, "case_id"),
        from_date=from_date,
        to_date=to_date,
        rate_category=rate_category,
        fmt=fmt,
    )
    body, media_type = time_entries.export_case_time_csv(session, payload)
    encoded_name = quote("工时表.csv")
    return Response(
        body,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"time_entries.csv\"; filename*=UTF-8''{encoded_name}",
            "X-Content-Type-Options": "nosniff",
        },
    )
