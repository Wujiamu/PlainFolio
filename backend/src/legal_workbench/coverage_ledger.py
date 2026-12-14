"""One-way isolated reading coverage ledger & objective MCP read tracker (TP-3.11)."""
from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, models
from .db import begin_write
from .errors import ErrorCode, WorkbenchError
from .schemas import CoverageItemOut, CoverageLedgerOut

_LOCK = threading.Lock()
# A fragment-producing unit status: these are the units a full read must cover.
_TEXT_UNIT_STATUSES = ("extracted", "ocr_done")


@dataclass
class ReadTrace:
    """What one MCP session actually read from a single file version.

    ``segments`` are the immutable fragments returned *in full* by
    ``read_source`` / ``search_case``.  ``pages`` only holds pages an explicit
    page-only read named; there is no implicit "page 1".  A trace is evidence,
    not a verdict: the ledger decides coverage against the version's *active*
    parse run, so reads left over from an older run cannot inflate the current
    one.
    """

    segments: set[uuid.UUID] = field(default_factory=set)
    pages: set[int] = field(default_factory=set)
    full: bool = False


# case_id -> file_version_id -> observed reads (process-local, never persisted
# outside the ledger itself; a failure restores the snapshot).
_READ_LOG: dict[uuid.UUID, dict[uuid.UUID, ReadTrace]] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _has_reads(trace: ReadTrace) -> bool:
    return bool(trace.segments or trace.pages or trace.full)


def record_read(
    case_id: uuid.UUID,
    file_version_id: uuid.UUID,
    *,
    segment_id: uuid.UUID | None = None,
    page: int | None = None,
    full: bool = False,
) -> None:
    """Record an objective file-version/page read by the MCP agent.

    A read is identified by the fragment it returned in full.  A page is only
    recorded when the caller actually supplied one: inventing "page 1" for an
    unlocated paragraph would claim a page nobody read.
    """
    with _LOCK:
        per_case = _READ_LOG.setdefault(case_id, {})
        trace = per_case.setdefault(file_version_id, ReadTrace())
        if segment_id is not None:
            trace.segments.add(segment_id)
        if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
            trace.pages.add(page)
        if full:
            trace.full = True


def consume_reads(case_id: uuid.UUID) -> dict[uuid.UUID, ReadTrace]:
    """Snapshot and reset tracked reads for ``case_id`` when binding to a version."""
    with _LOCK:
        raw = _READ_LOG.pop(case_id, {})
        return {
            fv: ReadTrace(set(trace.segments), set(trace.pages), trace.full)
            for fv, trace in raw.items()
        }


def restore_reads(case_id: uuid.UUID, snapshot: Mapping[uuid.UUID, ReadTrace]) -> None:
    """Merge a snapshot back after a failed save so no observation is lost."""
    if not snapshot:
        return
    with _LOCK:
        per_case = _READ_LOG.setdefault(case_id, {})
        for fv_id, trace in snapshot.items():
            current = per_case.setdefault(fv_id, ReadTrace())
            current.segments.update(trace.segments)
            current.pages.update(trace.pages)
            current.full = current.full or trace.full


def clear_reads(case_id: uuid.UUID | None = None) -> None:
    with _LOCK:
        if case_id is None:
            _READ_LOG.clear()
        else:
            _READ_LOG.pop(case_id, None)


def _locator_page(locator: Mapping | None) -> int | None:
    page = (locator or {}).get("page")
    if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
        return page
    return None


def _read_state(
    run: models.ParseRun | None,
    trace: ReadTrace,
    units: list[tuple[uuid.UUID, str]],
    segments: list[tuple[uuid.UUID, uuid.UUID, Mapping]],
) -> tuple[str, list[int], int | None]:
    """Resolve one version's scope from its active run and the observed reads.

    Full requires a *complete* parse run whose every text-bearing unit is
    covered; a partial run can never be reported as full.  Page numbers come
    from the locators of the covered fragments, so a paragraph without a page
    counts as a unit and never fabricates one.
    """
    if run is None:
        return "parse_error", [], None
    if run.status in ("failed", "unsupported"):
        return "parse_error", [], (len(units) if units else None)

    segments_by_unit: dict[uuid.UUID, set[uuid.UUID]] = {}
    pages_by_unit: dict[uuid.UUID, set[int]] = {}
    for segment_id, unit_id, locator in segments:
        segments_by_unit.setdefault(unit_id, set()).add(segment_id)
        page = _locator_page(locator)
        if page is not None:
            pages_by_unit.setdefault(unit_id, set()).add(page)

    read_segments = trace.segments & {segment_id for segment_id, _unit, _loc in segments}
    covered_units = {
        unit_id for unit_id, unit_segments in segments_by_unit.items()
        if unit_segments and unit_segments <= trace.segments
    }
    effective_units = {unit_id for unit_id, status in units if status in _TEXT_UNIT_STATUSES}

    pages = set(trace.pages)
    for unit_id in covered_units:
        pages |= pages_by_unit.get(unit_id, set())

    total_pages = len(units) if units else None
    fully_read = bool(effective_units) and effective_units <= covered_units
    if run.status == "complete" and (trace.full or fully_read):
        return "full", sorted(pages), total_pages
    if read_segments or trace.pages or trace.full:
        return "partial", sorted(pages), total_pages
    return "unread", sorted(pages), total_pages


def _ledger_out(
    case_id: uuid.UUID,
    version_id: uuid.UUID,
    ledger: models.AnalysisCoverageLedger | None,
    items: list[tuple[models.AnalysisCoverageItem, str, str | None]],
) -> CoverageLedgerOut:
    item_outs = [
        CoverageItemOut(
            id=row.id,
            material_id=row.material_id,
            material_title=title,
            file_version_id=row.file_version_id,
            file_version_kind=kind,  # type: ignore[arg-type]
            read_scope=row.read_scope,  # type: ignore[arg-type]
            pages_read=list(row.pages_read or []),
            total_pages=row.total_pages,
        )
        for row, title, kind in items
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
    observed_reads: Mapping[uuid.UUID, ReadTrace] | None = None,
    commit: bool = True,
) -> CoverageLedgerOut:
    """Persist an objective reading coverage ledger for ``analysis_version_id``.

    Strictly one-way isolated: never writes to ``materials`` or ``file_versions``.
    ``commit=False`` leaves the transaction open so the caller can commit the
    ledger together with the analysis version it describes.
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
        versions = list(
            session.execute(
                select(models.FileVersion)
                .where(models.FileVersion.case_id == case_id)
                .order_by(models.FileVersion.created_at.asc(), models.FileVersion.id.asc())
            ).scalars().all()
        )
        fv_by_id = {fv.id: fv for fv in versions}
        latest_by_mat: dict[uuid.UUID, models.FileVersion] = {}
        versions_by_mat: dict[uuid.UUID, list[models.FileVersion]] = {}
        for fv in versions:
            latest_by_mat[fv.material_id] = fv  # ascending order -> newest wins
            versions_by_mat.setdefault(fv.material_id, []).append(fv)

        run_ids = [fv.active_parse_run_id for fv in versions if fv.active_parse_run_id]
        runs_by_id: dict[uuid.UUID, models.ParseRun] = {}
        units_by_run: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = {}
        segments_by_run: dict[uuid.UUID, list[tuple[uuid.UUID, uuid.UUID, Mapping]]] = {}
        if run_ids:
            for run in session.execute(
                select(models.ParseRun).where(models.ParseRun.id.in_(run_ids))
            ).scalars().all():
                runs_by_id[run.id] = run
            for run_id, unit_id, status in session.execute(
                select(models.ParseUnit.parse_run_id, models.ParseUnit.id, models.ParseUnit.status)
                .where(models.ParseUnit.parse_run_id.in_(run_ids))
            ).all():
                units_by_run.setdefault(run_id, []).append((unit_id, status))
            for run_id, segment_id, unit_id, locator in session.execute(
                select(models.Segment.parse_run_id, models.Segment.id,
                       models.Segment.parse_unit_id, models.Segment.locator)
                .where(models.Segment.parse_run_id.in_(run_ids))
            ).all():
                segments_by_run.setdefault(run_id, []).append((segment_id, unit_id, locator))

        ledger = models.AnalysisCoverageLedger(
            id=uuid.uuid4(),
            case_id=case_id,
            analysis_version_id=analysis_version_id,
            actor=actor,
            created_at=_now(),
        )
        session.add(ledger)
        session.flush()

        created_pairs: list[tuple[models.AnalysisCoverageItem, str, str | None]] = []
        for mat in materials:
            baseline = (
                fv_by_id.get(mat.original_file_version_id)
                if mat.original_file_version_id
                else latest_by_mat.get(mat.id)
            )
            candidates: list[models.FileVersion | None] = [baseline]
            # A read working/registered version is listed as its own row; the
            # unread baseline stays visible instead of being replaced by it.
            for fv in versions_by_mat.get(mat.id, []):
                if baseline is not None and fv.id == baseline.id:
                    continue
                trace = reads.get(fv.id)
                if trace is not None and _has_reads(trace):
                    candidates.append(fv)

            for fv in candidates:
                fv_id = fv.id if fv else None
                run = runs_by_id.get(fv.active_parse_run_id) if fv and fv.active_parse_run_id else None
                trace = reads.get(fv_id, ReadTrace()) if fv_id else ReadTrace()
                scope, pages, total_pages = _read_state(
                    run, trace,
                    units_by_run.get(run.id, []) if run else [],
                    segments_by_run.get(run.id, []) if run else [],
                )
                item = models.AnalysisCoverageItem(
                    id=uuid.uuid4(),
                    case_id=case_id,
                    ledger_id=ledger.id,
                    material_id=mat.id,
                    file_version_id=fv_id,
                    read_scope=scope,
                    pages_read=pages,
                    total_pages=total_pages,
                    created_at=_now(),
                )
                session.add(item)
                created_pairs.append((item, mat.display_name, fv.kind if fv else None))

        session.flush()
        audit.record(
            session,
            operation="coverage_ledger.record",
            target_type="analysis_coverage_ledger",
            target_id=ledger.id,
            case_id=case_id,
        )
        if commit:
            session.commit()
        else:
            session.flush()
    except Exception:
        if observed_reads is None:
            restore_reads(case_id, reads)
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
        select(models.AnalysisCoverageItem, models.Material.display_name,
               models.FileVersion.kind)
        .join(models.Material, models.Material.id == models.AnalysisCoverageItem.material_id)
        .outerjoin(models.FileVersion,
                   models.FileVersion.id == models.AnalysisCoverageItem.file_version_id)
        .where(
            models.AnalysisCoverageItem.case_id == case_id,
            models.AnalysisCoverageItem.ledger_id == ledger.id,
        )
        .order_by(models.Material.created_at.asc(),
                  models.AnalysisCoverageItem.created_at.asc(),
                  models.AnalysisCoverageItem.id.asc())
    ).all()
    return _ledger_out(case_id, version_id, ledger,
                       [(row, title, kind) for row, title, kind in rows])
