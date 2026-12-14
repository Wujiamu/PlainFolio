"""005/0013 复核台版本归属：分析版本作用域、粘贴摘要隔离与存量旧行保留。

覆盖实测缺陷：A 第一版确认锚点后，A 第二版正文不得复用旧确认；扫描只能依据
服务端不可变版本内容，绝不把「包装成已存分析的改写正文」落库；自由粘贴按正文
SHA-256 隔离；重复扫描不重建已确认/已驳回的同一锚点；存量旧行保留不混入现行文书。
"""
from __future__ import annotations

import hashlib
import uuid

import pytest
from sqlalchemy import select

from legal_workbench import mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError

from .test_api import new_case


def _seed_exact_value(db, store, case_id: uuid.UUID, raw_text: str = "100,000.00") -> None:
    """构造一条可扫描的 ExactValue(amount) 与 GraphEntity。"""
    intake = models.Intake(
        id=uuid.uuid4(), case_id=case_id, request_key=uuid.uuid4().hex,
        source_label="TEST-ONLY", source_root="/tmp",
    )
    db.add(intake)
    item = models.IntakeItem(
        id=uuid.uuid4(), case_id=case_id, intake_id=intake.id,
        relative_source="合同.txt", status="ready",
    )
    db.add(item)
    raw = raw_text.encode()
    sha = hashlib.sha256(raw).hexdigest()
    stored = store.write_immutable(f"cases/{case_id}/originals/{sha}/合同.txt", raw)
    so = models.StoredObject(
        id=uuid.uuid4(), case_id=case_id, sha256=stored.sha256,
        size=stored.size, relative_path=stored.relative_path,
    )
    db.add(so)
    db.flush()
    mat = models.Material(
        id=uuid.uuid4(), case_id=case_id, intake_item_id=item.id,
        display_name="供货合同.txt",
    )
    db.add(mat)
    db.flush()
    fv = models.FileVersion(
        id=uuid.uuid4(), case_id=case_id, material_id=mat.id,
        stored_object_id=so.id, kind="original",
    )
    db.add(fv)
    db.flush()
    mat.original_file_version_id = fv.id
    run = models.ParseRun(
        id=uuid.uuid4(), case_id=case_id, file_version_id=fv.id,
        sequence=1, status="complete", parser_version="test-1",
    )
    db.add(run)
    db.flush()
    fv.active_parse_run_id = run.id
    unit = models.ParseUnit(
        id=uuid.uuid4(), case_id=case_id, parse_run_id=run.id,
        unit_key="page:1", status="extracted",
    )
    db.add(unit)
    db.flush()
    seg = models.Segment(
        id=uuid.uuid4(), case_id=case_id, parse_run_id=run.id,
        parse_unit_id=unit.id, locator={"page": 1, "unit_key": "page:1"},
        text=f"货款 {raw_text} 元", normalized_text=f"货款 {raw_text} 元",
    )
    db.add(seg)
    db.flush()
    db.add_all([
        models.ExactValue(
            id=uuid.uuid4(), case_id=case_id, segment_id=seg.id,
            kind="amount", raw_text=raw_text,
        ),
        models.CaseEntity(
            id=uuid.uuid4(), case_id=case_id, kind="organization",
            name="北京鼎新科技有限公司", created_by="human", updated_by="human",
        ),
    ])
    db.commit()


def _save_analysis(client, case_id: str, content: str, *,
                   analysis_id: str | None = None,
                   expected_revision: int | None = None) -> dict:
    body: dict = {
        "case_id": case_id,
        "title": "TEST-ONLY 分析",
        "content": content,
        "statement_kind": "agent_analysis",
        "source_refs": [],
    }
    if analysis_id is not None:
        body["analysis_id"] = analysis_id
        body["expected_revision"] = expected_revision
    resp = client.post(f"/api/v1/cases/{case_id}/analyses", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _scan(client, case_id: str, **body) -> dict:
    resp = client.post(f"/api/v1/cases/{case_id}/review-links/scan",
                       json={"case_id": case_id, **body})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_review_link_version_scope_isolates_v1_from_v2(client, db, store):
    case_id = new_case(client, "TEST-ONLY 版本归属")
    _seed_exact_value(db, store, uuid.UUID(case_id))

    v1_content = "原告北京鼎新科技有限公司主张货款 100,000.00 元。"
    first = _save_analysis(client, case_id, v1_content)
    aid = first["analysis_id"]
    v1_version = first["version_id"]

    # 选择分析（省略 version_id）→ 取真实当前版本 v1
    scanned = _scan(client, case_id, analysis_id=aid)
    assert scanned["pending_count"] == 2
    assert {l["analysis_version_id"] for l in scanned["links"]} == {v1_version}

    target = next(l for l in scanned["links"] if l["anchor_kind"] == "number")
    confirmed = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{target['id']}",
        json={"case_id": case_id, "link_id": target["id"],
              "expected_revision": target["revision"], "status": "confirmed"},
    )
    assert confirmed.status_code == 200, confirmed.text

    # 保存第二版不同正文
    v2_content = "原告主张货款 100,000.00 元。"
    second = _save_analysis(client, case_id, v2_content,
                            analysis_id=aid, expected_revision=0)
    v2_version = second["version_id"]
    assert v2_version != v1_version

    # 关键回归：仅按 analysis_id 查询 → 当前版本 v2，绝不附上 v1 的确认
    current = client.get(f"/api/v1/cases/{case_id}/review-links",
                         params={"analysis_id": aid})
    assert current.status_code == 200, current.text
    cur = current.json()
    assert all(l["analysis_version_id"] == v2_version for l in cur["links"])
    assert cur["confirmed_count"] == 0

    # 显式指定旧版本 → 只读查看 v1 历史（含其确认）
    history = client.get(f"/api/v1/cases/{case_id}/review-links",
                         params={"analysis_id": aid, "analysis_version_id": v1_version})
    assert history.status_code == 200, history.text
    hist = history.json()
    assert hist["confirmed_count"] == 1
    hist_link = hist["links"][0]

    # 传入非当前版本扫描 → 409 请刷新
    stale = client.post(f"/api/v1/cases/{case_id}/review-links/scan",
                        json={"case_id": case_id, "analysis_id": aid,
                              "analysis_version_id": v1_version})
    assert stale.status_code == 409
    assert stale.json()["code"] == "conflict"

    # 客户端改写正文包装成已存分析 → 422 拒绝
    rewritten = client.post(f"/api/v1/cases/{case_id}/review-links/scan",
                            json={"case_id": case_id, "analysis_id": aid,
                                  "analysis_version_id": v2_version,
                                  "document_text": "用户手动改写的正文 100,000.00 元。"})
    assert rewritten.status_code == 422
    assert rewritten.json()["code"] == "invalid_input"

    # 按当前版本 v2 扫描：落库绑定 v2
    rescanned = _scan(client, case_id, analysis_id=aid)
    assert {l["analysis_version_id"] for l in rescanned["links"]} == {v2_version}

    # 旧版本锚点不得在新版被确认（历史只读）
    rejected = client.patch(
        f"/api/v1/cases/{case_id}/review-links/{hist_link['id']}",
        json={"case_id": case_id, "link_id": hist_link["id"],
              "expected_revision": hist_link["revision"], "status": "rejected"},
    )
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "conflict"


def test_review_link_rescan_keeps_decided_anchors(client, db, store):
    case_id = new_case(client, "TEST-ONLY 重扫幂等")
    _seed_exact_value(db, store, uuid.UUID(case_id))
    text = "原告北京鼎新科技有限公司主张货款 100,000.00 元。"

    first = _scan(client, case_id, document_text=text)
    assert first["pending_count"] == 2
    number = next(l for l in first["links"] if l["anchor_kind"] == "number")
    entity = next(l for l in first["links"] if l["anchor_kind"] == "entity")

    for link, status in ((number, "confirmed"), (entity, "rejected")):
        resp = client.patch(
            f"/api/v1/cases/{case_id}/review-links/{link['id']}",
            json={"case_id": case_id, "link_id": link["id"],
                  "expected_revision": link["revision"], "status": status},
        )
        assert resp.status_code == 200, resp.text

    again = _scan(client, case_id, document_text=text)
    assert again["confirmed_count"] == 1
    assert again["rejected_count"] == 1
    assert again["pending_count"] == 0
    decided = {l["id"]: l["status"] for l in again["links"]}
    assert decided[number["id"]] == "confirmed"
    assert decided[entity["id"]] == "rejected"


def test_review_link_free_paste_scopes_isolated_by_digest(client, db, store):
    case_id = new_case(client, "TEST-ONLY 粘贴摘要隔离")
    _seed_exact_value(db, store, uuid.UUID(case_id))
    text_a = "原告北京鼎新科技有限公司主张货款 100,000.00 元。"
    text_b = "被告北京鼎新科技有限公司抗辩货款 100,000.00 元。"
    digest_a = hashlib.sha256(text_a.encode("utf-8")).hexdigest()
    digest_b = hashlib.sha256(text_b.encode("utf-8")).hexdigest()
    assert digest_a != digest_b

    scan_a = _scan(client, case_id, document_text=text_a)
    assert {l["document_sha256"] for l in scan_a["links"]} == {digest_a}

    scan_b = _scan(client, case_id, document_text=text_b)
    assert {l["document_sha256"] for l in scan_b["links"]} == {digest_b}
    assert {l["id"] for l in scan_b["links"]}.isdisjoint({l["id"] for l in scan_a["links"]})

    only_a = client.get(f"/api/v1/cases/{case_id}/review-links",
                        params={"document_sha256": digest_a})
    assert only_a.status_code == 200, only_a.text
    assert {l["document_sha256"] for l in only_a.json()["links"]} == {digest_a}

    # 同摘要重扫仍只返回本摘要范围
    again = _scan(client, case_id, document_text=text_a)
    assert {l["document_sha256"] for l in again["links"]} == {digest_a}


def test_review_link_legacy_rows_preserved_but_hidden_from_current(client, db, store):
    case_id = new_case(client, "TEST-ONLY 存量旧行")
    case_uuid = uuid.UUID(case_id)
    first = _save_analysis(client, case_id, "原告主张货款 100,000.00 元。")
    aid = first["analysis_id"]

    # 存量旧行：仅有 analysis_id，无版本、无摘要（0013 之前的历史范围）
    legacy = models.DocReviewLink(
        id=uuid.uuid4(), case_id=case_uuid, analysis_id=uuid.UUID(aid),
        anchor_text="主张货款", anchor_kind="legal_relation",
        char_start=0, char_end=4, origin="human", status="confirmed",
    )
    db.add(legacy)
    db.commit()

    # 无 filter 的管理视图仍能看到存量旧行
    all_links = client.get(f"/api/v1/cases/{case_id}/review-links")
    assert all_links.status_code == 200, all_links.text
    assert str(legacy.id) in {l["id"] for l in all_links.json()["links"]}

    # 按分析当前版本过滤时不混入存量旧行
    current = client.get(f"/api/v1/cases/{case_id}/review-links",
                         params={"analysis_id": aid})
    assert str(legacy.id) not in {l["id"] for l in current.json()["links"]}

    # 扫描不会动到存量旧行
    _scan(client, case_id, analysis_id=aid)
    db.expire_all()
    assert db.get(models.DocReviewLink, legacy.id) is not None
    assert db.get(models.DocReviewLink, legacy.id).removed_at is None


def test_review_link_mcp_query_scoped_entry(client, db, store, agent_access_open):
    case_id = new_case(client, "TEST-ONLY MCP 查询入口")
    _seed_exact_value(db, store, uuid.UUID(case_id))
    first = _save_analysis(client, case_id, "原告主张货款 100,000.00 元。")
    aid = first["analysis_id"]
    scanned = _scan(client, case_id, analysis_id=aid)

    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    listed = tools["list_review_links"].fn(
        case_id=case_id, analysis_id=aid, analysis_version_id=first["version_id"]
    )
    assert {l["analysis_version_id"] for l in listed["links"]} == {first["version_id"]}
    assert len(listed["links"]) == len(scanned["links"])


def test_review_link_historical_version_writes_are_rejected(
    client, db, store, agent_access_open
):
    """历史绑定版本只读：创建、显式改出处、无状态改动/删除与 Agent 写入均拒绝，历史查询保留。"""
    case_id = new_case(client, "TEST-ONLY 历史只读写入")
    case_uuid = uuid.UUID(case_id)
    _seed_exact_value(db, store, case_uuid)

    v1_content = "原告北京鼎新科技有限公司主张货款 100,000.00 元。"
    first = _save_analysis(client, case_id, v1_content)
    aid = first["analysis_id"]
    v1_version = first["version_id"]
    scanned = _scan(client, case_id, analysis_id=aid)
    hist_link = next(l for l in scanned["links"] if l["anchor_kind"] == "entity")
    assert hist_link["analysis_version_id"] == v1_version

    # 第二版成为当前版本 → v1 变历史只读
    second = _save_analysis(client, case_id, "原告主张货款 100,000.00 元。",
                            analysis_id=aid, expected_revision=0)
    v2_version = second["version_id"]
    assert v2_version != v1_version

    seg_id = db.execute(
        select(models.Segment.id).where(models.Segment.case_id == case_uuid)
    ).scalar_one()
    start = v1_content.index("100,000.00")
    end = start + len("100,000.00")

    # 单传历史 version_id（无 analysis_id）→ 沿用归属解析，拒 409
    only_v1 = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={"case_id": case_id, "analysis_version_id": v1_version,
              "anchor_text": "100,000.00", "anchor_kind": "number",
              "char_start": start, "char_end": end, "source_ref": str(seg_id)},
    )
    assert only_v1.status_code == 409, only_v1.text
    assert only_v1.json()["code"] == "conflict"

    # analysis_id + 显式历史 version_id → 409
    explicit_v1 = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={"case_id": case_id, "analysis_id": aid, "analysis_version_id": v1_version,
              "anchor_text": "100,000.00", "anchor_kind": "number",
              "char_start": start, "char_end": end, "source_ref": str(seg_id)},
    )
    assert explicit_v1.status_code == 409, explicit_v1.text
    assert explicit_v1.json()["code"] == "conflict"

    # 单传当前 version_id（无 analysis_id）是有效调用，落库绑定当前版本
    v2_content = "原告主张货款 100,000.00 元。"
    s2 = v2_content.index("100,000.00")
    ok_current = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={"case_id": case_id, "analysis_version_id": v2_version,
              "anchor_text": "100,000.00", "anchor_kind": "number",
              "char_start": s2, "char_end": s2 + len("100,000.00"),
              "source_ref": str(seg_id)},
    )
    assert ok_current.status_code == 200, ok_current.text
    assert {l["analysis_version_id"] for l in ok_current.json()["links"]} == {v2_version}

    # Agent 写入（MCP 入口）绑定历史版本 → 拒绝
    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    with pytest.raises(WorkbenchError) as exc:
        tools["add_review_link"].fn(
            case_id=case_id, anchor_text="100,000.00", anchor_kind="number",
            char_start=start, char_end=end,
            analysis_id=aid, analysis_version_id=v1_version, source_ref=str(seg_id),
        )
    assert exc.value.code is ErrorCode.CONFLICT

    # 显式改历史锚点出处 / 无状态改动 / 状态改动 → 409
    for body in ({"source_ref": str(seg_id)}, {"note": "试图改动"}, {"status": "confirmed"}):
        resp = client.patch(
            f"/api/v1/cases/{case_id}/review-links/{hist_link['id']}",
            json={"case_id": case_id, "link_id": hist_link["id"],
                  "expected_revision": hist_link["revision"], **body},
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "conflict"

    # 删除历史锚点 → 409
    rem = client.post(
        f"/api/v1/cases/{case_id}/review-links/{hist_link['id']}/remove",
        json={"case_id": case_id, "link_id": hist_link["id"],
              "expected_revision": hist_link["revision"]},
    )
    assert rem.status_code == 409, rem.text
    assert rem.json()["code"] == "conflict"

    # 历史查询仍返回该锚点，且未被改动或删除
    history = client.get(f"/api/v1/cases/{case_id}/review-links",
                         params={"analysis_id": aid, "analysis_version_id": v1_version})
    assert history.status_code == 200, history.text
    assert str(hist_link["id"]) in {l["id"] for l in history.json()["links"]}
    db.expire_all()
    row = db.get(models.DocReviewLink, uuid.UUID(hist_link["id"]))
    assert row is not None
    assert row.removed_at is None
    assert row.note is None

    # 未认定范围存量（未绑定版本/摘要）不受历史只读限制，仍可清理
    legacy = client.post(
        f"/api/v1/cases/{case_id}/review-links",
        json={"case_id": case_id, "anchor_text": "主张货款",
              "anchor_kind": "legal_relation", "char_start": 0, "char_end": 4},
    )
    assert legacy.status_code == 200, legacy.text
    legacy_link = next(
        l for l in legacy.json()["links"] if l["anchor_text"] == "主张货款"
    )
    assert legacy_link["analysis_version_id"] is None
    assert legacy_link["document_sha256"] is None
    rem_legacy = client.post(
        f"/api/v1/cases/{case_id}/review-links/{legacy_link['id']}/remove",
        json={"case_id": case_id, "link_id": legacy_link["id"],
              "expected_revision": legacy_link["revision"]},
    )
    assert rem_legacy.status_code == 200, rem_legacy.text
