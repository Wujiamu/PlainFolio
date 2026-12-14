"""证据条目 × 待证事实命题二维覆盖矩阵服务（支持人工编辑、Agent 提案审批与 CSV 导出）。"""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, cases, evidence_catalog, models, time_export
from .db import update_with_revision
from .errors import ErrorCode, WorkbenchError
from .source_refs import resolve_fact_source_ref
from .schemas import (
    AddMatrixPropositionInput,
    EvidenceMatrixOutput,
    MatrixCellOut,
    MatrixProposalOut,
    MatrixPropositionOut,
    MatrixRowOut,
    ProposeMatrixCellInput,
    ProposeMatrixPropositionInput,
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
    """在案件共享锁下一致读取二维证据覆盖矩阵、缺口统计与待审批提案。

    仅统计当前未删除且所属分组未删除的证据条目与可见命题上的单元格，
    证据编号统一从证据目录服务获取；同时标出空白命题、孤证命题与存在反驳的命题。
    """
    # 一致读：先取案件行共享锁，下面的多个 SELECT 才不会被 accept 之类的同案写入
    # 撕成「提案还在 pending」与「已写正式格」两个时刻的混合结果。
    cases.lock_case_shared(session, case_id)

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
    # 证据号以证据目录为唯一来源：删除分组会重排后续组号，矩阵不得自算。
    # 未确认/待确认条目没有正式编号，沿用目录既有的「未编号」文字，
    # 既不会臆造号码，也避免以空值伪装成「案卷材料」行。
    confirmed_groups, confirmed_items, _confirmed_bindings = (
        evidence_catalog.confirmed_catalog_rows(session, case_id)
    )
    numbers, _group_numbers = evidence_catalog.compute_numbers(
        confirmed_groups, confirmed_items
    )
    rows: list[MatrixRowOut] = []
    seen_targets: set[tuple[str, uuid.UUID]] = set()
    for item in ev_items:
        grp = groups.get(item.group_id)
        if grp is None:
            continue
        rows.append(
            MatrixRowOut(
                target_kind="evidence_item",
                target_id=item.id,
                code=numbers.get(str(item.id), "未编号"),
                title=item.title,
            )
        )
        seen_targets.add(("evidence_item", item.id))

    # 仅在当前可见命题与可见证据条目（其分组仍可见）上的格进入矩阵。
    # 目录软删除只改变可见性：历史格保留在库中，撤销删除后自动恢复。
    visible_prop_ids = {prop.id for prop in props}
    visible_item_ids = {item.id for item in ev_items if item.group_id in groups}
    cells = [
        cell
        for cell in cells
        if cell.proposition_id in visible_prop_ids
        and (cell.evidence_item_id is None or cell.evidence_item_id in visible_item_ids)
    ]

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
    # 待确认提案单独返回：不参与空白/孤证/反驳统计，也不进 CSV。
    proposals = list(
        session.execute(
            select(models.FactMatrixProposal)
            .where(
                models.FactMatrixProposal.case_id == case_id,
                models.FactMatrixProposal.status == "pending",
            )
            .order_by(models.FactMatrixProposal.created_at.asc(),
                      models.FactMatrixProposal.id.asc())
        ).scalars().all()
    )
    return EvidenceMatrixOutput(
        propositions=props_out,
        rows=rows,
        cells=cells_out,
        blank_proposition_ids=blank_ids,
        isolated_proposition_ids=isolated_ids,
        rebutted_proposition_ids=rebutted_ids,
        pending_proposals=[_proposal_out(row) for row in proposals],
        pending_count=len(proposals),
    )


def _proposal_out(row: models.FactMatrixProposal) -> MatrixProposalOut:
    return MatrixProposalOut(
        id=row.id,
        case_id=row.case_id,
        kind=row.kind,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        payload=row.payload,
        target_proposition_id=row.target_proposition_id,
        target_cell_id=row.target_cell_id,
        expected_revision=row.expected_revision,
        target_snapshot=row.target_snapshot,
        actor=row.actor,  # type: ignore[arg-type]
        entry=row.entry,
        reviewed_at=row.reviewed_at,
        reviewed_by=row.reviewed_by,
        created_at=row.created_at,
    )


def add_proposition(
    session: Session, payload: AddMatrixPropositionInput
) -> EvidenceMatrixOutput:
    """在可写案件下新增待证事实命题列并提交事务，返回最新矩阵视图。"""
    cases.lock_case_writable(session, payload.case_id)
    _insert_proposition(session, payload)
    session.commit()
    return get_matrix(session, payload.case_id)


def _insert_proposition(
    session: Session, payload: AddMatrixPropositionInput
) -> models.FactMatrixProposition:
    """不提交、不审计的写入原语：人工命令与「接受提案」共用同一事务。"""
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
    return row


def upsert_cell(session: Session, payload: UpsertMatrixCellInput) -> EvidenceMatrixOutput:
    """人工新增或按期望修订号更新矩阵单元格的证明力、备注与出处，提交后返回最新矩阵。"""
    cases.lock_case_writable(session, payload.case_id)
    _apply_cell(session, payload)
    session.commit()
    session.expire_all()
    return get_matrix(session, payload.case_id)


def _cell_target(
    session: Session, case_id: uuid.UUID, proposition_id: uuid.UUID,
    evidence_item_id: uuid.UUID | None, material_id: uuid.UUID | None,
) -> models.FactMatrixCell | None:
    return session.execute(
        select(models.FactMatrixCell).where(
            models.FactMatrixCell.case_id == case_id,
            models.FactMatrixCell.proposition_id == proposition_id,
            models.FactMatrixCell.evidence_item_id == evidence_item_id,
            models.FactMatrixCell.material_id == material_id,
            models.FactMatrixCell.removed_at.is_(None),
        )
    ).scalar_one_or_none()


def _validate_cell_targets(
    session: Session, case_id: uuid.UUID, proposition_id: uuid.UUID,
    evidence_item_id: uuid.UUID | None, material_id: uuid.UUID | None,
) -> models.FactMatrixProposition:
    """校验矩阵单元格目标的排他性（证据条目与材料二选一）、同案归属及可见性。"""
    has_ev = evidence_item_id is not None
    has_mat = material_id is not None
    if has_ev == has_mat:
        raise WorkbenchError(
            ErrorCode.INVALID_INPUT,
            "单元格必须且只能绑定一个证据条目（evidence_item_id）或材料（material_id）",
        )

    prop = session.get(models.FactMatrixProposition, proposition_id)
    if prop is None or prop.removed_at is not None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "待证事实不存在")
    if prop.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "待证事实不属于当前案件")

    if evidence_item_id is not None:
        ev = session.get(models.EvidenceItem, evidence_item_id)
        if ev is None or ev.removed_at is not None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "证据条目不存在")
        if ev.case_id != case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "证据条目不属于当前案件")
        # 目录撤销可能让条目先于其分组恢复：挂在已删分组上的条目在矩阵中
        # 不可见，写入会让格与行脱节，必须在同一写锁内拒绝且不落库。
        grp = session.get(models.EvidenceGroup, ev.group_id)
        if grp is None or grp.removed_at is not None:
            raise WorkbenchError(
                ErrorCode.INVALID_INPUT,
                "证据条目所属分组已删除：请先在证据目录恢复分组",
            )
    if material_id is not None:
        mat = session.get(models.Material, material_id)
        if mat is None:
            raise WorkbenchError(ErrorCode.NOT_FOUND, "关联材料不存在")
        if mat.case_id != case_id:
            raise WorkbenchError(ErrorCode.CASE_MISMATCH, "关联材料不属于当前案件")
    return prop


def _apply_cell(
    session: Session, payload: UpsertMatrixCellInput
) -> models.FactMatrixCell:
    """不提交的写入原语：人工 upsert 与「接受提案」共用。

    省略的 note/source_ref 保留原值（仅在 ``model_fields_set`` 中显式给出时才改写）。
    既有格必须带 ``expected_revision`` 做 CAS，不再静默按当前 revision 覆盖；
    新建格可省略 revision。source_ref 经 ``source_refs`` 共享 helper 校验为本案真实引用。
    """
    _validate_cell_targets(session, payload.case_id, payload.proposition_id,
                           payload.evidence_item_id, payload.material_id)
    existing = _cell_target(session, payload.case_id, payload.proposition_id,
                            payload.evidence_item_id, payload.material_id)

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
            source_ref=resolve_fact_source_ref(
                session, payload.case_id, payload.source_ref, material_id=payload.material_id),
            revision=0,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
    else:
        if payload.expected_revision is None:
            # 既有格不提供 revision 时不再静默按当前 revision 覆盖，直接拒绝。
            raise WorkbenchError(
                ErrorCode.INVALID_INPUT,
                "更新已有矩阵单元格必须提供 expected_revision；新建可省略",
            )
        values: dict[str, object] = {
            "strength": payload.strength,
            "updated_at": now,
        }
        if "note" in payload.model_fields_set:
            values["note"] = (payload.note or "").strip() or None
        if "source_ref" in payload.model_fields_set:
            values["source_ref"] = resolve_fact_source_ref(
                session, payload.case_id, payload.source_ref, material_id=payload.material_id)
        if not update_with_revision(
            session, models.FactMatrixCell, existing.id, payload.expected_revision, **values
        ):
            raise WorkbenchError(ErrorCode.CONFLICT, "矩阵单元格已被修改，请刷新后重试")
        row = existing

    audit.record(
        session,
        operation="fact_matrix.upsert_cell",
        target_type="fact_matrix_cell",
        target_id=row.id,
        case_id=payload.case_id,
    )
    return row


# --- Agent 提案（0014）：提出 → 人工接受/驳回 ---------------------------------


def _proposal_or_error(
    session: Session, case_id: uuid.UUID, proposal_id: uuid.UUID
) -> models.FactMatrixProposal:
    row = session.get(models.FactMatrixProposal, proposal_id)
    if row is None:
        raise WorkbenchError(ErrorCode.NOT_FOUND, "矩阵提案不存在")
    if row.case_id != case_id:
        raise WorkbenchError(ErrorCode.CASE_MISMATCH, "矩阵提案不属于当前案件")
    return row


def _cell_snapshot(row: models.FactMatrixCell) -> dict[str, object]:
    return {
        "cell_id": str(row.id),
        "revision": row.revision,
        "strength": row.strength,
        "note": row.note,
        "source_ref": row.source_ref,
    }


def _propose(
    session: Session,
    case_id: uuid.UUID,
    kind: str,
    payload: dict[str, object],
    *,
    target_proposition_id: uuid.UUID | None,
    target_cell_id: uuid.UUID | None,
    expected_revision: int | None,
    target_snapshot: dict[str, object] | None,
    operation: str,
    actor: str = "agent",
    entry: str = "mcp",
) -> models.FactMatrixProposal:
    """在事务中写入一条待审批的 Agent 矩阵提案及审计记录（不提交，不改正式矩阵）。"""
    row = models.FactMatrixProposal(
        id=uuid.uuid4(),
        case_id=case_id,
        kind=kind,
        status="pending",
        payload=payload,
        target_proposition_id=target_proposition_id,
        target_cell_id=target_cell_id,
        expected_revision=expected_revision,
        target_snapshot=target_snapshot,
        actor=actor,
        entry=entry,
        created_at=_now(),
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        operation=operation,
        target_type="fact_matrix_proposal",
        target_id=row.id,
        case_id=case_id,
    )
    return row


def propose_proposition(
    session: Session, payload: ProposeMatrixPropositionInput
) -> EvidenceMatrixOutput:
    """Agent 新增待证事实列：只落提案，正式矩阵不变。"""
    cases.lock_case_writable(session, payload.case_id)
    title = payload.title.strip()
    if not title:
        raise WorkbenchError(ErrorCode.INVALID_INPUT, "待证事实标题不能为空")
    _propose(
        session,
        payload.case_id,
        "proposition",
        {"title": title[:200],
         "category": (payload.category or "").strip() or None,
         "position": payload.position},
        target_proposition_id=None,
        target_cell_id=None,
        expected_revision=None,
        target_snapshot=None,
        operation="fact_matrix.propose_proposition",
    )
    session.commit()
    return get_matrix(session, payload.case_id)


def propose_cell(
    session: Session, payload: ProposeMatrixCellInput
) -> EvidenceMatrixOutput:
    """Agent 写入/更新单元格：只落提案，并记录目标格当时的 revision 与字段值。"""
    cases.lock_case_writable(session, payload.case_id)
    _validate_cell_targets(session, payload.case_id, payload.proposition_id,
                           payload.evidence_item_id, payload.material_id)
    existing = _cell_target(session, payload.case_id, payload.proposition_id,
                            payload.evidence_item_id, payload.material_id)

    data: dict[str, object] = {"strength": payload.strength}
    if "note" in payload.model_fields_set:
        data["note"] = (payload.note or "").strip() or None
    if "source_ref" in payload.model_fields_set:
        data["source_ref"] = resolve_fact_source_ref(
            session, payload.case_id, payload.source_ref, material_id=payload.material_id)
    if payload.clear_note:
        data["note"] = None
    if payload.clear_source:
        data["source_ref"] = None

    if existing is not None:
        if payload.expected_revision is None:
            # 既有格必须带 revision 才允许改动，不再静默锚定在当前 revision。
            raise WorkbenchError(
                ErrorCode.INVALID_INPUT,
                "更新已有矩阵单元格必须提供 expected_revision；新建可省略",
            )
        if payload.expected_revision != existing.revision:
            raise WorkbenchError(
                ErrorCode.CONFLICT,
                "矩阵单元格已被修改，请刷新后重试",
                {"expected_revision": payload.expected_revision,
                 "actual_revision": existing.revision},
            )
    elif payload.expected_revision is not None:
        # 调用方认为该格存在（携带了 revision），但它已被删除：拒绝而不是新建。
        raise WorkbenchError(ErrorCode.CONFLICT, "矩阵单元格已被删除或变更，请刷新后重试")

    _propose(
        session,
        payload.case_id,
        "cell",
        {
            "proposition_id": str(payload.proposition_id),
            "evidence_item_id": str(payload.evidence_item_id) if payload.evidence_item_id else None,
            "material_id": str(payload.material_id) if payload.material_id else None,
            **data,
        },
        target_proposition_id=payload.proposition_id,
        target_cell_id=existing.id if existing is not None else None,
        expected_revision=existing.revision if existing is not None else None,
        target_snapshot=_cell_snapshot(existing) if existing is not None else None,
        operation="fact_matrix.propose_cell",
    )
    session.commit()
    return get_matrix(session, payload.case_id)


def _snapshot_matches(snapshot: dict[str, object] | None,
                      current: models.FactMatrixCell | None) -> bool:
    if snapshot is None:
        return current is None
    if current is None or current.removed_at is not None:
        return False
    return (str(current.id) == snapshot.get("cell_id")
            and current.revision == snapshot.get("revision"))


def accept_proposal(
    session: Session, case_id: uuid.UUID, proposal_id: uuid.UUID, *, actor: str = "human"
) -> EvidenceMatrixOutput:
    """人工接受提案：单事务内校验目标未过期并写正式矩阵。"""
    if actor != "human":
        raise WorkbenchError(ErrorCode.FORBIDDEN, "只有承办人可以确认矩阵提案")
    cases.lock_case_writable(session, case_id)
    proposal = _proposal_or_error(session, case_id, proposal_id)
    if proposal.status != "pending":
        raise WorkbenchError(ErrorCode.CONFLICT, "该提案已处理，请刷新后重试",
                             {"status": proposal.status})

    if proposal.kind == "proposition":
        payload = AddMatrixPropositionInput(case_id=case_id, **proposal.payload)
        _insert_proposition(session, payload)
    else:
        data = dict(proposal.payload)
        evidence_item_id = data.pop("evidence_item_id", None)
        material_id = data.pop("material_id", None)
        cell_payload = UpsertMatrixCellInput(
            case_id=case_id,
            proposition_id=uuid.UUID(str(data["proposition_id"])),
            evidence_item_id=uuid.UUID(evidence_item_id) if evidence_item_id else None,
            material_id=uuid.UUID(material_id) if material_id else None,
            strength=data["strength"],
            expected_revision=proposal.expected_revision,
            **{key: data[key] for key in ("note", "source_ref") if key in data},
        )
        _validate_cell_targets(session, case_id, cell_payload.proposition_id,
                               cell_payload.evidence_item_id, cell_payload.material_id)
        current = _cell_target(session, case_id, cell_payload.proposition_id,
                               cell_payload.evidence_item_id, cell_payload.material_id)
        if not _snapshot_matches(proposal.target_snapshot, current):
            raise WorkbenchError(
                ErrorCode.CONFLICT,
                "目标单元格已被人工修改或删除，提案已过期：请驳回后重新提交",
            )
        _apply_cell(session, cell_payload)

    proposal.status = "accepted"
    proposal.reviewed_at = _now()
    proposal.reviewed_by = actor
    audit.record(
        session,
        operation="fact_matrix.accept_proposal",
        target_type="fact_matrix_proposal",
        target_id=proposal.id,
        case_id=case_id,
    )
    session.commit()
    session.expire_all()
    return get_matrix(session, case_id)


def reject_proposal(
    session: Session, case_id: uuid.UUID, proposal_id: uuid.UUID, *, actor: str = "human"
) -> EvidenceMatrixOutput:
    """人工驳回提案：正式矩阵不变。"""
    if actor != "human":
        raise WorkbenchError(ErrorCode.FORBIDDEN, "只有承办人可以驳回矩阵提案")
    cases.lock_case_writable(session, case_id)
    proposal = _proposal_or_error(session, case_id, proposal_id)
    if proposal.status != "pending":
        raise WorkbenchError(ErrorCode.CONFLICT, "该提案已处理，请刷新后重试",
                             {"status": proposal.status})
    proposal.status = "rejected"
    proposal.reviewed_at = _now()
    proposal.reviewed_by = actor
    audit.record(
        session,
        operation="fact_matrix.reject_proposal",
        target_type="fact_matrix_proposal",
        target_id=proposal.id,
        case_id=case_id,
    )
    session.commit()
    return get_matrix(session, case_id)


def remove_cell(session: Session, payload: RemoveMatrixCellInput) -> EvidenceMatrixOutput:
    """按期望修订号软删除矩阵单元格并记录审计日志，返回最新矩阵视图。"""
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
    """将当前有效证据覆盖矩阵导出为防公式注入的 UTF-8(BOM) CSV 字节流（不含待审批提案）。"""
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
