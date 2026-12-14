"""Split-screen doc review workbench HTTP, service & MCP @case_guard tests (0012)."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from legal_workbench import mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError

from .test_api import new_case


def _overview(client, case_id: str) -> dict:
    resp = client.get(f"/api/v1/cases/{case_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _seed_parsed_material(
    db,
    store,
    case_uuid: uuid.UUID,
    *,
    name: str,
    text: str,
    page: int,
    segment_id: uuid.UUID | None = None,
    version_kind: str = "original",
    parent_version_id: uuid.UUID | None = None,
) -> dict:
    """One material whose active parse run holds a single page segment."""
    intake = models.Intake(
        id=uuid.uuid4(), case_id=case_uuid, request_key=uuid.uuid4().hex,
        source_label="TEST-ONLY", source_root="/tmp",
    )
    db.add(intake)
    item = models.IntakeItem(
        id=uuid.uuid4(), case_id=case_uuid, intake_id=intake.id,
        relative_source=name, status="ready",
    )
    db.add(item)
    raw = text.encode("utf-8")
    sha = hashlib.sha256(raw).hexdigest()
    stored = store.write_immutable(f"cases/{case_uuid}/originals/{sha}/{name}", raw)
    so = models.StoredObject(
        id=uuid.uuid4(), case_id=case_uuid, sha256=stored.sha256,
        size=stored.size, relative_path=stored.relative_path,
    )
    db.add(so)
    mat = models.Material(
        id=uuid.uuid4(), case_id=case_uuid, intake_item_id=item.id, display_name=name,
    )
    db.add(mat)
    db.flush()
    fv = models.FileVersion(
        id=uuid.uuid4(), case_id=case_uuid, material_id=mat.id,
        stored_object_id=so.id, kind=version_kind, parent_version_id=parent_version_id,
    )
    db.add(fv)
    db.flush()
    if version_kind == "original":
        mat.original_file_version_id = fv.id
    run = models.ParseRun(
        id=uuid.uuid4(), case_id=case_uuid, file_version_id=fv.id,
        sequence=1, status="complete", parser_version="test-1",
    )
    db.add(run)
    db.flush()
    fv.active_parse_run_id = run.id
    unit = models.ParseUnit(
        id=uuid.uuid4(), case_id=case_uuid, parse_run_id=run.id,
        unit_key=f"page:{page}", status="extracted",
    )
    db.add(unit)
    db.flush()
    seg = models.Segment(
        id=segment_id or uuid.uuid4(), case_id=case_uuid, parse_run_id=run.id,
        parse_unit_id=unit.id, locator={"page": page, "unit_key": f"page:{page}"},
        text=text, normalized_text=text,
    )
    db.add(seg)
    db.flush()
    return {
        "material_id": mat.id, "file_version_id": fv.id, "parse_run_id": run.id,
        "segment_id": seg.id, "page": page,
    }


def _add_amount(db, case_uuid: uuid.UUID, segment_id: uuid.UUID, raw_text: str) -> None:
    db.add(models.ExactValue(
        id=uuid.uuid4(), case_id=case_uuid, segment_id=segment_id,
        kind="amount", raw_text=raw_text,
    ))


def test_scan_links_amount_present_in_two_materials_to_one_consistent_source(client, db, store):
    """The same amount in A p.2 and B p.7 must persist one real triple.

    Candidate refs stay complete (sorted), but material, page and the previewed
    file version must all come from the *same* chosen segment — the old code
    kept A's page 2 while persisting B's ref.
    """
    case_id = new_case(client, "TEST-ONLY 同值双材料")
    case_uuid = uuid.UUID(case_id)

    seg_a = uuid.UUID("00000000-0000-0000-0000-0000000000aa")  # B, 第7页
    seg_b = uuid.UUID("ffffffff-0000-0000-0000-0000000000bb")  # A, 第2页
    a = _seed_parsed_material(
        db, store, case_uuid, name="甲材料.txt", text="甲：货款 100.00 元", page=2,
        segment_id=seg_b,
    )
    b = _seed_parsed_material(
        db, store, case_uuid, name="乙材料.txt", text="乙：货款 100.00 元", page=7,
        segment_id=seg_a,
    )
    _add_amount(db, case_uuid, a["segment_id"], "100.00")
    _add_amount(db, case_uuid, b["segment_id"], "100.00")
    db.commit()

    resp = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": "货款 100.00 元。"},
    )
    assert resp.status_code == 200, resp.text
    links = resp.json()["links"]
    assert len(links) == 1
    link = links[0]
    # 排序后的首个候选是 a（乙材料第7页），三元组必须同属这一条。
    assert link["source_ref"] == str(seg_a)
    assert link["target_material_id"] == str(b["material_id"])
    assert link["page_no"] == 7
    assert link["target_file_version_id"] == str(b["file_version_id"])


def test_scan_preview_uses_the_parsed_version_not_the_original(client, db, store):
    """A working copy's parse run must be previewed as that version."""
    case_id = new_case(client, "TEST-ONLY 工作副本版本")
    case_uuid = uuid.UUID(case_id)
    base = _seed_parsed_material(
        db, store, case_uuid, name="合同.txt", text="原件货款 100.00 元", page=1,
    )
    working = _seed_parsed_material(
        db, store, case_uuid, name="合同-修订.txt", text="修订货款 100.00 元", page=3,
        version_kind="working",
    )
    # 同一材料：把工作版本挂到原件的材料上（parent 留空，避免建表时的同材料复合外键）
    db.get(models.FileVersion, working["file_version_id"]).material_id = base["material_id"]
    db.get(models.Material, base["material_id"]).original_file_version_id = base["file_version_id"]
    _add_amount(db, case_uuid, working["segment_id"], "100.00")
    db.commit()

    resp = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": "货款 100.00 元。"},
    )
    assert resp.status_code == 200, resp.text
    link = resp.json()["links"][0]
    assert link["source_ref"] == str(working["segment_id"])
    assert link["page_no"] == 3
    assert link["target_file_version_id"] == str(working["file_version_id"])
    assert link["target_file_version_id"] != str(base["file_version_id"])


def test_manual_review_link_derives_fields_from_same_case_source_ref(client, db, store):
    case_id = new_case(client, "TEST-ONLY 人工带来源")
    case_uuid = uuid.UUID(case_id)
    seeded = _seed_parsed_material(
        db, store, case_uuid, name="发票.txt", text="金额 100.00 元", page=4,
    )
    db.commit()

    resp = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id,
            "anchor_text": "100.00",
            "anchor_kind": "number",
            "char_start": 0,
            "char_end": 6,
            "source_ref": str(seeded["segment_id"]),
        },
    )
    assert resp.status_code == 200, resp.text
    link = resp.json()["links"][0]
    assert link["status"] == "confirmed"
    assert link["target_material_id"] == str(seeded["material_id"])
    assert link["page_no"] == 4
    assert link["target_file_version_id"] == str(seeded["file_version_id"])

    # 显式矛盾字段必须被拒
    conflict = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id,
            "anchor_text": "100.00",
            "anchor_kind": "number",
            "char_start": 0,
            "char_end": 6,
            "source_ref": str(seeded["segment_id"]),
            "page_no": 9,
        },
    )
    assert conflict.status_code == 422
    assert conflict.json()["code"] == "invalid_input"


def test_review_link_rejects_unknown_and_cross_case_source_ref(client, db, store):
    case_id = new_case(client, "TEST-ONLY 来源校验甲")
    other_id = new_case(client, "TEST-ONLY 来源校验乙")
    other = _seed_parsed_material(
        db, store, uuid.UUID(other_id), name="他案.txt", text="他案 100.00 元", page=1,
    )
    db.commit()

    missing = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id, "anchor_text": "100.00", "anchor_kind": "number",
            "char_start": 0, "char_end": 6, "source_ref": str(uuid.uuid4()),
        },
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"

    crossed = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id, "anchor_text": "100.00", "anchor_kind": "number",
            "char_start": 0, "char_end": 6, "source_ref": str(other["segment_id"]),
        },
    )
    assert crossed.status_code == 404
    assert crossed.json()["code"] == "case_mismatch"


def test_text_only_review_link_stays_pending_until_a_material_is_attached(client, db, store):
    case_id = new_case(client, "TEST-ONLY 无出处文字")
    case_uuid = uuid.UUID(case_id)
    seeded = _seed_parsed_material(
        db, store, case_uuid, name="收据.txt", text="金额 100.00 元", page=2,
    )
    db.commit()

    created = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id, "anchor_text": "主张货款", "anchor_kind": "legal_relation",
            "char_start": 0, "char_end": 4,
        },
    )
    assert created.status_code == 200, created.text
    link = created.json()["links"][0]
    assert link["status"] == "pending"

    blocked = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": link["revision"], "status": "confirmed",
        },
    )
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "invalid_input"

    attached = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": link["revision"], "status": "confirmed",
            "target_material_id": str(seeded["material_id"]), "page_no": 2,
        },
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["confirmed_count"] == 1


def test_update_link_checks_locators_against_the_effective_source_ref(client, db, store):
    """旧行已带来源 A 时，仅改材料/页码不得把它与 A 的 ref 拼在一起。

    update_link 现在以「最终有效出处」做一致性校验：显式提交的材料或页码必须与
    最终 source_ref 解析出的出处一致，否则 422 且不落库（状态与修订不动）。
    只有显式传 null 清掉 ref 后，才允许挂到另一份人工材料/页码。
    """
    case_id = new_case(client, "TEST-ONLY 定位冲突")
    case_uuid = uuid.UUID(case_id)
    a = _seed_parsed_material(
        db, store, case_uuid, name="甲材料.txt", text="甲货款 100.00 元", page=2,
    )
    b = _seed_parsed_material(
        db, store, case_uuid, name="乙材料.txt", text="乙货款 100.00 元", page=7,
    )
    db.commit()

    created = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id, "anchor_text": "100.00", "anchor_kind": "number",
            "char_start": 0, "char_end": 6, "source_ref": str(a["segment_id"]),
        },
    )
    assert created.status_code == 200, created.text
    link = created.json()["links"][0]
    assert link["status"] == "confirmed"
    assert link["source_ref"] == str(a["segment_id"])
    assert link["target_material_id"] == str(a["material_id"])
    assert link["page_no"] == 2
    base_revision = link["revision"]

    def _current() -> dict:
        listed = client.get(f"/api/v1/cases/{case_id}/review-links")
        assert listed.status_code == 200, listed.text
        return next(item for item in listed.json()["links"] if item["id"] == link["id"])

    # 仅换材料：A 的 ref + B 的材料被拒，且状态/修订不动
    material_only = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": base_revision,
            "target_material_id": str(b["material_id"]),
        },
    )
    assert material_only.status_code == 422, material_only.text
    assert material_only.json()["code"] == "invalid_input"
    unchanged = _current()
    assert unchanged["status"] == "confirmed"
    assert unchanged["revision"] == base_revision
    assert unchanged["target_material_id"] == str(a["material_id"])
    assert unchanged["page_no"] == 2

    # 仅换异页：同样被拒
    page_only = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": base_revision, "page_no": 9,
        },
    )
    assert page_only.status_code == 422, page_only.text
    assert page_only.json()["code"] == "invalid_input"
    unchanged = _current()
    assert unchanged["status"] == "confirmed"
    assert unchanged["revision"] == base_revision
    assert unchanged["page_no"] == 2

    # 仅确认（不改定位）：改用最终出处校验后仍应通过
    confirmed = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": base_revision, "status": "confirmed", "note": "核对无误",
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    progressed = _current()
    assert progressed["revision"] == base_revision + 1
    assert progressed["note"] == "核对无误"

    # 有效定位（与来源一致的材料 + 页码）正常
    valid = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": progressed["revision"],
            "target_material_id": str(a["material_id"]), "page_no": 2,
        },
    )
    assert valid.status_code == 200, valid.text

    # 显式传 null 清掉 ref 后，才允许挂到另一份人工材料/页码
    cleared = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": progressed["revision"] + 1,
            "source_ref": None, "target_material_id": str(b["material_id"]), "page_no": 7,
        },
    )
    assert cleared.status_code == 200, cleared.text
    manual = _current()
    assert manual["source_ref"] is None
    assert manual["target_material_id"] == str(b["material_id"])
    assert manual["page_no"] == 7


def test_confirmed_link_cannot_clear_both_locators_without_status(client, db, store):
    """已确认行只改定位、同时清空 source_ref 与 target_material_id（省略 status）
    也必须被拒：生效状态仍为 confirmed 时不能没有出处。状态与修订不变。
    """
    case_id = new_case(client, "TEST-ONLY 确认清空出处")
    case_uuid = uuid.UUID(case_id)
    a = _seed_parsed_material(
        db, store, case_uuid, name="甲材料.txt", text="甲货款 100.00 元", page=2,
    )
    db.commit()

    created = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id, "anchor_text": "100.00", "anchor_kind": "number",
            "char_start": 0, "char_end": 6, "source_ref": str(a["segment_id"]),
        },
    )
    assert created.status_code == 200, created.text
    link = created.json()["links"][0]
    assert link["status"] == "confirmed"
    assert link["source_ref"] == str(a["segment_id"])

    # 先做一次有效确认（显式 status），拿到稳定的 confirmed 状态与修订号。
    confirmed = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": link["revision"], "status": "confirmed",
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    confirmed_link = next(
        item for item in confirmed.json()["links"] if item["id"] == link["id"]
    )
    revision = confirmed_link["revision"]

    # 只改定位、把来源与材料都清空且省略 status：生效状态仍 confirmed，必须被拒。
    cleared = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{link['id']}",
        json={
            "case_id": case_id, "link_id": link["id"],
            "expected_revision": revision,
            "source_ref": None, "target_material_id": None,
        },
    )
    assert cleared.status_code == 422, cleared.text
    assert cleared.json()["code"] == "invalid_input"

    listed = client.get(f"/api/v1/cases/{case_id}/review-links")
    assert listed.status_code == 200, listed.text
    current = next(item for item in listed.json()["links"] if item["id"] == link["id"])
    assert current["status"] == "confirmed"
    assert current["revision"] == revision
    assert current["source_ref"] == str(a["segment_id"])
    assert current["target_material_id"] == str(a["material_id"])
    assert current["page_no"] == 2


def test_scan_ignores_pending_agent_entity_alias_and_source(client, db, store):
    """Agent 待复核的新增主体/别名/来源不得被扫描当成已确认事实。"""
    from legal_workbench import graph
    from legal_workbench.schemas import (
        AddAliasInput,
        AddEntityInput,
        AddSourceInput,
        SourceRefInput,
    )

    case_id = new_case(client, "TEST-ONLY 待确认主体")
    case_uuid = uuid.UUID(case_id)
    seeded = _seed_parsed_material(
        db, store, case_uuid, name="底稿.txt", text="北京待定科技有限公司 100.00 元", page=1,
    )
    # 已确认主体：带出处的锚点仍应生成；但它名下待确认的别名/来源不得被采用。
    confirmed = models.CaseEntity(
        id=uuid.uuid4(), case_id=case_uuid, kind="org", name="北京确认科技有限公司",
        created_by="human", updated_by="human",
    )
    db.add(confirmed)
    db.commit()

    graph.add_entity(
        db,
        AddEntityInput(
            case_id=case_uuid, kind="org", name="北京待定科技有限公司",
            request_key=uuid.uuid4().hex,
        ),
        actor="agent", entry="mcp",
    )
    graph.add_alias(
        db, AddAliasInput(case_id=case_uuid, entity_id=confirmed.id, alias="待定简称"),
        actor="agent", entry="mcp",
    )
    graph.add_source(
        db,
        AddSourceInput(
            case_id=case_uuid, entity_id=confirmed.id,
            ref=SourceRefInput(segment_id=seeded["segment_id"]),
            request_key=uuid.uuid4().hex,
        ),
        actor="agent", entry="mcp",
    )
    db.commit()
    db.expire_all()

    resp = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": "北京待定科技有限公司 待定简称 北京确认科技有限公司"},
    )
    assert resp.status_code == 200, resp.text
    links = resp.json()["links"]
    # 待确认主体与待确认别名不得锚定；已确认主体锚定，但其唯一出处仍待复核，
    # 因此不带材料/页码。
    assert {link["anchor_text"] for link in links} == {"北京确认科技有限公司"}
    assert links[0]["target_material_id"] is None
    assert links[0]["page_no"] is None


def test_review_workbench_scan_manual_cas_archive_and_audit(client, db, store):
    case_id = new_case(client, "TEST-ONLY 核对台甲")
    other_id = new_case(client, "TEST-ONLY 核对台乙")
    case_uuid = uuid.UUID(case_id)
    other_uuid = uuid.UUID(other_id)

    # 构造带 ExactValue(amount) 与 GraphEntity 的可扫描底稿
    def _seed_exact_and_entity():
        intake = models.Intake(
            id=uuid.uuid4(), case_id=case_uuid, request_key=uuid.uuid4().hex,
            source_label="TEST-ONLY", source_root="/tmp",
        )
        db.add(intake)
        item = models.IntakeItem(
            id=uuid.uuid4(), case_id=case_uuid, intake_id=intake.id,
            relative_source="合同.txt", status="ready",
        )
        db.add(item)
        raw = b"100000.00"
        sha = hashlib.sha256(raw).hexdigest()
        stored = store.write_immutable(f"cases/{case_uuid}/originals/{sha}/合同.txt", raw)
        so = models.StoredObject(
            id=uuid.uuid4(), case_id=case_uuid, sha256=stored.sha256,
            size=stored.size, relative_path=stored.relative_path,
        )
        db.add(so)
        mat = models.Material(
            id=uuid.uuid4(), case_id=case_uuid, intake_item_id=item.id,
            display_name="供货合同.txt",
        )
        db.add(mat)
        db.flush()
        fv = models.FileVersion(
            id=uuid.uuid4(), case_id=case_uuid, material_id=mat.id,
            stored_object_id=so.id, kind="original",
        )
        db.add(fv)
        db.flush()
        mat.original_file_version_id = fv.id
        run = models.ParseRun(
            id=uuid.uuid4(), case_id=case_uuid, file_version_id=fv.id,
            sequence=1, status="complete", parser_version="test-1",
        )
        db.add(run)
        db.flush()
        fv.active_parse_run_id = run.id
        unit = models.ParseUnit(
            id=uuid.uuid4(), case_id=case_uuid, parse_run_id=run.id,
            unit_key="page:2", status="extracted",
        )
        db.add(unit)
        db.flush()
        seg = models.Segment(
            id=uuid.uuid4(), case_id=case_uuid, parse_run_id=run.id,
            parse_unit_id=unit.id, locator={"page": 2, "unit_key": "page:2"},
            text="货款 100,000.00 元", normalized_text="货款 100,000.00 元",
        )
        db.add(seg)
        db.flush()
        ev = models.ExactValue(
            id=uuid.uuid4(), case_id=case_uuid, segment_id=seg.id,
            kind="amount", raw_text="100,000.00",
        )
        ent = models.CaseEntity(
            id=uuid.uuid4(), case_id=case_uuid, kind="organization",
            name="北京鼎新科技有限公司", created_by="human", updated_by="human",
        )
        db.add_all([ev, ent])
        db.flush()
        # 主体带一条本案真实出处（指向同一段），扫描出的实体锚点才有据可确认。
        db.add(models.GraphSource(
            id=uuid.uuid4(), case_id=case_uuid, entity_id=ent.id,
            segment_id=seg.id, created_by="human",
        ))

        # 他案材料，验证跨案拒绝
        intake_o = models.Intake(
            id=uuid.uuid4(), case_id=other_uuid, request_key=uuid.uuid4().hex,
            source_label="TEST-ONLY", source_root="/tmp",
        )
        db.add(intake_o)
        item_o = models.IntakeItem(
            id=uuid.uuid4(), case_id=other_uuid, intake_id=intake_o.id,
            relative_source="乙.txt", status="ready",
        )
        db.add(item_o)
        mat_o = models.Material(
            id=uuid.uuid4(), case_id=other_uuid, intake_item_id=item_o.id,
            display_name="乙案材料.txt",
        )
        db.add(mat_o)
        db.commit()
        return mat.id, mat_o.id

    mat_id, mat_other_id = _seed_exact_and_entity()

    doc = "原告北京鼎新科技有限公司主张被告支付货款 100,000.00 元。"
    scan_resp = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": doc},
    )
    assert scan_resp.status_code == 200, scan_resp.text
    scanned = scan_resp.json()
    assert scanned["pending_count"] == 2
    kinds = {link["anchor_kind"]: link for link in scanned["links"]}
    assert set(kinds.keys()) == {"entity", "number"}
    assert kinds["number"]["target_material_id"] == str(mat_id)
    assert kinds["number"]["page_no"] == 2

    # 幂等复扫不会产生重复记录
    rescan = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": doc},
    )
    assert rescan.status_code == 200
    assert len(rescan.json()["links"]) == 2

    # 更新确认 + 陈旧 CAS 409
    target = rescan.json()["links"][0]
    confirmed = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{target['id']}",
        json={
            "case_id": case_id,
            "link_id": target["id"],
            "expected_revision": target["revision"],
            "status": "confirmed",
            "note": "核对无误",
        },
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["confirmed_count"] == 1

    stale = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{target['id']}",
        json={
            "case_id": case_id,
            "link_id": target["id"],
            "expected_revision": 0,
            "status": "rejected",
        },
    )
    assert stale.status_code == 409

    # 跨案 target_material_id 必须被拒
    bad = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id,
            "anchor_text": "支付货款",
            "anchor_kind": "legal_relation",
            "char_start": 16,
            "char_end": 20,
            "target_material_id": str(mat_other_id),
        },
    )
    assert bad.status_code == 404
    assert bad.json()["code"] == "case_mismatch"

    # 人工创建法律关系锚点并删除
    manual = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={
            "case_id": case_id,
            "anchor_text": "主张被告支付货款",
            "anchor_kind": "legal_relation",
            "char_start": 14,
            "char_end": 22,
            "target_material_id": str(mat_id),
            "page_no": 2,
            "bbox": {"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.1},
        },
    )
    assert manual.status_code == 200
    created_link = next(l for l in manual.json()["links"] if l["anchor_kind"] == "legal_relation")
    assert created_link["origin"] == "human"
    assert created_link["status"] == "confirmed"

    rem = client.post(
        f"/api/v1/cases/{case_id}/review-links/{created_link['id']}/remove",
        json={"case_id": case_id, "link_id": created_link["id"], "expected_revision": 0},
    )
    assert rem.status_code == 200

    # 归档后只读
    ov = _overview(client, case_id)
    assert client.post(
        f"/api/v1/cases/{case_id}/archive",
        json={"case_id": case_id, "expected_revision": ov["revision"]},
    ).status_code == 200
    assert client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": doc},
    ).status_code == 422

    ops = set(
        db.execute(
            select(models.AuditEvent.operation).where(models.AuditEvent.case_id == case_uuid)
        ).scalars().all()
    )
    assert {
        "review_link.scan",
        "review_link.create",
        "review_link.update",
        "review_link.remove",
    } <= ops


def test_review_workbench_mcp_tools_enforce_case_guard():
    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    for name in ("list_review_links", "add_review_link"):
        assert getattr(tools[name].fn, "__case_guard__", False) is True
    with pytest.raises(WorkbenchError) as exc:
        tools["list_review_links"].fn(case_id=str(uuid.uuid4()))
    assert exc.value.code is ErrorCode.FORBIDDEN


def test_scan_entity_source_fallback_keeps_material_and_page_from_one_source(client, db, store):
    """实体的纯材料/标注来源回落必须从同一条来源取整组材料+页码。

    甲材料（纯材料来源）在前、乙材料原件第 3 页标注在后：旧代码只各取首个非空
    值，把甲材料的材料号配上乙标注的页码。回落应取第一条来源的整组，得到甲材料
    且无页码。
    """
    case_id = new_case(client, "TEST-ONLY 实体来源一致")
    case_uuid = uuid.UUID(case_id)
    mat_a = _seed_parsed_material(
        db, store, case_uuid, name="甲材料.txt", text="甲材料", page=2,
    )
    mat_b = _seed_parsed_material(
        db, store, case_uuid, name="乙材料.txt", text="乙材料", page=1,
    )
    # 乙材料原件上的第 3 页标注（版本即原件，其页码本身有效）。
    annot = models.Annotation(
        id=uuid.uuid4(), case_id=case_uuid, file_version_id=mat_b["file_version_id"],
        page=3, author="agent", kind="interpretation", body="TEST-ONLY 标注", revision=0,
    )
    ent = models.CaseEntity(
        id=uuid.uuid4(), case_id=case_uuid, kind="org", name="北京鼎新科技有限公司",
        created_by="human", updated_by="human",
    )
    db.add_all([annot, ent])
    db.flush()
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db.add_all([
        models.GraphSource(
            id=uuid.uuid4(), case_id=case_uuid, entity_id=ent.id,
            material_id=mat_a["material_id"], created_by="human", created_at=t0,
        ),
        models.GraphSource(
            id=uuid.uuid4(), case_id=case_uuid, entity_id=ent.id,
            annotation_id=annot.id, created_by="human",
            created_at=t0 + timedelta(seconds=1),
        ),
    ])
    db.commit()

    resp = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": "北京鼎新科技有限公司 主张货款"},
    )
    assert resp.status_code == 200, resp.text
    links = resp.json()["links"]
    assert len(links) == 1
    link = links[0]
    assert link["anchor_text"] == "北京鼎新科技有限公司"
    assert link["target_material_id"] == str(mat_a["material_id"])
    assert link["page_no"] is None


def test_scan_entity_derived_annotation_keeps_material_without_leaking_page(client, db, store):
    """派生文件版本上的标注不得把页码套到原件预览上：保留材料、页码留待复核。"""
    case_id = new_case(client, "TEST-ONLY 派生标注")
    case_uuid = uuid.UUID(case_id)
    base = _seed_parsed_material(
        db, store, case_uuid, name="原件.txt", text="原件正文", page=1,
    )
    working = _seed_parsed_material(
        db, store, case_uuid, name="修订.txt", text="修订正文", page=3,
        version_kind="working",
    )
    # 同一材料：把工作版本挂到原件材料上（parent 留空，避免复合外键）。
    db.get(models.FileVersion, working["file_version_id"]).material_id = base["material_id"]
    db.get(models.Material, base["material_id"]).original_file_version_id = base["file_version_id"]
    annot = models.Annotation(
        id=uuid.uuid4(), case_id=case_uuid, file_version_id=working["file_version_id"],
        page=3, author="agent", kind="interpretation", body="TEST-ONLY 派生标注", revision=0,
    )
    ent = models.CaseEntity(
        id=uuid.uuid4(), case_id=case_uuid, kind="org", name="北京鼎新科技有限公司",
        created_by="human", updated_by="human",
    )
    db.add_all([annot, ent])
    db.flush()
    db.add(models.GraphSource(
        id=uuid.uuid4(), case_id=case_uuid, entity_id=ent.id,
        annotation_id=annot.id, created_by="human",
    ))
    db.commit()

    resp = client.post(
        f"/api/v1/cases/{case_id}/review-links/scan",
        json={"case_id": case_id, "document_text": "北京鼎新科技有限公司 主张"},
    )
    assert resp.status_code == 200, resp.text
    links = resp.json()["links"]
    assert len(links) == 1
    link = links[0]
    assert link["target_material_id"] == str(base["material_id"])
    # 派生版本的第 3 页不能落到原件预览上。
    assert link["page_no"] is None
    assert link["target_file_version_id"] == str(base["file_version_id"])
