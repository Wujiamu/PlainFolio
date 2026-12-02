"""Read-only aggregation of all pending Agent/review items across a single case."""
from __future__ import annotations

from typing import Iterable
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .errors import ErrorCode, WorkbenchError
from .modules import ALL_MODULES
from .schemas import ReviewInboxDomain, ReviewInboxItem, ReviewInboxOutput

_DOMAIN_MODULE: dict[ReviewInboxDomain, str] = {
    "annotations": "notes",
    "analyses": "notes",
    "progress": "progress",
    "graph": "graph",
    "evidence": "evidence",
    "claims": "claims",
}

_CHANGE_SOURCES: tuple[tuple[ReviewInboxDomain, type, str, str], ...] = (
    ("progress", models.ProgressChange, "办案进度变更", "progress"),
    ("graph", models.GraphChange, "关系图变更", "graph"),
    ("evidence", models.EvidenceChange, "证据目录变更", "evidence"),
    ("claims", models.ClaimChange, "诉请金额变更", "claims"),
)


def _clip(text: str, limit: int = 160) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _file_info(session: Session, file_version_id: uuid.UUID | None) -> tuple[str | None, bool]:
    if file_version_id is None:
        return None, False
    row = session.execute(
        select(models.Material.display_name, models.StoredObject.relative_path)
        .join(models.FileVersion, models.FileVersion.material_id == models.Material.id)
        .join(models.StoredObject, models.FileVersion.stored_object_id == models.StoredObject.id)
        .where(models.FileVersion.id == file_version_id)
    ).first()
    if row is None:
        return None, False
    name, rel = row
    lower = (rel or "").lower()
    raster = lower.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"))
    return name, raster


def _segment_preview(session: Session, case_id: uuid.UUID,
                     segment_id: uuid.UUID) -> tuple[uuid.UUID | None, int | None, str | None, str | None, bool]:
    seg = session.get(models.Segment, segment_id)
    if seg is None or seg.case_id != case_id:
        return None, None, None, None, False
    run = session.get(models.ParseRun, seg.parse_run_id)
    fv_id = run.file_version_id if run is not None else None
    page = seg.locator.get("page") if isinstance(seg.locator, dict) else None
    page_int = page if isinstance(page, int) and page >= 1 else None
    file_name, raster = _file_info(session, fv_id)
    return fv_id, page_int, _clip(seg.text, 200), file_name, raster


def list_pending_reviews(
    session: Session,
    case_id: uuid.UUID,
    *,
    domain: ReviewInboxDomain | None = None,
    enabled_modules: Iterable[str] | None = None,
    offset: int = 0,
    limit: int = 50,
) -> ReviewInboxOutput:
    """Aggregate pending Agent proposals and unreviewed annotations/analyses for one case."""
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在", {"case_id": str(case_id)})

    active_modules = set(ALL_MODULES if enabled_modules is None else enabled_modules)
    allowed_domains = {d for d, mod in _DOMAIN_MODULE.items() if mod in active_modules}
    counts: dict[str, int] = {d: 0 for d in _DOMAIN_MODULE if d in allowed_domains}
    collected: list[ReviewInboxItem] = []

    if "annotations" in allowed_domains:
        rows = session.execute(
            select(models.Annotation)
            .where(
                models.Annotation.case_id == case_id,
                models.Annotation.author == "agent",
                models.Annotation.reviewed_text.is_(None),
                models.Annotation.revision == 0,
            )
            .order_by(models.Annotation.created_at.desc())
        ).scalars().all()
        counts["annotations"] = len(rows)
        if domain is None or domain == "annotations":
            for ann in rows:
                file_name, raster = _file_info(session, ann.file_version_id)
                collected.append(ReviewInboxItem(
                    domain="annotations",
                    item_id=ann.id,
                    parent_id=ann.file_version_id,
                    title=f"文件标注 · {'转录' if ann.kind == 'transcription' else '释义'}",
                    summary=_clip(ann.body),
                    actor=ann.author,
                    created_at=ann.created_at,
                    expected_revision=ann.revision,
                    file_version_id=ann.file_version_id,
                    file_name=file_name,
                    raster=raster,
                    page=ann.page,
                    excerpt=ann.body,
                    target_url=f"/cases/{case_id}?view=annotations",
                ))

    if "analyses" in allowed_domains:
        rows = session.execute(
            select(models.AnalysisVersion, models.Analysis)
            .join(models.Analysis, (models.Analysis.case_id == models.AnalysisVersion.case_id)
                  & (models.Analysis.id == models.AnalysisVersion.analysis_id))
            .where(
                models.AnalysisVersion.case_id == case_id,
                models.AnalysisVersion.review_status == "pending",
            )
            .order_by(models.AnalysisVersion.created_at.desc())
        ).all()
        counts["analyses"] = len(rows)
        if domain is None or domain == "analyses":
            for ver, analysis in rows:
                first_ref: uuid.UUID | None = None
                fv_id: uuid.UUID | None = None
                page_no: int | None = None
                excerpt: str | None = None
                file_name: str | None = None
                raster = False
                if ver.source_refs:
                    try:
                        first_ref = uuid.UUID(str(ver.source_refs[0]))
                    except (TypeError, ValueError):
                        first_ref = None
                if first_ref is not None:
                    fv_id, page_no, excerpt, file_name, raster = _segment_preview(session, case_id, first_ref)
                collected.append(ReviewInboxItem(
                    domain="analyses",
                    item_id=ver.id,
                    parent_id=analysis.id,
                    title=f"分析版本 · {analysis.title}",
                    summary=_clip(ver.content),
                    actor="agent",
                    created_at=ver.created_at,
                    expected_revision=analysis.revision,
                    source_ref=first_ref,
                    file_version_id=fv_id,
                    file_name=file_name,
                    raster=raster,
                    page=page_no,
                    excerpt=excerpt or _clip(ver.content, 200),
                    target_url=f"/cases/{case_id}?view=analysis",
                ))

    for dom, model_cls, label, suffix in _CHANGE_SOURCES:
        if dom not in allowed_domains:
            continue
        rows = session.execute(
            select(model_cls)
            .where(
                model_cls.case_id == case_id,
                model_cls.review_state == "pending",
            )
            .order_by(model_cls.created_at.desc(), model_cls.seq.desc())
        ).scalars().all()
        counts[dom] = len(rows)
        if domain is None or domain == dom:
            for ch in rows:
                collected.append(ReviewInboxItem(
                    domain=dom,
                    item_id=ch.id,
                    parent_id=None,
                    title=f"{label} · {ch.command}（#{ch.seq}）",
                    summary=f"来源 {ch.actor} / {ch.entry} · 涉及 {len(ch.diff)} 处变更",
                    actor=ch.actor,
                    created_at=ch.created_at,
                    expected_revision=None,
                    target_url=f"/cases/{case_id}/{suffix}",
                ))

    collected.sort(key=lambda item: item.created_at, reverse=True)
    filtered_total = len(collected)
    total_all = sum(counts.values())
    paged = collected[offset: offset + limit]
    return ReviewInboxOutput(
        case_id=case_id,
        total=total_all,
        filtered_total=filtered_total,
        offset=offset,
        limit=limit,
        counts_by_domain=counts,
        items=paged,
    )
