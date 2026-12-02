"""Evidence × Fact Proposition 2D coverage matrix service (TP-3.6)."""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, cases, models, time_export
from .db import update_with_revision
from .errors import ErrorCode, WorkbenchError
from .schemas import (
    AddMatrixPropositionInput,
    EvidenceMatrixOutput,
    MatrixCellOut,
    MatrixPropositionOut,
    MatrixRowOut,
    RemoveMatrixCellInput,
    UpsertMatrixCellInput,
)

STRENGTH_LABELS = {
    "direct": "直接证明",
    "indirect": "间接印证",
    "isolated": "孤证",
    "rebutted": "已被反驳",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def get_matrix(session: Session, case_id: uuid.UUID) -> EvidenceMatrixOutput:
    if session.get(models.Case, case_id) is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "案件不存在")

    props = list(
        session.execute(
            select(models.FactMatrixProposition)
            .where(
                models.FactMatrixProposition.case_id == case_id,
                models.FactMatrixProposition.removed_at.is_(None),
            )
            .order_by(
                models.FactMatrixProposition.position.asc(),
                models.FactMatrixProposition.created_at.asc(),
                models.FactMatrixProposition.id.asc(),
            )
        ).scalars().all()
    )

    cells = list(
        session.execute(
            select(models.FactMatrixCell)
            .where(
                models.FactMatrixCell.case_id == case_id,
                models.FactMatrixCell.removed_at.is_(None),
            )
            .order_by(models.FactMatrixCell.created_at.asc(), models.FactMatrixCell.id.asc())
        ).scalars().all()
    )

    # 仅展示本案已登记证据条目与已关联到矩阵（或已有）的材料行
    groups = {
        g.id: g
        for g in session.execute(
            select(models.EvidenceGroup).where(
                models.EvidenceGroup.case_id == case_id,
                models.EvidenceGroup.removed_at.is_(None),
            )
        ).scalars().all()
    }
    ev_items = list(
        session.execute(
            select(models.EvidenceItem)
            .where(
                models.EvidenceItem.case_id == case_id,
                models.EvidenceItem.removed_at.is_(None),
            )
            .order_by(models.EvidenceItem.position.asc(), models.EvidenceItem.created_at.asc())
        ).scalars().all()
    )
    rows: list[MatrixRowOut] = []
    seen_targets: set[tuple[str, uuid.UUID]] = set()
    for item in ev_items:
        grp = groups.get(item.group_id)
        if grp is None:
            continue
        code = f"证据{grp.position + 1}-{item.position + 1}"
        rows.append(
            MatrixRowOut(
                target_kind="evidence_item",
                target_id=item.id,
                code=code,
                title=item.title,
            )
        )
        seen_targets.add(("evidence_item", item.id))

    materials = list(
        session.execute(
            select(models.Material)
            .where(models.Material.case_id == case_id)
            .order_by(models.Material.created_at.asc(), models.Material.id.asc())
        ).scalars().all()
    )
    for mat in materials:
        if ("material", mat.id) not in seen_targets:
            rows.append(
                MatrixRowOut(
                    target_kind="material",
                    target_id=mat.id,
                    code=None,
                    title=mat.display_name,
                )
            )
            seen_targets.add(("material", mat.id))

    cells_by_prop: dict[uuid.UUID, list[models.FactMatrixCell]] = {}
    for cell in cells:
        cells_by_prop.setdefault(cell.proposition_id, []).append(cell)

    props_out: list[MatrixPropositionOut] = []
    blank_ids: list[uuid.UUID] = []
    isolated_ids: list[uuid.UUID] = []
    rebutted_ids: list[uuid.UUID] = []

    for prop in props:
        pcells = cells_by_prop.get(prop.id, [])
        is_blank = len(pcells) == 0
        has_rebutted = any(c.strength == "rebutted" for c in pcells)
        non_rebutted = [c for c in pcells if c.strength != "rebutted"]
        is_isolated = (not is_blank) and (
            len(non_rebutted) == 1
            or (len(non_rebutted) > 0 and all(c.strength == "isolated" for c in non_rebutted))
        )
        if is_blank:
            blank_ids.append(prop.id)
        if is_isolated:
            isolated_ids.append(prop.id)
        if has_rebutted:
            rebutted_ids.append(prop.id)
        props_out.append(
            MatrixPropositionOut(
                id=prop.id,
                case_id=prop.case_id,
                title=prop.title,
                category=prop.category,
                position=prop.position,
                revision=prop.revision,
                is_blank=is_blank,
                is_isolated=is_isolated,
                has_rebutted=has_rebutted,
            )
        )

    cells_out = [
        MatrixCellOut(
            id=c.id,
            case_id=c.case_id,
            proposition_id=c.proposition_id,
            evidence_item_id=c.evidence_item_id,
            material_id=c.material_id,
            strength=c.strength,  # type: ignore[arg-type]
            note=c.note,
            source_ref=c.source_ref,
            revision=c.revision,
        )
        for c in cells
    ]
    return EvidenceMatrixOutput(
        propositions=props_out,
        rows=rows,
        cells=cells_out,
        blank_proposition_ids=blank_ids,
        isolated_proposition_ids=isolated_ids,
        rebutted_proposition_ids=rebutted_ids,
    )


def add_proposition(
    session: Session, payload: AddMatrixPropositionInput
) -> EvidenceMatrixOutput:
    cases.lock_case_writable(session, payload.case_id)
    title = payload.title.strip()
    if not title:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "待证事实标题不能为空")

    position = payload.position
    if position is None:
        max_pos = session.execute(
            select(func.coalesce(func.max(models.FactMatrixProposition.position), -1)).where(
                models.FactMatrixProposition.case_id == payload.case_id,
                models.FactMatrixProposition.removed_at.is_(None),
            )
        ).scalar_one()
        position = int(max_pos) + 1

    now = _now()
    row = models.FactMatrixProposition(
        id=uuid.uuid4(),
        case_id=payload.case_id,
        title=title[:200],
        category=(payload.category or "").strip() or None,
        position=position,
        revision=0,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        operation="fact_matrix.add_proposition",
        target_type="fact_matrix_proposition",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    return get_matrix(session, payload.case_id)


def upsert_cell(session: Session, payload: UpsertMatrixCellInput) -> EvidenceMatrixOutput:
    cases.lock_case_writable(session, payload.case_id)
    has_ev = payload.evidence_item_id is not None
    has_mat = payload.material_id is not None
    if has_ev == has_mat:
        raise WorkbenchError(
            ErrorCode.INVALID_INPUT,
            "单元格必须且只能绑定一个证据条目（evidence_item_id）或材料（material_id）",
        )

    prop = session.get(models.FactMatrixProposition, payload.proposition_id)
    if prop is None or prop.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "待证事实不存在")
    if prop.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "待证事实不属于当前案件")

    if payload.evidence_item_id is not None:
        ev = session.get(models.EvidenceItem, payload.evidence_item_id)
        if ev is None or ev.removed_at is not None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "证据条目不存在")
        if ev.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "证据条目不属于当前案件")
    if payload.material_id is not None:
        mat = session.get(models.Material, payload.material_id)
        if mat is None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "关联材料不存在")
        if mat.case_id != payload.case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "关联材料不属于当前案件")

    existing = session.execute(
        select(models.FactMatrixCell).where(
            models.FactMatrixCell.case_id == payload.case_id,
            models.FactMatrixCell.proposition_id == payload.proposition_id,
            models.FactMatrixCell.evidence_item_id == payload.evidence_item_id,
            models.FactMatrixCell.material_id == payload.material_id,
            models.FactMatrixCell.removed_at.is_(None),
        )
    ).scalar_one_or_none()

    now = _now()
    if existing is None:
        if payload.expected_revision is not None:
            raise WorkbenchError(ErrorCode.CONFLICT, "矩阵单元格已被删除或变更，请刷新后重试")
        row = models.FactMatrixCell(
            id=uuid.uuid4(),
            case_id=payload.case_id,
            proposition_id=payload.proposition_id,
            evidence_item_id=payload.evidence_item_id,
            material_id=payload.material_id,
            strength=payload.strength,
            note=(payload.note or "").strip() or None,
            source_ref=(payload.source_ref or "").strip() or None,
            revision=0,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        target_id = row.id
    else:
        expected = existing.revision if payload.expected_revision is None else payload.expected_revision
        values: dict[str, object] = {
            "strength": payload.strength,
            "updated_at": now,
        }
        if "note" in payload.model_fields_set:
            values["note"] = (payload.note or "").strip() or None
        if "source_ref" in payload.model_fields_set:
            values["source_ref"] = (payload.source_ref or "").strip() or None
        if not update_with_revision(
            session, models.FactMatrixCell, existing.id, expected, **values
        ):
            raise WorkbenchError(ErrorCode.CONFLICT, "矩阵单元格已被修改，请刷新后重试")
        target_id = existing.id

    session.flush()
    audit.record(
        session,
        operation="fact_matrix.upsert_cell",
        target_type="fact_matrix_cell",
        target_id=target_id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return get_matrix(session, payload.case_id)


def remove_cell(session: Session, payload: RemoveMatrixCellInput) -> EvidenceMatrixOutput:
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.FactMatrixCell, payload.cell_id)
    if row is None or row.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "矩阵单元格不存在")
    if row.case_id != payload.case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "矩阵单元格不属于当前案件")

    now = _now()
    if not update_with_revision(
        session,
        models.FactMatrixCell,
        row.id,
        payload.expected_revision,
        removed_at=now,
        updated_at=now,
    ):
        raise WorkbenchError(ErrorCode.CONFLICT, "矩阵单元格已被修改，请刷新后重试")

    audit.record(
        session,
        operation="fact_matrix.remove_cell",
        target_type="fact_matrix_cell",
        target_id=row.id,
        case_id=payload.case_id,
    )
    session.commit()
    session.expire_all()
    return get_matrix(session, payload.case_id)


def export_matrix_csv(session: Session, case_id: uuid.UUID) -> bytes:
    matrix = get_matrix(session, case_id)
    cell_lookup: dict[tuple[str, uuid.UUID, uuid.UUID], MatrixCellOut] = {}
    for cell in matrix.cells:
        if cell.evidence_item_id is not None:
            cell_lookup[("evidence_item", cell.evidence_item_id, cell.proposition_id)] = cell
        elif cell.material_id is not None:
            cell_lookup[("material", cell.material_id, cell.proposition_id)] = cell

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    header = ["类型", "编号", "名称"] + [
        time_export.sanitize_csv_cell(p.title) for p in matrix.propositions
    ]
    writer.writerow(header)

    for row in matrix.rows:
        line = [
            "证据条目" if row.target_kind == "evidence_item" else "案卷材料",
            time_export.sanitize_csv_cell(row.code or ""),
            time_export.sanitize_csv_cell(row.title),
        ]
        for prop in matrix.propositions:
            cell = cell_lookup.get((row.target_kind, row.target_id, prop.id))
            if cell is None:
                line.append("")
            else:
                label = STRENGTH_LABELS.get(cell.strength, cell.strength)
                text = f"{label}（{cell.note}）" if cell.note else label
                line.append(time_export.sanitize_csv_cell(text))
        writer.writerow(line)

    return ("\ufeff" + buf.getvalue()).encode("utf-8")
