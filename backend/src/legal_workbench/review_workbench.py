"""Split-screen document review workbench service (TP-3.12B).

锚点归属（scope）有且仅有三种，且互斥：

* **分析版本**：``analysis_id`` + ``analysis_version_id`` 指向同案分析的某一
  不可变版本。所选分析缺省解析到该分析的**真实当前版本**；显式传入旧版本仅
  用于只读查看历史。
* **粘贴正文摘要**：无 ``analysis_id`` 时按正文明文 SHA-256 隔离，只存 64 位
  十六进制摘要，**绝不保存正文副本**。
* **存量旧行**：两列留空，视为来源不明的历史范围，不混入任何现行文书视图，
  仅保留在 DB 与管理视图（无 filter GET）中。

扫描永远只依据服务端不可变版本内容（或客户端显式粘贴的正文），绝不把「包装成
某个已存分析的改写正文」落库；重复扫描同一范围时，已确认/已驳回的同一锚点不会
被重建。
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import audit, cases, graph, models, review_anchors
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


def _page_no(value: object) -> int | None:
    """Locator page as a real page number; ``0``/``True`` are not pages."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


@dataclass(frozen=True)
class _SourceResolution:
    """One source_ref resolved down its real chain to material and page."""

    segment: models.Segment
    parse_run: models.ParseRun
    file_version: models.FileVersion
    material: models.Material
    page_no: int | None


def _resolve_source(
    session: Session, case_id: uuid.UUID, source_ref: uuid.UUID
) -> _SourceResolution:
    """沿 Segment -> ParseRun -> FileVersion -> Material 链路解析来源并校验同案归属。

    保持工作副本或历史解析版本自身的 file_version，不擅自改写为材料原件版本。
    """
    segment = session.get(models.Segment, source_ref)
    if segment is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "来源引用不存在",
                             {"source_ref": str(source_ref)})
    if segment.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "来源引用不属于当前案件",
                             {"source_ref": str(source_ref)})
    run = session.get(models.ParseRun, segment.parse_run_id)
    if run is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "来源引用的解析记录不存在",
                             {"source_ref": str(source_ref)})
    if run.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "来源引用不属于当前案件",
                             {"source_ref": str(source_ref)})
    version = session.get(models.FileVersion, run.file_version_id)
    if version is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "来源引用的文件版本不存在",
                             {"source_ref": str(source_ref)})
    if version.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "来源引用不属于当前案件",
                             {"source_ref": str(source_ref)})
    material = session.get(models.Material, version.material_id)
    if material is None or material.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "来源引用的材料不属于当前案件",
                             {"source_ref": str(source_ref)})
    return _SourceResolution(
        segment=segment, parse_run=run, file_version=version, material=material,
        page_no=_page_no((segment.locator or {}).get("page")),
    )


def _uuid_or_none(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _select_source(
    session: Session,
    case_id: uuid.UUID,
    refs: list[str],
    preferred_material: uuid.UUID | None,
) -> _SourceResolution | None:
    """从候选 source_ref 中选出首条本案可解析的来源（优先匹配锚点自身所属材料）。"""
    candidates: list[_SourceResolution] = []
    for raw in refs:
        ref = _uuid_or_none(raw)
        if ref is None:
            continue
        try:
            candidates.append(_resolve_source(session, case_id, ref))
        except WorkbenchError:
            continue
    if not candidates:
        return None
    if preferred_material is not None:
        for candidate in candidates:
            if candidate.material.id == preferred_material:
                return candidate
    return candidates[0]


def _preview_version_id(
    session: Session, case_id: uuid.UUID, source_ref: str | None, material: models.Material | None
) -> uuid.UUID | None:
    """File version the right pane must open: the ref's own version, else the original."""
    ref = _uuid_or_none(source_ref)
    if ref is not None:
        try:
            resolved = _resolve_source(session, case_id, ref)
        except WorkbenchError:
            resolved = None
        # 只有来源确实属于这条链接的材料时才用它自己的版本，避免把历史
        # 错配的 ref 引到另一份材料上预览。
        if resolved is not None and (material is None or resolved.material.id == material.id):
            return resolved.file_version.id
    return material.original_file_version_id if material else None


def _resolve_graph_source_ref(
    session: Session, case_id: uuid.UUID, source: models.GraphSource
) -> tuple[uuid.UUID, int | None] | None:
    """将图谱来源（片段 / 标注 / 材料）统一解析为 ``(材料ID, 原件可用页码)``。

    跨案或失效来源忽略返回 None；派生版本上的标注保留材料 ID 但清空页码，防止原件错跳页。
    """
    if source.segment_id is not None:
        try:
            resolved = _resolve_source(session, case_id, source.segment_id)
        except WorkbenchError:
            return None
        return resolved.material.id, resolved.page_no
    if source.annotation_id is not None:
        annotation = session.get(models.Annotation, source.annotation_id)
        if annotation is None or annotation.case_id != case_id:
            return None
        version = session.get(models.FileVersion, annotation.file_version_id)
        if version is None or version.case_id != case_id:
            return None
        material = session.get(models.Material, version.material_id)
        if material is None or material.case_id != case_id:
            return None
        # 标注落在派生文件版本（工作副本/旧解析）上时，其页码只对该版本成立；
        # 原件预览不得自动套用，保留材料、页码留待人工复核。
        if material.original_file_version_id != version.id:
            return material.id, None
        return material.id, _page_no(annotation.page)
    if source.material_id is not None:
        material = session.get(models.Material, source.material_id)
        if material is None or material.case_id != case_id:
            return None
        return material.id, None
    return None


def _digest(document_text: str) -> str:
    """正文明文 SHA-256（仅摘要，不留副本）。"""
    return hashlib.sha256(document_text.encode("utf-8")).hexdigest()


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


def _resolve_version(
    session: Session,
    case_id: uuid.UUID,
    analysis_row: models.Analysis | None,
    version_id: uuid.UUID | None,
) -> models.AnalysisVersion:
    """解析目标分析版本；省略 ``version_id`` 时取该分析真实当前版本。"""
    if version_id is None:
        if analysis_row is None:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "未指定分析文书，无法解析分析版本")
        if not analysis_row.current_version_id:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "分析缺少当前版本")
        version_id = analysis_row.current_version_id
    version = session.get(models.AnalysisVersion, version_id)
    if version is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "目标分析版本不存在")
    if version.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "目标分析版本不属于当前案件")
    if analysis_row is not None and version.analysis_id != analysis_row.id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "分析版本不属于该分析")
    return version


def _span_matches(content: str, text: str, char_start: int, char_end: int) -> bool:
    if char_start < 0 or char_end <= char_start or char_end > len(content):
        return False
    return content[char_start:char_end] == text


def _list_filters(
    session: Session,
    case_id: uuid.UUID,
    *,
    analysis_id: uuid.UUID | None,
    analysis_version_id: uuid.UUID | None,
    document_sha256: str | None,
) -> list:
    """把查询参数解析为精确 scope 过滤项；无任何参数时返回空（管理视图）。"""
    if document_sha256 is not None:
        if analysis_id is not None or analysis_version_id is not None:
            raise WorkbenchError(
                ErrorCode.INVALID_INPUT, "粘贴摘要范围不能与分析文书范围同时指定"
            )
        return [
            models.DocReviewLink.analysis_id.is_(None),
            models.DocReviewLink.analysis_version_id.is_(None),
            models.DocReviewLink.document_sha256 == document_sha256,
        ]
    if analysis_version_id is not None:
        analysis_row = _validate_analysis(session, case_id, analysis_id)
        version = _resolve_version(session, case_id, analysis_row, analysis_version_id)
        return [models.DocReviewLink.analysis_version_id == version.id]
    if analysis_id is not None:
        analysis_row = _validate_analysis(session, case_id, analysis_id)
        if analysis_row is None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "目标分析文书不存在")
        if not analysis_row.current_version_id:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "分析缺少当前版本")
        return [models.DocReviewLink.analysis_version_id == analysis_row.current_version_id]
    return []


def _row_scope_kwargs(row: models.DocReviewLink) -> dict:
    """更新/删除后的返回范围与锚点自身 scope 对齐；存量旧行落到管理视图。"""
    if row.analysis_version_id is not None:
        return {"analysis_id": row.analysis_id, "analysis_version_id": row.analysis_version_id}
    if row.document_sha256 is not None:
        return {"document_sha256": row.document_sha256}
    return {}


def list_links(
    session: Session,
    case_id: uuid.UUID,
    *,
    analysis_id: uuid.UUID | None = None,
    analysis_version_id: uuid.UUID | None = None,
    document_sha256: str | None = None,
) -> ReviewWorkbenchOutput:
    """按文书范围（分析版本 / 粘贴正文摘要 / 存量管理全集）列出核对锚点与计数。

    为每条锚点解析右侧预览应打开的文件版本（优先引用片段自身版本，否则回退材料原件）。
    """
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在")

    stmt = select(models.DocReviewLink).where(
        models.DocReviewLink.case_id == case_id,
        models.DocReviewLink.removed_at.is_(None),
    )
    for condition in _list_filters(
        session,
        case_id,
        analysis_id=analysis_id,
        analysis_version_id=analysis_version_id,
        document_sha256=document_sha256,
    ):
        stmt = stmt.where(condition)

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
                analysis_version_id=row.analysis_version_id,
                document_sha256=row.document_sha256,
                anchor_text=row.anchor_text,
                anchor_kind=row.anchor_kind,  # type: ignore[arg-type]
                char_start=row.char_start,
                char_end=row.char_end,
                source_ref=row.source_ref,
                target_material_id=row.target_material_id,
                target_file_version_id=_preview_version_id(
                    session, case_id, row.source_ref, mat
                ),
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
    """对当前分析版本或粘贴正文执行确定性锚点扫描，幂等生成待核对链接。

    仅读取当前版本服务端正文（或无分析时的粘贴正文并只存 SHA-256 摘要）；
    仅依赖已确认的金额/日期/编号精确值与已确认主体别名；重扫先清理同范围程序生成的 pending 锚点，
    严格保留已确认、已驳回及人工/Agent 创建的既有锚点，避免重复或覆盖人工结论。
    """
    cases.lock_case_writable(session, payload.case_id)
    analysis_row = _validate_analysis(session, payload.case_id, payload.analysis_id)

    scope_analysis_id: uuid.UUID | None
    scope_version_id: uuid.UUID | None
    scope_digest: str | None

    if analysis_row is not None or payload.analysis_version_id is not None:
        # 已选分析：只按服务端不可变版本内容扫描；显式旧版本拒绝（请刷新）
        version = _resolve_version(
            session, payload.case_id, analysis_row, payload.analysis_version_id
        )
        if analysis_row is None:
            analysis_row = session.get(models.Analysis, version.analysis_id)
        if analysis_row is None or analysis_row.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "分析版本不属于当前案件")
        if analysis_row.current_version_id != version.id:
            raise WorkbenchError(
                ErrorCode.CONFLICT, "所选版本不是当前版本，请刷新后按当前版本重新扫描"
            )
        # 客户端正文若与版本内容不同（例如包装成已存分析的改写文本）一律拒绝
        if payload.document_text is not None and payload.document_text != version.content:
            raise WorkbenchError(
                ErrorCode.INVALID_INPUT, "客户端正文与所选分析版本不一致，请刷新后重试"
            )
        document_text = version.content
        scope_analysis_id = version.analysis_id
        scope_version_id = version.id
        scope_digest = None
    else:
        # 自由粘贴：只按正文明文摘要隔离，绝不落正文副本
        document_text = payload.document_text
        if not document_text or not document_text.strip():
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "待核对文书正文不能为空")
        scope_analysis_id = None
        scope_version_id = None
        scope_digest = _digest(document_text)

    def _scope_eq(column, value):
        return column == value if value is not None else column.is_(None)

    scope_filters = [
        models.DocReviewLink.case_id == payload.case_id,
        _scope_eq(models.DocReviewLink.analysis_id, scope_analysis_id),
        _scope_eq(models.DocReviewLink.analysis_version_id, scope_version_id),
        _scope_eq(models.DocReviewLink.document_sha256, scope_digest),
    ]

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
        .order_by(models.ExactValue.id)
    ).all()

    exact_values: list[dict[str, object]] = []
    for ev, seg, mat_id in ev_rows:
        exact_values.append(
            {
                "kind": ev.kind,
                "raw_text": ev.raw_text,
                "source_ref": str(ev.segment_id),
                "material_id": str(mat_id),
                "page_no": _page_no((seg.locator or {}).get("page")),
            }
        )

    # 只取当前已确认的主体/别名/来源：Agent 待确认新增仍留在复核流程里，
    # 不能被扫描当成已确认事实锚定出去。
    pending = graph._pending_additions(session, payload.case_id)
    entities = [
        ent for ent in session.execute(
            select(models.CaseEntity).where(
                models.CaseEntity.case_id == payload.case_id,
                models.CaseEntity.removed_at.is_(None),
            ).order_by(models.CaseEntity.name, models.CaseEntity.id)
        ).scalars().all()
        if ("entity", str(ent.id)) not in pending
    ]
    aliases_by_entity: dict[uuid.UUID, list[str]] = {}
    for al in session.execute(
        select(models.EntityAlias).where(
            models.EntityAlias.case_id == payload.case_id,
            models.EntityAlias.removed_at.is_(None),
        ).order_by(models.EntityAlias.created_at, models.EntityAlias.id)
    ).scalars().all():
        if ("alias", str(al.id)) in pending:
            continue
        aliases_by_entity.setdefault(al.entity_id, []).append(al.alias)

    sources_by_entity: dict[uuid.UUID, list[str]] = {}
    # 实体回落的材料与页码必须同属一条实际来源，不能把甲材料的材料号配上乙
    # 标注的页码；按创建顺序取第一条可解析来源的整组 (材料, 页码)。
    first_source_by_entity: dict[uuid.UUID, tuple[uuid.UUID, int | None]] = {}
    for gs in session.execute(
        select(models.GraphSource).where(
            models.GraphSource.case_id == payload.case_id,
            models.GraphSource.entity_id.is_not(None),
            models.GraphSource.removed_at.is_(None),
        ).order_by(models.GraphSource.created_at, models.GraphSource.id)
    ).scalars().all():
        if gs.entity_id is None or ("source", str(gs.id)) in pending:
            continue
        if gs.segment_id is not None:
            sources_by_entity.setdefault(gs.entity_id, []).append(str(gs.segment_id))
        resolved = _resolve_graph_source_ref(session, payload.case_id, gs)
        if resolved is None:
            continue
        first_source_by_entity.setdefault(gs.entity_id, resolved)

    entity_inputs = [
        {
            "name": ent.name,
            "aliases": aliases_by_entity.get(ent.id, []),
            "source_refs": sources_by_entity.get(ent.id, []),
            "material_id": (
                str(first_source_by_entity[ent.id][0])
                if ent.id in first_source_by_entity else None
            ),
            "page_no": first_source_by_entity.get(ent.id, (None, None))[1],
        }
        for ent in entities
    ]

    extracted = review_anchors.extract_deterministic_anchors(
        document_text, exact_values, entity_inputs
    )

    now = _now()
    # 只清除同一 scope 此前程序生成的 pending 锚点，保证反复扫描幂等；
    # 已确认/已驳回（或人工/agent 写入）的锚点一律保留。
    session.execute(
        update(models.DocReviewLink)
        .where(
            *scope_filters,
            models.DocReviewLink.origin == "program",
            models.DocReviewLink.status == "pending",
            models.DocReviewLink.removed_at.is_(None),
        )
        .values(removed_at=now, updated_at=now)
    )

    # 同 scope 仍存活的锚点：重扫不重建已确认/已驳回的同一锚点
    existing_keys = {
        (row.char_start, row.char_end, row.anchor_kind)
        for row in session.execute(
            select(models.DocReviewLink).where(
                *scope_filters,
                models.DocReviewLink.removed_at.is_(None),
            )
        ).scalars().all()
    }

    for anchor in extracted:
        char_start = int(anchor["char_start"])
        char_end = int(anchor["char_end"])
        anchor_kind = str(anchor["anchor_kind"])
        if (char_start, char_end, anchor_kind) in existing_keys:
            continue
        refs = [str(ref) for ref in (anchor.get("candidate_source_refs") or [])]
        mat_raw = anchor.get("target_material_id")
        target_mat = _uuid_or_none(mat_raw) if mat_raw else None
        # 以最终选中的 source_ref 的真实 Segment->ParseRun->FileVersion 为准：
        # 材料、文件版本与页码必须同属这一条候选，不能混用别的候选的页码。
        chosen = _select_source(session, payload.case_id, refs, target_mat)
        if chosen is not None:
            source_ref = str(chosen.segment.id)
            target_mat = chosen.material.id
            page_no = chosen.page_no
        else:
            source_ref = None
            page_no = anchor.get("page_no")
        link = models.DocReviewLink(
            id=uuid.uuid4(),
            case_id=payload.case_id,
            analysis_id=scope_analysis_id,
            analysis_version_id=scope_version_id,
            document_sha256=scope_digest,
            anchor_text=str(anchor["anchor_text"])[:500],
            anchor_kind=anchor_kind,
            char_start=char_start,
            char_end=char_end,
            source_ref=source_ref,
            target_material_id=target_mat,
            page_no=page_no,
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
        target_type="analysis" if scope_analysis_id else "case",
        target_id=scope_analysis_id or payload.case_id,
        case_id=payload.case_id,
    )
    session.commit()
    return list_links(
        session,
        payload.case_id,
        analysis_id=scope_analysis_id,
        analysis_version_id=scope_version_id,
        document_sha256=scope_digest,
    )


def create_link(
    session: Session,
    payload: CreateReviewLinkInput,
    *,
    origin: str = "human",
) -> ReviewWorkbenchOutput:
    """在指定文书范围下创建一条核对锚点并绑定原文或材料出处。

    校验起止偏移与目标正文逐字符一致、历史分析版本禁止写入、同案 source_ref 与材料/页码无矛盾；
    人工创建且带有效出处或材料定位时直接标为 confirmed，否则落为 pending。
    """
    cases.lock_case_writable(session, payload.case_id)
    if payload.char_end <= payload.char_start:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "锚点结束偏移必须大于起始偏移")
    analysis_row = _validate_analysis(session, payload.case_id, payload.analysis_id)

    text = payload.anchor_text.strip()
    if not text:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "锚点文本不能为空")

    scope_analysis_id: uuid.UUID | None = None
    scope_version_id: uuid.UUID | None = None
    scope_digest: str | None = None

    if analysis_row is not None or payload.analysis_version_id is not None:
        version = _resolve_version(
            session, payload.case_id, analysis_row, payload.analysis_version_id
        )
        # 绑定必需与不可变版本正文的对应 offset 一致；且不接受包装成改写正文的文本
        if payload.document_text is not None and payload.document_text != version.content:
            raise WorkbenchError(
                ErrorCode.INVALID_INPUT, "客户端正文与所选分析版本不一致，请刷新后重试"
            )
        if not _span_matches(version.content, text, payload.char_start, payload.char_end):
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "锚点文本与所选版本正文对应位置不一致")
        # 只允许绑定分析的真实当前版本：未给分析时按版本的归属分析解析（与
        # scan 一致），人工与 Agent 写入一律不得把锚点挂到历史版本（历史只读）。
        owning = analysis_row
        if owning is None:
            owning = session.get(models.Analysis, version.analysis_id)
        if owning is None or owning.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "分析版本不属于当前案件")
        if owning.current_version_id != version.id:
            raise WorkbenchError(
                ErrorCode.CONFLICT, "所选版本不是当前版本，请刷新后按当前版本重试"
            )
        scope_analysis_id = version.analysis_id
        scope_version_id = version.id
    elif payload.document_text is not None:
        # 自由粘贴：显式文本用于核对 offset 与生成摘要，绝不落副本
        if not _span_matches(payload.document_text, text, payload.char_start, payload.char_end):
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "锚点文本与粘贴正文对应位置不一致")
        scope_digest = _digest(payload.document_text)
    # 三类之外（analysis_id 与 document_text 均缺省）为存量/管理范围：两列留空

    source_ref = (payload.source_ref or "").strip() or None
    target_material_id = payload.target_material_id
    page_no = payload.page_no
    if source_ref is not None:
        # 合法同案 source_ref 决定材料与页码；显式传入矛盾值一律拒绝。
        ref_uuid = _uuid_or_none(source_ref)
        if ref_uuid is None:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "来源引用格式不正确",
                                 {"source_ref": source_ref})
        resolved = _resolve_source(session, payload.case_id, ref_uuid)
        if target_material_id is not None and target_material_id != resolved.material.id:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "目标材料与来源引用不一致",
                                 {"source_ref": source_ref})
        if page_no is not None and resolved.page_no is not None and page_no != resolved.page_no:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "页码与来源引用不一致",
                                 {"source_ref": source_ref})
        target_material_id = resolved.material.id
        page_no = resolved.page_no if resolved.page_no is not None else page_no
    else:
        _validate_target_material(session, payload.case_id, target_material_id)

    # 人工创建只有在给出了本案出处（来源引用或材料定位）时才算已确认；
    # 仅凭文字输入的条目仍待核对，避免无证据条目被当成已确认事实。
    status = "confirmed" if origin == "human" and (
        source_ref is not None or target_material_id is not None
    ) else "pending"

    now = _now()
    row = models.DocReviewLink(
        id=uuid.uuid4(),
        case_id=payload.case_id,
        analysis_id=scope_analysis_id,
        analysis_version_id=scope_version_id,
        document_sha256=scope_digest,
        anchor_text=text[:500],
        anchor_kind=payload.anchor_kind,
        char_start=payload.char_start,
        char_end=payload.char_end,
        source_ref=source_ref,
        target_material_id=target_material_id,
        page_no=page_no,
        bbox=payload.bbox.model_dump() if payload.bbox is not None else None,
        origin=origin,
        status=status,
        note=(payload.note or "").strip() or None,
        revision=0,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    scope_kwargs = _row_scope_kwargs(row)
    audit.record(
        session,
        operation="review_link.create",
        target_type="doc_review_link",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    return list_links(session, payload.case_id, **scope_kwargs)


def _guard_current_version_writable(session: Session, row: models.DocReviewLink) -> None:
    """历史绑定的锚点只读：绑定版本已非当前分析版本时拒绝任何改动与删除。

    未认定范围存量（无绑定版本）不受限，仍可编辑与删除。
    """
    if row.analysis_version_id is None:
        return
    analysis = session.get(models.Analysis, row.analysis_id) if row.analysis_id else None
    if analysis is None or analysis.current_version_id != row.analysis_version_id:
        raise WorkbenchError(
            ErrorCode.CONFLICT, "该锚点属于历史版本，只读；请刷新到当前版本后再操作"
        )


def update_link(
    session: Session,
    payload: UpdateReviewLinkInput,
) -> ReviewWorkbenchOutput:
    """按期望修订号更新核对锚点状态、出处定位、框选坐标或备注。

    绑定到历史分析版本的锚点只读；任一定位字段变动或申请确认时重算来源一致性，
    并禁止将无出处的纯文字条目置为 confirmed；通过 CAS 修订递增防并发覆盖。
    """
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.DocReviewLink, payload.link_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "核对锚点不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核对锚点不属于当前案件")

    # 历史版本绑定的锚点只读：任何字段的改动（含状态流转）一律拒绝。
    _guard_current_version_writable(session, row)

    values: dict[str, object] = {"updated_at": _now()}
    if payload.status is not None:
        values["status"] = payload.status

    fields_set = payload.model_fields_set
    final_source_ref = row.source_ref
    if "source_ref" in fields_set:
        final_source_ref = (payload.source_ref or "").strip() or None

    final_material_id = (
        payload.target_material_id
        if "target_material_id" in fields_set else row.target_material_id
    )

    # 任一定位字段被改动、或本次要求确认，都以「最终有效出处」重做一致性校验：
    # 旧行带来源 A 时，不能只改材料/页码就把它与 A 的 ref 拼在一起提交。
    locator_touched = bool({"source_ref", "target_material_id", "page_no"} & fields_set)
    if final_source_ref is not None and (locator_touched or payload.status == "confirmed"):
        ref_uuid = _uuid_or_none(final_source_ref)
        if ref_uuid is None:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "来源引用格式不正确",
                                 {"source_ref": final_source_ref})
        resolved = _resolve_source(session, payload.case_id, ref_uuid)
        # 显式提交的定位字段必须与来源一致；未提交的定位字段由来源推导覆盖，
        # 便于修正历史错配。
        if "target_material_id" in fields_set and final_material_id is not None \
                and final_material_id != resolved.material.id:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "目标材料与来源引用不一致",
                                 {"source_ref": final_source_ref})
        if "page_no" in fields_set and payload.page_no is not None \
                and resolved.page_no is not None and payload.page_no != resolved.page_no:
            raise WorkbenchError(ErrorCode.INVALID_INPUT, "页码与来源引用不一致",
                                 {"source_ref": final_source_ref})
        if "source_ref" in fields_set:
            values["source_ref"] = final_source_ref
        values["target_material_id"] = resolved.material.id
        values["page_no"] = payload.page_no if "page_no" in fields_set else resolved.page_no
    else:
        # 最终出处为空（含显式传 null 清 ref）：此时才允许人工材料与页码。
        if "target_material_id" in fields_set:
            _validate_target_material(session, payload.case_id, final_material_id)
            values["target_material_id"] = final_material_id
        if "page_no" in fields_set:
            values["page_no"] = payload.page_no
        if "source_ref" in fields_set:
            values["source_ref"] = final_source_ref
    if "bbox" in payload.model_fields_set:
        values["bbox"] = payload.bbox.model_dump() if payload.bbox is not None else None
    if "note" in payload.model_fields_set:
        values["note"] = (payload.note or "").strip() or None

    # 确认必须落在一个本案出处上：生效状态为已确认、且本次是在确认或改动定位
    # 时，最终仍须至少保留一种出处（来源引用或材料定位）。这样原本已确认的行
    # 单改定位、把两项都清空也不能继续停留在 confirmed；历史迁移行的纯备注
    # 更新（未确认、未动定位）不受影响。
    effective_status = payload.status if payload.status is not None else row.status
    if effective_status == "confirmed" and (
        payload.status == "confirmed" or locator_touched
    ):
        has_ref = values.get("source_ref", final_source_ref) is not None
        has_material = values.get("target_material_id", final_material_id) is not None
        if not has_ref and not has_material:
            raise WorkbenchError(
                ErrorCode.INVALID_INPUT,
                "无出处的文字条目不能标为已确认，请先关联本案材料或来源引用",
            )

    scope_kwargs = _row_scope_kwargs(row)
    if not update_with_revision(
        session, models.DocReviewLink, row.id, payload.expected_revision, **values
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "核对锚点已被修改，请刷新后重试")

    audit.record(
        session,
        operation="review_link.update",
        target_type="doc_review_link",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return list_links(session, payload.case_id, **scope_kwargs)


def remove_link(
    session: Session,
    payload: RemoveReviewLinkInput,
) -> ReviewWorkbenchOutput:
    """按期望修订号软删除核对锚点并写入审计记录（历史版本绑定的锚点禁止删除）。"""
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.DocReviewLink, payload.link_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "核对锚点不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "核对锚点不属于当前案件")

    # 历史版本绑定的锚点不得删除；未认定范围存量仍可清理。
    _guard_current_version_writable(session, row)

    scope_kwargs = _row_scope_kwargs(row)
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
    return list_links(session, payload.case_id, **scope_kwargs)
