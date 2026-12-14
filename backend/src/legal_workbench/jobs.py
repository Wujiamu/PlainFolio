"""Job records, retry and status reporting shared by worker and transports."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import cases, models
from .db import begin_write
from .errors import ErrorCode, WorkbenchError
from .schemas import GetJobStatusOutput, JobItemError, JobStatus


def job_or_error(session: Session, case_id: uuid.UUID, job_id: uuid.UUID) -> models.Job:
    job = session.get(models.Job, job_id)
    if job is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "任务不存在", {"job_id": str(job_id)})
    if job.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "任务不属于该案件", {"job_id": str(job_id)})
    return job


def get_job_status(session: Session, *, case_id: uuid.UUID, job_id: uuid.UUID) -> GetJobStatusOutput:
    job = job_or_error(session, case_id, job_id)
    errors: list[JobItemError] = []
    if job.kind == "import":
        rows = session.execute(
            select(models.IntakeItem).where(models.IntakeItem.intake_id == job.target_id,
                                            models.IntakeItem.status == "failed")
            .order_by(models.IntakeItem.relative_source)
        ).scalars().all()
        errors = [JobItemError(item_id=row.id, error_code=row.error_code or "unknown",
                               message=row.error_message or "") for row in rows]
    elif job.kind == "parse":
        rows = session.execute(
            select(models.ParseUnit).where(models.ParseUnit.parse_run_id == job.target_id,
                                           models.ParseUnit.status == "failed")
            .order_by(models.ParseUnit.unit_key)
        ).scalars().all()
        errors = [JobItemError(item_id=row.id, error_code="parse_failed",
                               message=row.error or "") for row in rows]
    return GetJobStatusOutput(
        job_id=job.id, status=JobStatus(job.status),
        completed_units=job.completed_units, total_units=job.total_units, errors=errors,
    )


def retry_job(session: Session, *, case_id: uuid.UUID, job_id: uuid.UUID) -> models.Job:
    from . import imports, parsing

    job = job_or_error(session, case_id, job_id)
    cases.lock_case_writable(session, case_id)
    job = session.get(models.Job, job.id, with_for_update=True, populate_existing=True)
    if job.status == "running":
        raise WorkbenchError(ErrorCode.CONFLICT, "任务正在运行，不能重试",
                             {"job_id": str(job_id)})
    if job.kind == "import":
        return imports.reset_job_for_retry(session, job.id)
    if job.status == "queued":
        session.commit()
        return job
    run = session.get(models.ParseRun, job.target_id)
    if run is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "解析版本不存在", {"job_id": str(job_id)})
    existing = session.execute(
        select(models.Job).join(models.ParseRun, models.Job.target_id == models.ParseRun.id)
        .where(models.Job.case_id == case_id, models.Job.kind == "parse",
               models.ParseRun.file_version_id == run.file_version_id,
               models.ParseRun.config["retry_of_job_id"].astext == str(job_id))
        .order_by(models.ParseRun.sequence).limit(1)
    ).scalar_one_or_none()
    if existing is not None:
        session.commit()
        return existing
    _, new_job_id = parsing.create_parse_run(
        session, case_id=case_id, file_version_id=run.file_version_id,
        force_ocr_pages=run.config.get("force_ocr_pages"), retry_of_job_id=job_id,
    )
    return session.get(models.Job, new_job_id)


def update_progress(session: Session, job_id: uuid.UUID, *, completed: int | None = None,
                    total: int | None = None, status: str | None = None,
                    error: str | None = None) -> None:
    begin_write(session)
    job = session.get(models.Job, job_id)
    if job is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "任务不存在", {"job_id": str(job_id)})
    if completed is not None:
        job.completed_units = completed
    if total is not None:
        job.total_units = total
    if status is not None:
        job.status = status
    if error is not None:
        job.error = error
    session.commit()
