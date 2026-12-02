"""One-way isolated reading coverage ledger & objective MCP read tracker (TP-3.11)."""
from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, models
from .db import begin_write
from .errors import ErrorCode, WorkbenchError
from .schemas import CoverageItemOut, CoverageLedgerOut

_LOCK = threading.Lock()
# case_id -> file_version_id -> set of pages read (-1 sentinel = full read)
_READ_LOG: dict[uuid.UUID, dict[uuid.UUID, set[int]]] = {}
FULL_SENTINEL = -1


def _now() -> datetime:
    return datetime.now(timezone.utc)


def record_read(
    case_id: uuid.UUID,
    file_version_id: uuid.UUID,
    *,
    page: int | None = None,
    full: bool = False,
) -> None:
    """Record an objective file-version/page read by the MCP agent."""
    with _LOCK:
        per_case = _READ_LOG.setdefault(case_id, {})
        pages = per_case.setdefault(file_version_id, set())
        if full:
            pages.add(FULL_SENTINEL)
        elif page is not None and not isinstance(page, bool) and page >= 1:
            pages.add(page)
        else:
            pages.add(1)


def consume_reads(case_id: uuid.UUID) -> dict[uuid.UUID, set[int]]:
    """Snapshot and reset tracked reads for ``case_id`` when binding to an analysis version."""
    with _LOCK:
        raw = _READ_LOG.pop(case_id, {})
        return {fv: set(pages) for fv, pages in raw.items()}


def _restore_reads(case_id: uuid.UUID, snapshot: Mapping[uuid.UUID, set[int]]) -> None:
    if not snapshot:
        return
    with _LOCK:
        per_case = _READ_LOG.setdefault(case_id, {})
        for fv_id, pages in snapshot.items():
            per_case.setdefault(fv_id, set()).update(pages)


def clear_reads(case_id: uuid.UUID | None = None) -> None:
    with _LOCK:
        if case_id is None:
            _READ_LOG.clear()
        else:
            _READ_LOG.pop(case_id, None)


def _ledger_out(
    case_id: uuid.UUID,
    version_id: uuid.UUID,
    ledger: models.AnalysisCoverageLedger | None,
    items: list[tuple[models.AnalysisCoverageItem, str]],
) -> CoverageLedgerOut:
    item_outs = [
        CoverageItemOut(
            id=row.id,
            material_id=row.material_id,
            material_title=title,
            file_version_id=row.file_version_id,
            read_scope=row.read_scope,  # type: ignore[arg-type]
            pages_read=list(row.pages_read or []),
            total_pages=row.total_pages,
        )
        for row, title in items
    ]
    return CoverageLedgerOut(
        ledger_id=ledger.id if ledger else None,
        case_id=case_id,
        analysis_version_id=version_id,
        actor=ledger.actor if ledger else None,  # type: ignore[arg-type]
        created_at=ledger.created_at if ledger else None,
        full_count=sum(1 for i in item_outs if i.read_scope == "full"),
        partial_count=sum(1 for i in item_outs if i.read_scope == "partial"),
        unread_count=sum(1 for i in item_outs if i.read_scope == "unread"),
        parse_error_count=sum(1 for i in item_outs if i.read_scope == "parse_error"),
        items=item_outs,
    )


def record_ledger_for_version(
    session: Session,
    *,
    case_id: uuid.UUID,
    analysis_version_id: uuid.UUID,
    actor: str = "agent",
    observed_reads: Mapping[uuid.UUID, set[int]] | None = None,
) -> CoverageLedgerOut:
    """Persist an objective reading coverage ledger for ``analysis_version_id``.

    Strictly one-way isolated: never writes to ``materials`` or ``file_versions``.
    """
    begin_write(session)
    reads = dict(observed_reads) if observed_reads is not None else consume_reads(case_id)
    try:
        materials = list(
            session.execute(
                select(models.Material)
                .where(models.Material.case_id == case_id)
                .order_by(models.Material.created_at.asc(), models.Material.id.asc())
            ).scalars().all()
        )

        # 最新 file_version（优先 original_file_version_id）
        all_versions = list(
            session.execute(
                select(models.FileVersion)
                .where(models.FileVersion.case_id == case_id)
                .order_by(models.FileVersion.created_at.desc())
            ).scalars().all()
        )
        fv_by_id = {fv.id: fv for fv in all_versions}
        latest_fv_by_mat: dict[uuid.UUID, models.FileVersion] = {}
        for fv in all_versions:
            latest_fv_by_mat.setdefault(fv.material_id, fv)

        run_ids = [
            fv.active_parse_run_id
            for fv in all_versions
            if fv.active_parse_run_id is not None
        ]
        runs_by_id: dict[uuid.UUID, models.ParseRun] = {}
        unit_counts: dict[uuid.UUID, int] = {}
        if run_ids:
            for run in session.execute(
                select(models.ParseRun).where(models.ParseRun.id.in_(run_ids))
            ).scalars().all():
                runs_by_id[run.id] = run
            for run_id, cnt in session.execute(
                select(models.ParseUnit.parse_run_id, func.count(models.ParseUnit.id))
                .where(models.ParseUnit.parse_run_id.in_(run_ids))
                .group_by(models.ParseUnit.parse_run_id)
            ).all():
                unit_counts[run_id] = int(cnt)

        ledger = models.AnalysisCoverageLedger(
            id=uuid.uuid4(),
            case_id=case_id,
            analysis_version_id=analysis_version_id,
            actor=actor,
            created_at=_now(),
        )
        session.add(ledger)
        session.flush()

        created_pairs: list[tuple[models.AnalysisCoverageItem, str]] = []
        for mat in materials:
            fv = (
                fv_by_id.get(mat.original_file_version_id)
                if mat.original_file_version_id
                else latest_fv_by_mat.get(mat.id)
            )
            fv_id = fv.id if fv else None
            run = runs_by_id.get(fv.active_parse_run_id) if fv and fv.active_parse_run_id else None
            total_pages = unit_counts.get(run.id) if run else None

            read_pages_raw = set(reads.get(fv_id, set())) if fv_id else set()
            pages_list = sorted(p for p in read_pages_raw if p > 0)

            if run is None or run.status in ("failed", "unsupported"):
                scope = "parse_error"
            elif read_pages_raw and (
                FULL_SENTINEL in read_pages_raw
                or (total_pages is not None and total_pages > 0 and len(pages_list) >= total_pages)
            ):
                scope = "full"
            elif read_pages_raw:
                scope = "partial"
            else:
                scope = "unread"

            item = models.AnalysisCoverageItem(
                id=uuid.uuid4(),
                case_id=case_id,
                ledger_id=ledger.id,
                material_id=mat.id,
                file_version_id=fv_id,
                read_scope=scope,
                pages_read=pages_list,
                total_pages=total_pages,
                created_at=_now(),
            )
            session.add(item)
            created_pairs.append((item, mat.display_name))

        session.flush()
        audit.record(
            session,
            operation="coverage_ledger.record",
            target_type="analysis_coverage_ledger",
            target_id=ledger.id,
            case_id=case_id,
        )
        session.commit()
    except Exception:
        if observed_reads is None:
            _restore_reads(case_id, reads)
        raise
    return _ledger_out(case_id, analysis_version_id, ledger, created_pairs)


def get_ledger_for_version(
    session: Session,
    *,
    case_id: uuid.UUID,
    analysis_id: uuid.UUID,
    version_id: uuid.UUID,
) -> CoverageLedgerOut:
    version = session.get(models.AnalysisVersion, version_id)
    if version is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "分析版本不存在")
    if version.case_id != case_id or version.analysis_id != analysis_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "分析版本不属于当前案件或分析")

    ledger = session.execute(
        select(models.AnalysisCoverageLedger).where(
            models.AnalysisCoverageLedger.case_id == case_id,
            models.AnalysisCoverageLedger.analysis_version_id == version_id,
        )
    ).scalar_one_or_none()
    if ledger is None:
        return _ledger_out(case_id, version_id, None, [])

    rows = session.execute(
        select(models.AnalysisCoverageItem, models.Material.display_name)
        .join(models.Material, models.Material.id == models.AnalysisCoverageItem.material_id)
        .where(
            models.AnalysisCoverageItem.case_id == case_id,
            models.AnalysisCoverageItem.ledger_id == ledger.id,
        )
        .order_by(models.Material.created_at.asc(), models.AnalysisCoverageItem.id.asc())
    ).all()
    return _ledger_out(case_id, version_id, ledger, [(r, title) for r, title in rows])
