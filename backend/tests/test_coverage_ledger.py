"""One-way isolated reading coverage ledger & P3 isolation regression tests (0012)."""
from __future__ import annotations

import uuid

from sqlalchemy import inspect, select

from legal_workbench import coverage_ledger, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError

from .test_api import new_case


def test_coverage_ledger_records_mcp_reads_and_enforces_p3_isolation(client, db, store):
    case_id = new_case(client, "TEST-ONLY 覆盖度隔离")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)

    # 准备两份材料：m1 已完成解析并有一段 text，m2 未解析（parse_error）或未读
    from io import BytesIO
    import hashlib
    from legal_workbench import parsing

    def _seed_material(filename: str, content: bytes, with_parse: bool) -> dict:
        intake = models.Intake(
            id=uuid.uuid4(),
            case_id=case_uuid,
            request_key=uuid.uuid4().hex,
            source_label="TEST-ONLY",
            source_root="/tmp",
        )
        db.add(intake)
        item = models.IntakeItem(
            id=uuid.uuid4(),
            case_id=case_uuid,
            intake_id=intake.id,
            relative_source=filename,
            status="ready",
        )
        db.add(item)
        sha = hashlib.sha256(content).hexdigest()
        rel = f"cases/{case_uuid}/originals/{sha}/{filename}"
        stored = store.write_immutable(rel, content)
        so = models.StoredObject(
            id=uuid.uuid4(),
            case_id=case_uuid,
            sha256=stored.sha256,
            size=stored.size,
            relative_path=stored.relative_path,
        )
        db.add(so)
        mat = models.Material(
            id=uuid.uuid4(),
            case_id=case_uuid,
            intake_item_id=item.id,
            display_name=filename,
        )
        db.add(mat)
        db.flush()
        fv = models.FileVersion(
            id=uuid.uuid4(),
            case_id=case_uuid,
            material_id=mat.id,
            stored_object_id=so.id,
            kind="original",
        )
        db.add(fv)
        db.flush()
        mat.original_file_version_id = fv.id

        seg_id = None
        if with_parse:
            run = models.ParseRun(
                id=uuid.uuid4(),
                case_id=case_uuid,
                file_version_id=fv.id,
                sequence=1,
                status="complete",
                parser_version="test-1",
            )
            db.add(run)
            db.flush()
            fv.active_parse_run_id = run.id
            unit1 = models.ParseUnit(
                id=uuid.uuid4(),
                case_id=case_uuid,
                parse_run_id=run.id,
                unit_key="page:1",
                status="extracted",
            )
            unit2 = models.ParseUnit(
                id=uuid.uuid4(),
                case_id=case_uuid,
                parse_run_id=run.id,
                unit_key="page:2",
                status="extracted",
            )
            db.add_all([unit1, unit2])
            db.flush()
            seg1 = models.Segment(
                id=uuid.uuid4(),
                case_id=case_uuid,
                parse_run_id=run.id,
                parse_unit_id=unit1.id,
                locator={"page": 1, "unit_key": "page:1"},
                text="第1页借款金额100万元",
                normalized_text="第1页借款金额100万元",
            )
            db.add(seg1)
            seg_id = seg1.id
        return {"material_id": mat.id, "file_version_id": fv.id, "segment_id": seg_id}

    m1 = _seed_material("合同.txt", b"contract page 1\npage 2", with_parse=True)
    m2 = _seed_material("收据.txt", b"receipt parsed never read", with_parse=True)
    m3 = _seed_material("损坏件.bin", b"unparsed", with_parse=False)
    db.commit()

    # P1: 授权后通过 MCP read_source 读 m1 第 1 页，再调 MCP save_analysis 生成底稿
    from legal_workbench import agent_access

    tools = {t.name: t for t in mcp_server.server._tool_manager.list_tools()}
    orig_require = agent_access.require_case_allowed
    agent_access.require_case_allowed = lambda cid: None  # type: ignore[assignment]
    try:
        tools["read_source"].fn(case_id=case_id, source_ref=str(m1["segment_id"]))
        saved = tools["save_analysis"].fn(
            case_id=case_id,
            title="代理词初稿",
            content="结合合同第1页梳理借款事实。",
            statement_kind="agent_analysis",
            source_refs=[str(m1["segment_id"])],
        )
    finally:
        agent_access.require_case_allowed = orig_require  # type: ignore[assignment]

    # 律师端 HTTP 读取覆盖度底稿
    cov_resp = client.get(
        f"/api/v1/cases/{case_id}/analyses/{saved['analysis_id']}/versions/{saved['version_id']}/coverage"
    )
    assert cov_resp.status_code == 200, cov_resp.text
    cov = cov_resp.json()
    assert cov["partial_count"] == 1
    assert cov["unread_count"] == 1
    assert cov["parse_error_count"] == 1
    by_mat = {item["material_id"]: item for item in cov["items"]}
    assert by_mat[str(m1["material_id"])]["read_scope"] == "partial"
    assert by_mat[str(m1["material_id"])]["pages_read"] == [1]
    assert by_mat[str(m2["material_id"])]["read_scope"] == "unread"
    assert by_mat[str(m3["material_id"])]["read_scope"] == "parse_error"

    # P3 硬隔离回归：
    # 1. materials / file_versions 表绝不包含已读/未读/不采用字段
    inspector = inspect(db.bind)
    mat_cols = {c["name"] for c in inspector.get_columns("materials")}
    fv_cols = {c["name"] for c in inspector.get_columns("file_versions")}
    forbidden_cols = {"read_scope", "pages_read", "discard_reason", "triage_status", "is_read"}
    assert mat_cols.isdisjoint(forbidden_cols)
    assert fv_cols.isdisjoint(forbidden_cols)

    # 2. HTTP list_materials 返回项不包含任何覆盖度/取舍字段
    http_mats = client.get(f"/api/v1/cases/{case_id}/materials").json()["items"]
    assert len(http_mats) == 3
    for row in http_mats:
        assert set(row.keys()).isdisjoint(forbidden_cols)

    # 3. MCP server 绝不暴露任何覆盖度查询工具
    assert not any("coverage" in name for name in tools)

    # 4. 维护门禁阻止写入覆盖度底稿，且不丢失已记录的内存阅读轨迹
    coverage_ledger.record_read(case_uuid, m2["file_version_id"], page=1)
    db.execute(
        models.MaintenanceState.__table__.update().where(models.MaintenanceState.id == 1).values(active=True)
    )
    db.commit()
    try:
        try:
            coverage_ledger.record_ledger_for_version(
                db, case_id=case_uuid, analysis_version_id=uuid.UUID(saved["version_id"])
            )
            raise AssertionError("维护状态下不得写入覆盖度底稿")
        except WorkbenchError as exc:
            assert exc.code is ErrorCode.MAINTENANCE, exc.code
    finally:
        db.rollback()
        db.execute(
            models.MaintenanceState.__table__.update().where(models.MaintenanceState.id == 1).values(active=False)
        )
        db.commit()
    preserved = coverage_ledger.consume_reads(case_uuid)
    assert m2["file_version_id"] in preserved and 1 in preserved[m2["file_version_id"]]
