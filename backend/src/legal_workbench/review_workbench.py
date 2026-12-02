"""Split-screen document review workbench service (TP-3.12B)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import audit, cases, models, review_anchors
from .db import update_with_revision
from .errors import ErrorCode, WorkbenchError
from .schemas import (
    AnnotationBBox,
    CreateReviewLinkInput,
    DocReviewLinkOut,
    RemoveReviewLinkInput,
    ReviewWorkbenchOutput,
    ScanReviewDocumentInput,
    UpdateReviewLinkInput,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_target_material(
    session: Session, case_id: uuid.UUID, material_id: uuid.UUID | None
) -> None:
    if material_id is None:
        return
    mat = session.get(models.Material, material_id)
    if mat is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "关联材料不存在")
    if mat.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "关联材料不属于当前案件")


def _validate_analysis(
    session: Session, case_id: uuid.UUID, analysis_id: uuid.UUID | None
) -> models.Analysis | None:
    if analysis_id is None:
        return None
    row = session.get(models.Analysis, analysis_id)
    if row is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "目标分析文书不存在")
    if row.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "目标分析文书不属于当前案件")
    return row


def list_links(
    session: Session,
    case_id: uuid.UUID,
    *,
    analysis_id: uuid.UUID | None = None,
) -> ReviewWorkbenchOutput:
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在")

    stmt = select(models.DocReviewLink).where(
        models.DocReviewLink.case_id == case_id,
        models.DocReviewLink.removed_at.is_(None),
    )
    if analysis_id is not None:
        stmt = stmt.where(models.DocReviewLink.analysis_id == analysis_id)

    rows = list(
        session.execute(
            stmt.order_by(
                models.DocReviewLink.char_start.asc(),
                models.DocReviewLink.created_at.asc(),
                models.DocReviewLink.id.asc(),
            )
        ).scalars().all()
    )

    mat_ids = {r.target_material_id for r in rows if r.target_material_id is not None}
    materials_by_id: dict[uuid.UUID, models.Material] = {}
    if mat_ids:
        for mat in session.execute(
            select(models.Material).where(
                models.Material.case_id == case_id,
                models.Material.id.in_(mat_ids),
            )
        ).scalars().all():
            materials_by_id[mat.id] = mat

    links_out: list[DocReviewLinkOut] = []
    for row in rows:
        mat = materials_by_id.get(row.target_material_id) if row.target_material_id else None
        bbox = AnnotationBBox(**row.bbox) if row.bbox is not None else None
        links_out.append(
            DocReviewLinkOut(
                id=row.id,
                case_id=row.case_id,
                analysis_id=row.analysis_id,
                anchor_text=row.anchor_text,
                anchor_kind=row.anchor_kind,  # type: ignore[arg-type]
                char_start=row.char_start,
                char_end=row.char_end,
                source_ref=row.source_ref,
                target_material_id=row.target_material_id,
                target_file_version_id=mat.original_file_version_id if mat else None,
                target_material_title=mat.display_name if mat else None,
                page_no=row.page_no,
                bbox=bbox,
                origin=row.origin,  # type: ignore[arg-type]
                status=row.status,  # type: ignore[arg-type]
                note=row.note,
                revision=row.revision,
            )
        )

    return ReviewWorkbenchOutput(
        links=links_out,
        pending_count=sum(1 for l in links_out if l.status == "pending"),
        confirmed_count=sum(1 for l in links_out if l.status == "confirmed"),
        rejected_count=sum(1 for l in links_out if l.status == "rejected"),
    )


def scan_document(
    session: Session, payload: ScanReviewDocumentInput
) -> ReviewWorkbenchOutput:
    cases.lock_case_writable(session, payload.case_id)
    analysis_row = _validate_analysis(session, payload.case_id, payload.analysis_id)

    document_text = payload.document_text
    if document_text is None and analysis_row is not None and analysis_row.current_version_id:
        ver = session.get(models.AnalysisVersion, analysis_row.current_version_id)
        if ver is not None:
            document_text = ver.content
    if not document_text or not document_text.strip():
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "待核对文书正文不能为空")

    ev_rows = session.execute(
        select(
            models.ExactValue,
            models.Segment,
            models.FileVersion.material_id,
        )
        .join(models.Segment, models.Segment.id == models.ExactValue.segment_id)
        .join(models.ParseRun, models.ParseRun.id == models.Segment.parse_run_id)
        .join(models.FileVersion, models.FileVersion.id == models.ParseRun.file_version_id)
        .where(
            models.ExactValue.case_id == payload.case_id,
            models.ExactValue.kind.in_(("amount", "date", "identifier")),
            models.FileVersion.active_parse_run_id == models.ParseRun.id,
            models.ParseRun.status.in_(("complete", "partial")),
        )
    ).all()

    exact_values: list[dict[str, object]] = []
    for ev, seg, mat_id in ev_rows:
        page = (seg.locator or {}).get("page")
        exact_values.append(
            {
                "kind": ev.kind,
                "raw_text": ev.raw_text,
                "source_ref": str(ev.segment_id),
                "material_id": str(mat_id),
                "page_no": page if isinstance(page, int) and not isinstance(page, bool) and page >= 1 else None,
            }
        )

    entities = list(
        session.execute(
            select(models.CaseEntity).where(
                models.CaseEntity.case_id == payload.case_id,
                models.CaseEntity.removed_at.is_(None),
            )
        ).scalars().all()
    )
    aliases_by_entity: dict[uuid.UUID, list[str]] = {}
    for al in session.execute(
        select(models.EntityAlias).where(
            models.EntityAlias.case_id == payload.case_id,
            models.EntityAlias.removed_at.is_(None),
        )
    ).scalars().all():
        aliases_by_entity.setdefault(al.entity_id, []).append(al.alias)

    sources_by_entity: dict[uuid.UUID, list[str]] = {}
    first_mat_by_entity: dict[uuid.UUID, uuid.UUID] = {}
    for gs in session.execute(
        select(models.GraphSource).where(
            models.GraphSource.case_id == payload.case_id,
            models.GraphSource.entity_id.is_not(None),
            models.GraphSource.removed_at.is_(None),
        )
    ).scalars().all():
        if gs.entity_id is None:
            continue
        if gs.segment_id is not None:
            sources_by_entity.setdefault(gs.entity_id, []).append(str(gs.segment_id))
        if gs.material_id is not None:
            first_mat_by_entity.setdefault(gs.entity_id, gs.material_id)

    entity_inputs = [
        {
            "name": ent.name,
            "aliases": aliases_by_entity.get(ent.id, []),
            "source_refs": sources_by_entity.get(ent.id, []),
            "material_id": str(first_mat_by_entity[ent.id]) if ent.id in first_mat_by_entity else None,
        }
        for ent in entities
    ]

    extracted = review_anchors.extract_deterministic_anchors(
        document_text, exact_values, entity_inputs
    )

    now = _now()
    # 清除同一分析文书此前程序生成的 pending 锚点，保证反复扫描幂等
    clear_stmt = (
        update(models.DocReviewLink)
        .where(
            models.DocReviewLink.case_id == payload.case_id,
            models.DocReviewLink.origin == "program",
            models.DocReviewLink.status == "pending",
            models.DocReviewLink.removed_at.is_(None),
        )
    )
    if payload.analysis_id is not None:
        clear_stmt = clear_stmt.where(models.DocReviewLink.analysis_id == payload.analysis_id)
    else:
        clear_stmt = clear_stmt.where(models.DocReviewLink.analysis_id.is_(None))
    session.execute(clear_stmt.values(removed_at=now, updated_at=now))

    for anchor in extracted:
        refs = anchor.get("candidate_source_refs") or []
        mat_raw = anchor.get("target_material_id")
        target_mat = uuid.UUID(str(mat_raw)) if mat_raw else None
        link = models.DocReviewLink(
            id=uuid.uuid4(),
            case_id=payload.case_id,
            analysis_id=payload.analysis_id,
            anchor_text=str(anchor["anchor_text"])[:500],
            anchor_kind=str(anchor["anchor_kind"]),
            char_start=int(anchor["char_start"]),
            char_end=int(anchor["char_end"]),
            source_ref=str(refs[0]) if refs else None,
            target_material_id=target_mat,
            page_no=anchor.get("page_no"),
            origin="program",
            status="pending",
            revision=0,
            created_at=now,
            updated_at=now,
        )
        session.add(link)

    session.flush()
    audit.record(
        session,
        operation="review_link.scan",
        target_type="analysis" if payload.analysis_id else "case",
        target_id=payload.analysis_id or payload.case_id,
        case_id=payload.case_id,
    )
    session.commit()
    return list_links(session, payload.case_id, analysis_id=payload.analysis_id)


def create_link(
    session: Session,
    payload: CreateReviewLinkInput,
    *,
    origin: str = "human",
) -> ReviewWorkbenchOutput:
    cases.lock_case_writable(session, payload.case_id)
    if payload.char_end <= payload.char_start:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "锚点结束偏移必须大于起始偏移")
    _validate_analysis(session, payload.case_id, payload.analysis_id)
    _validate_target_material(session, payload.case_id, payload.target_material_id)

    text = payload.anchor_text.strip()
    if not text:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "锚点文本不能为空")

    now = _now()
    row = models.DocReviewLink(
        id=uuid.uuid4(),
        case_id=payload.case_id,
        analysis_id=payload.analysis_id,
        anchor_text=text[:500],
        anchor_kind=payload.anchor_kind,
        char_start=payload.char_start,
        char_end=payload.char_end,
        source_ref=(payload.source_ref or "").strip() or None,
        target_material_id=payload.target_material_id,
        page_no=payload.page_no,
        bbox=payload.bbox.model_dump() if payload.bbox is not None else None,
        origin=origin,
        status="confirmed" if origin == "human" else "pending",
        note=(payload.note or "").strip() or None,
        revision=0,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        operation="review_link.create",
        target_type="doc_review_link",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    return list_links(session, payload.case_id, analysis_id=payload.analysis_id)


def update_link(
    session: Session,
    payload: UpdateReviewLinkInput,
) -> ReviewWorkbenchOutput:
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.DocReviewLink, payload.link_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "核对锚点不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核对锚点不属于当前案件")

    values: dict[str, object] = {"updated_at": _now()}
    if payload.status is not None:
        values["status"] = payload.status
    if "source_ref" in payload.model_fields_set:
        values["source_ref"] = (payload.source_ref or "").strip() or None
    if "target_material_id" in payload.model_fields_set:
        _validate_target_material(session, payload.case_id, payload.target_material_id)
        values["target_material_id"] = payload.target_material_id
    if "page_no" in payload.model_fields_set:
        values["page_no"] = payload.page_no
    if "bbox" in payload.model_fields_set:
        values["bbox"] = payload.bbox.model_dump() if payload.bbox is not None else None
    if "note" in payload.model_fields_set:
        values["note"] = (payload.note or "").strip() or None

    if not update_with_revision(
        session, models.DocReviewLink, row.id, payload.expected_revision, **values
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "核对锚点已被修改，请刷新后重试")

    analysis_id = row.analysis_id
    audit.record(
        session,
        operation="review_link.update",
        target_type="doc_review_link",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return list_links(session, payload.case_id, analysis_id=analysis_id)


def remove_link(
    session: Session,
    payload: RemoveReviewLinkInput,
) -> ReviewWorkbenchOutput:
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.DocReviewLink, payload.link_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "核对锚点不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核对锚点不属于当前案件")

    analysis_id = row.analysis_id
    now = _now()
    if not update_with_revision(
        session,
        models.DocReviewLink,
        row.id,
        payload.expected_revision,
        removed_at=now,
        updated_at=now,
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "核对锚点已被修改，请刷新后重试")

    audit.record(
        session,
        operation="review_link.remove",
        target_type="doc_review_link",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return list_links(session, payload.case_id, analysis_id=analysis_id)
