"""One-way isolated reading coverage ledger & P3 isolation regression tests (0012).

Two contract groups are pinned here:

* MCP ``save_analysis`` writes the analysis version and the coverage ledger in a
  single database commit (version, revision, draft and audit rows together), and
  a failure restores the consumed read trace without deleting any committed or
  historical file.
* ``record_read`` records the fragments actually returned by ``read_source`` and
  ``search_case``; a page is never invented, a single fragment is not a whole
  file, and only a complete run whose every text unit was covered counts as
  full text.
"""
from __future__ import annotations

import hashlib
import uuid

import pytest
from sqlalchemy import func, inspect, select

from legal_workbench import coverage_ledger, mcp_server, models
from legal_workbench.errors import ErrorCode, WorkbenchError

from .test_api import new_case


def _tools() -> dict:
    return {t.name: t for t in mcp_server.server._tool_manager.list_tools()}


@pytest.fixture
def mcp_tools(agent_access_open, store, monkeypatch):
    """MCP tool callables with the case fence open and storage at the test's store.

    ``mcp_server._storage()`` reads ``LWB_DATA_ROOT``, i.e. the real instance
    data root; without this the analysis file would be written outside the
    test's temporary store and never visible to the assertions.
    """
    monkeypatch.setattr(mcp_server, "_storage", lambda: store)
    return _tools()


def _seed_material(db, store, case_id: uuid.UUID, filename: str, content: bytes, *,
                   units: list[tuple[str, int | None]] | None = None,
                   run_status: str = "complete", with_parse: bool = True) -> dict:
    """TEST-ONLY synthetic material; ``units`` are (unit_key, page) pairs.

    The published bytes mix in the filename so two synthetic materials in the
    same case never share a sha256 (``uq_stored_objects_case_sha`` is
    ``(case_id, sha256)``).  One segment is created per unit when ``page`` is
    not None, using the page as its locator; a unit with ``page=None`` gets a
    segment whose locator has no page at all (the "no page number" paragraph
    case).
    """
    payload = content + b"\x00TEST-ONLY:" + filename.encode()
    intake = models.Intake(id=uuid.uuid4(), case_id=case_id, request_key=uuid.uuid4().hex,
                           source_label="TEST-ONLY", source_root="/tmp")
    db.add(intake)
    item = models.IntakeItem(id=uuid.uuid4(), case_id=case_id, intake_id=intake.id,
                             relative_source=filename, status="ready")
    db.add(item)
    sha = hashlib.sha256(payload).hexdigest()
    stored = store.write_immutable(f"cases/{case_id}/originals/{sha}/{filename}", payload)
    so = models.StoredObject(id=uuid.uuid4(), case_id=case_id, sha256=stored.sha256,
                             size=stored.size, relative_path=stored.relative_path)
    db.add(so)
    mat = models.Material(id=uuid.uuid4(), case_id=case_id, intake_item_id=item.id,
                          display_name=filename)
    db.add(mat)
    db.flush()
    fv = models.FileVersion(id=uuid.uuid4(), case_id=case_id, material_id=mat.id,
                            stored_object_id=so.id, kind="original")
    db.add(fv)
    db.flush()
    mat.original_file_version_id = fv.id

    segments: list[uuid.UUID] = []
    if with_parse:
        run = models.ParseRun(id=uuid.uuid4(), case_id=case_id, file_version_id=fv.id,
                              sequence=1, status=run_status, parser_version="test-1")
        db.add(run)
        db.flush()
        fv.active_parse_run_id = run.id
        for unit_key, page in (units or []):
            unit = models.ParseUnit(id=uuid.uuid4(), case_id=case_id, parse_run_id=run.id,
                                    unit_key=unit_key, status="extracted")
            db.add(unit)
            db.flush()
            locator = {"page": page, "unit_key": unit_key} if page is not None else {"unit_key": unit_key}
            seg = models.Segment(id=uuid.uuid4(), case_id=case_id, parse_run_id=run.id,
                                 parse_unit_id=unit.id, locator=locator,
                                 text=f"TEST-ONLY {unit_key}", normalized_text=f"TEST-ONLY {unit_key}")
            db.add(seg)
            db.flush()
            segments.append(seg.id)
    return {"material_id": mat.id, "file_version_id": fv.id, "segment_ids": segments}


def _coverage(client, case_id: str, saved: dict) -> dict:
    response = client.get(
        f"/api/v1/cases/{case_id}/analyses/{saved['analysis_id']}"
        f"/versions/{saved['version_id']}/coverage")
    assert response.status_code == 200, response.text
    return response.json()


def test_coverage_ledger_records_mcp_reads_and_enforces_p3_isolation(client, db, store, mcp_tools):
    case_id = new_case(client, "TEST-ONLY 覆盖度隔离")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)

    m1 = _seed_material(db, store, case_uuid, "合同.txt", b"contract page 1\npage 2",
                        units=[("page:1", 1), ("page:2", 2)])
    m2 = _seed_material(db, store, case_uuid, "收据.txt", b"receipt parsed never read",
                        units=[("page:1", 1), ("page:2", 2)])
    m3 = _seed_material(db, store, case_uuid, "损坏件.bin", b"unparsed", with_parse=False)
    db.commit()

    # P1: 授权后通过 MCP read_source 读 m1 第 1 页，再调 MCP save_analysis 生成底稿
    tools = mcp_tools
    tools["read_source"].fn(case_id=case_id, source_ref=str(m1["segment_ids"][0]))
    saved = tools["save_analysis"].fn(
        case_id=case_id,
        title="代理词初稿",
        content="结合合同第1页梳理借款事实。",
        statement_kind="agent_analysis",
        source_refs=[str(m1["segment_ids"][0])],
    )

    # 律师端 HTTP 读取覆盖度底稿
    cov = _coverage(client, case_id, saved)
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
    assert m2["file_version_id"] in preserved
    assert 1 in preserved[m2["file_version_id"]].pages


def test_mcp_save_analysis_is_one_commit_and_keeps_reads_on_ledger_failure(
        client, db, store, mcp_tools, monkeypatch):
    """A ledger failure must not leave a committed analysis behind."""
    case_id = new_case(client, "TEST-ONLY 单一提交")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "单一提交.txt", b"body",
                            units=[("page:1", 1), ("page:2", 2)])
    db.commit()

    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(seeded["segment_ids"][0]))

    def _boom(*args, **kwargs):
        raise RuntimeError("TEST-ONLY injected ledger failure")

    real_ledger = coverage_ledger.record_ledger_for_version
    # 建案与读取本身已留下审计；只断言本次保存没有新增
    audit_before = db.execute(select(func.count()).select_from(models.AuditEvent)).scalar_one()

    monkeypatch.setattr(coverage_ledger, "record_ledger_for_version", _boom)
    with pytest.raises(RuntimeError):
        mcp_tools["save_analysis"].fn(
            case_id=case_id, title="注入失败", content="正文",
            statement_kind="agent_analysis",
            source_refs=[str(seeded["segment_ids"][0])])

    # 分析、版本、底稿一律未提交
    assert db.execute(select(models.Analysis)).scalars().all() == []
    assert db.execute(select(models.AnalysisVersion)).scalars().all() == []
    assert db.execute(select(models.AnalysisCoverageLedger)).scalars().all() == []
    # 审计没有新增 analysis.save / coverage_ledger.record
    assert db.execute(select(func.count()).select_from(models.AuditEvent)).scalar_one() == audit_before
    new_operations = db.execute(
        select(models.AuditEvent.operation)
        .where(models.AuditEvent.operation.in_(
            ("analysis.save", "coverage_ledger.record")))
    ).scalars().all()
    assert new_operations == []
    # 本次新建的正文文件已被回收，不留孤儿
    analysis_dir = store.root / "cases" / str(case_uuid) / "analysis"
    assert not analysis_dir.exists() or list(analysis_dir.iterdir()) == []

    # 读取轨迹已恢复：重试仍然依据真实读取生成底稿
    monkeypatch.setattr(coverage_ledger, "record_ledger_for_version", real_ledger)
    saved = mcp_tools["save_analysis"].fn(
        case_id=case_id, title="重试成功", content="正文",
        statement_kind="agent_analysis",
        source_refs=[str(seeded["segment_ids"][0])])
    assert len(db.execute(select(models.Analysis)).scalars().all()) == 1
    assert len(db.execute(select(models.AnalysisVersion)).scalars().all()) == 1
    assert len(db.execute(select(models.AnalysisCoverageLedger)).scalars().all()) == 1
    cov = _coverage(client, case_id, saved)
    item = cov["items"][0]
    assert item["read_scope"] == "partial"
    assert item["pages_read"] == [1]
    assert cov["ledger_id"] is not None


def test_commit_confirmation_loss_never_deletes_a_committed_file(
        client, db, store, mcp_tools, monkeypatch):
    """提交报错：重确认已落库则按成功返回；无法确认则保留文件并报未决。"""
    from sqlalchemy.orm import Session

    case_id = new_case(client, "TEST-ONLY 提交结果未知")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "未知.txt", b"body",
                            units=[("page:1", 1), ("page:2", 2)])
    db.commit()
    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(seeded["segment_ids"][0]))

    real_commit = Session.commit

    def _commit_landed_but_confirmation_lost(self):
        real_commit(self)
        raise RuntimeError("TEST-ONLY lost commit confirmation")

    monkeypatch.setattr(Session, "commit", _commit_landed_but_confirmation_lost)
    try:
        # 独立读取能查到自己这个唯一 version_id → 按成功返回，保留本次消费
        saved = mcp_tools["save_analysis"].fn(
            case_id=case_id, title="已落库", content="已提交正文",
            statement_kind="agent_analysis", source_refs=[])
    finally:
        monkeypatch.setattr(Session, "commit", real_commit)

    db.expire_all()
    versions = db.execute(select(models.AnalysisVersion)).scalars().all()
    assert len(versions) == 1
    assert saved["version_id"] == str(versions[0].id)
    # 行已提交 → 文件必须保留，不能留下指向空文件的版本
    assert store.managed_path(versions[0].relative_path).read_bytes() == "已提交正文".encode()
    # 本次读取未被还原给下一次保存
    assert coverage_ledger.consume_reads(case_uuid) == {}

    def _commit_never_landed(self):
        raise RuntimeError("TEST-ONLY commit never landed")

    monkeypatch.setattr(Session, "commit", _commit_never_landed)
    try:
        with pytest.raises(WorkbenchError) as exc:
            mcp_tools["save_analysis"].fn(
                case_id=case_id, title="未落库", content="未提交正文",
                statement_kind="agent_analysis", source_refs=[])
        assert exc.value.code is ErrorCode.INTERNAL_ERROR
        assert exc.value.details.get("committed") == "unknown"
    finally:
        monkeypatch.setattr(Session, "commit", real_commit)

    db.expire_all()
    # 未决绝不删文件：库里仍只有已提交的那一版，但两份正文目录都在
    assert len(db.execute(select(models.AnalysisVersion)).scalars().all()) == 1
    analysis_dir = store.root / "cases" / str(case_uuid) / "analysis"
    assert len(list(analysis_dir.iterdir())) == 2
    assert store.managed_path(versions[0].relative_path).read_bytes() == "已提交正文".encode()


def test_pre_commit_failure_restores_reads_even_if_rollback_raises(
        client, db, store, mcp_tools, monkeypatch):
    """提交前失败：还原读取、清理本轮文件；rollback 再抛错也不能吞掉原始异常。"""
    from sqlalchemy.orm import Session

    case_id = new_case(client, "TEST-ONLY 提交前失败")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "提交前.txt", b"body",
                            units=[("page:1", 1), ("page:2", 2)])
    db.commit()
    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(seeded["segment_ids"][0]))

    def _ledger_raises(*args, **kwargs):
        raise RuntimeError("TEST-ONLY ledger failure")

    real_rollback = Session.rollback

    def _rollback_also_raises(self):
        real_rollback(self)
        raise RuntimeError("TEST-ONLY rollback failure")

    monkeypatch.setattr(coverage_ledger, "record_ledger_for_version", _ledger_raises)
    monkeypatch.setattr(Session, "rollback", _rollback_also_raises)
    try:
        with pytest.raises(RuntimeError) as exc:
            mcp_tools["save_analysis"].fn(
                case_id=case_id, title="提交前失败", content="正文",
                statement_kind="agent_analysis", source_refs=[])
        assert "ledger failure" in str(exc.value)
    finally:
        monkeypatch.setattr(Session, "rollback", real_rollback)

    # 读取轨迹已恢复、本轮正文文件已回收、没有任何版本落库
    restored = coverage_ledger.consume_reads(case_uuid)
    assert seeded["segment_ids"][0] in restored[seeded["file_version_id"]].segments
    assert db.execute(select(models.AnalysisVersion)).scalars().all() == []
    analysis_dir = store.root / "cases" / str(case_uuid) / "analysis"
    assert not analysis_dir.exists() or list(analysis_dir.iterdir()) == []


def test_mcp_save_analysis_failure_keeps_committed_versions_and_files(
        client, db, store, mcp_tools, monkeypatch):
    """Failure on an edit must not delete the previously committed version file."""
    case_id = new_case(client, "TEST-ONLY 历史文件保留")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "历史.txt", b"body",
                            units=[("page:1", 1), ("page:2", 2)])
    db.commit()

    first = mcp_tools["save_analysis"].fn(
        case_id=case_id, title="第一版", content="第一版正文",
        statement_kind="agent_analysis", source_refs=[str(seeded["segment_ids"][0])])
    first_version = db.get(models.AnalysisVersion, uuid.UUID(first["version_id"]))
    first_path = store.managed_path(first_version.relative_path)
    assert first_path.read_bytes() == "第一版正文".encode()

    def _boom(*args, **kwargs):
        raise RuntimeError("TEST-ONLY injected ledger failure")

    monkeypatch.setattr(coverage_ledger, "record_ledger_for_version", _boom)
    with pytest.raises(RuntimeError):
        mcp_tools["save_analysis"].fn(
            case_id=case_id, title="第二版", content="第二版正文",
            statement_kind="agent_analysis", source_refs=[str(seeded["segment_ids"][0])],
            analysis_id=first["analysis_id"], expected_revision=0)

    # 旧版本、旧文件、旧底稿都还在；修订号没有推进
    assert first_path.read_bytes() == "第一版正文".encode()
    analysis = db.get(models.Analysis, uuid.UUID(first["analysis_id"]))
    db.refresh(analysis)
    assert analysis.revision == 0
    assert analysis.current_version_id == uuid.UUID(first["version_id"])
    assert len(db.execute(select(models.AnalysisVersion)).scalars().all()) == 1
    assert len(db.execute(select(models.AnalysisCoverageLedger)).scalars().all()) == 1
    # 只有本次尝试的正文目录被清理，历史版本目录仍在
    analysis_dir = store.root / "cases" / str(case_uuid) / "analysis"
    assert sorted(p.name for p in analysis_dir.iterdir()) == [first["version_id"]]


def test_mcp_save_analysis_respects_maintenance_gate(client, db, store, mcp_tools):
    case_id = new_case(client, "TEST-ONLY 维护门禁")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "维护.txt", b"body", units=[("page:1", 1)])
    db.commit()
    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(seeded["segment_ids"][0]))

    db.execute(models.MaintenanceState.__table__.update()
               .where(models.MaintenanceState.id == 1).values(active=True))
    db.commit()
    try:
        with pytest.raises(WorkbenchError) as exc:
            mcp_tools["save_analysis"].fn(
                case_id=case_id, title="维护中", content="正文",
                statement_kind="agent_analysis", source_refs=[str(seeded["segment_ids"][0])])
        assert exc.value.code is ErrorCode.MAINTENANCE
    finally:
        db.execute(models.MaintenanceState.__table__.update()
                   .where(models.MaintenanceState.id == 1).values(active=False))
        db.commit()

    assert db.execute(select(models.AnalysisVersion)).scalars().all() == []
    preserved = coverage_ledger.consume_reads(case_uuid)
    assert seeded["file_version_id"] in preserved
    assert seeded["segment_ids"][0] in preserved[seeded["file_version_id"]].segments


def test_no_page_paragraph_records_unit_without_inventing_page(client, db, store, mcp_tools):
    case_id = new_case(client, "TEST-ONLY 无页码")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "段落.txt", b"body",
                            units=[("block:1", None), ("page:1", 1)])
    db.commit()

    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(seeded["segment_ids"][0]))
    saved = mcp_tools["save_analysis"].fn(
        case_id=case_id, title="无页码", content="正文",
        statement_kind="agent_analysis", source_refs=[str(seeded["segment_ids"][0])])

    item = _coverage(client, case_id, saved)["items"][0]
    assert item["read_scope"] == "partial"
    assert item["pages_read"] == []
    assert item["total_pages"] == 2


def test_search_case_hits_count_as_read_fragments(client, db, store, mcp_tools):
    case_id = new_case(client, "TEST-ONLY 检索已读")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "检索.txt", b"body",
                            units=[("page:1", 1), ("page:2", 2)])
    db.commit()

    mcp_tools["search_case"].fn(case_id=case_id, query="TEST-ONLY page:2", mode="literal")
    saved = mcp_tools["save_analysis"].fn(
        case_id=case_id, title="检索已读", content="正文",
        statement_kind="agent_analysis", source_refs=[])

    item = _coverage(client, case_id, saved)["items"][0]
    assert item["read_scope"] == "partial"
    assert item["pages_read"] == [2]


def test_single_fragment_is_not_whole_file_and_partial_run_is_never_full(
        client, db, store, mcp_tools):
    case_id = new_case(client, "TEST-ONLY 非全文")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    complete = _seed_material(db, store, case_uuid, "完整.txt", b"body",
                              units=[("page:1", 1), ("page:2", 2)])
    partial = _seed_material(db, store, case_uuid, "部分.txt", b"body",
                             units=[("page:1", 1)], run_status="partial")
    db.commit()

    # 完整 run：读一个片段仍只是 partial
    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(complete["segment_ids"][0]))
    # partial run：即使读遍全部片段也不能标全文
    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(partial["segment_ids"][0]))
    saved = mcp_tools["save_analysis"].fn(
        case_id=case_id, title="非全文", content="正文",
        statement_kind="agent_analysis", source_refs=[])

    cov = _coverage(client, case_id, saved)
    by_mat = {item["material_id"]: item for item in cov["items"]}
    assert by_mat[str(complete["material_id"])]["read_scope"] == "partial"
    assert by_mat[str(partial["material_id"])]["read_scope"] == "partial"
    assert cov["full_count"] == 0


def test_complete_run_with_all_text_units_read_is_full(client, db, store, mcp_tools):
    case_id = new_case(client, "TEST-ONLY 全文")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    # 同页两个单位：读两次不得虚增页码或单位数
    seeded = _seed_material(db, store, case_uuid, "同页.txt", b"body",
                            units=[("page:1", 1), ("page:1b", 1)])
    db.commit()

    for segment_id in seeded["segment_ids"]:
        mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(segment_id))
    # 重复读同一片段
    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(seeded["segment_ids"][0]))
    saved = mcp_tools["save_analysis"].fn(
        case_id=case_id, title="全文", content="正文",
        statement_kind="agent_analysis", source_refs=[])

    cov = _coverage(client, case_id, saved)
    item = cov["items"][0]
    assert item["read_scope"] == "full"
    assert item["pages_read"] == [1]
    assert item["total_pages"] == 2
    assert cov["full_count"] == 1


def test_active_parse_change_does_not_inflate_coverage(client, db, store, mcp_tools):
    case_id = new_case(client, "TEST-ONLY 活动解析变化")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "重解析.txt", b"body",
                            units=[("page:1", 1), ("page:2", 2)])
    db.commit()

    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(seeded["segment_ids"][0]))

    # 新的活动解析：同一版本上换了 run 与片段
    fv = db.get(models.FileVersion, seeded["file_version_id"])
    new_run = models.ParseRun(id=uuid.uuid4(), case_id=case_uuid,
                              file_version_id=fv.id, sequence=2, status="complete",
                              parser_version="test-2")
    db.add(new_run)
    db.flush()
    for key, page in (("page:1", 1), ("page:2", 2)):
        unit = models.ParseUnit(id=uuid.uuid4(), case_id=case_uuid, parse_run_id=new_run.id,
                                unit_key=key, status="extracted")
        db.add(unit)
        db.flush()
        db.add(models.Segment(id=uuid.uuid4(), case_id=case_uuid, parse_run_id=new_run.id,
                              parse_unit_id=unit.id, locator={"page": page},
                              text=f"new {key}", normalized_text=f"new {key}"))
    fv.active_parse_run_id = new_run.id
    db.commit()

    saved = mcp_tools["save_analysis"].fn(
        case_id=case_id, title="活动解析变化", content="正文",
        statement_kind="agent_analysis", source_refs=[])

    item = _coverage(client, case_id, saved)["items"][0]
    # 旧 run 的片段不属于当前活动解析，不能虚增为已读
    assert item["read_scope"] == "unread"
    assert item["pages_read"] == []


def test_read_working_version_is_listed_alongside_unread_baseline(client, db, store, mcp_tools):
    case_id = new_case(client, "TEST-ONLY 派生版本")
    case_uuid = uuid.UUID(case_id)
    coverage_ledger.clear_reads(case_uuid)
    seeded = _seed_material(db, store, case_uuid, "原件.txt", b"body",
                            units=[("page:1", 1), ("page:2", 2)])
    db.commit()

    # 同一材料下登记一个工作副本版本并完成解析
    working_sha = hashlib.sha256(b"working body").hexdigest()
    published = store.write_immutable(
        f"cases/{case_uuid}/versions/{uuid.uuid4()}/source.txt", b"working body")
    working_obj = models.StoredObject(id=uuid.uuid4(), case_id=case_uuid,
                                      sha256=working_sha, size=published.size,
                                      relative_path=published.relative_path)
    db.add(working_obj)
    db.flush()
    working = models.FileVersion(id=uuid.uuid4(), case_id=case_uuid,
                                 material_id=seeded["material_id"],
                                 stored_object_id=working_obj.id, kind="working",
                                 parent_version_id=seeded["file_version_id"])
    db.add(working)
    db.flush()
    working_run = models.ParseRun(id=uuid.uuid4(), case_id=case_uuid,
                                  file_version_id=working.id, sequence=1,
                                  status="complete", parser_version="test-1")
    db.add(working_run)
    db.flush()
    working.active_parse_run_id = working_run.id
    unit = models.ParseUnit(id=uuid.uuid4(), case_id=case_uuid,
                            parse_run_id=working_run.id, unit_key="page:1",
                            status="extracted")
    db.add(unit)
    db.flush()
    working_segment = models.Segment(id=uuid.uuid4(), case_id=case_uuid,
                                     parse_run_id=working_run.id, parse_unit_id=unit.id,
                                     locator={"page": 1}, text="working",
                                     normalized_text="working")
    db.add(working_segment)
    db.commit()

    mcp_tools["read_source"].fn(case_id=case_id, source_ref=str(working_segment.id))
    saved = mcp_tools["save_analysis"].fn(
        case_id=case_id, title="派生版本", content="正文",
        statement_kind="agent_analysis", source_refs=[])

    cov = _coverage(client, case_id, saved)
    items = [item for item in cov["items"] if item["material_id"] == str(seeded["material_id"])]
    assert len(items) == 2
    by_version = {item["file_version_id"]: item for item in items}
    original_item = by_version[str(seeded["file_version_id"])]
    working_item = by_version[str(working.id)]
    assert original_item["read_scope"] == "unread"
    assert working_item["read_scope"] == "full"
    assert working_item["pages_read"] == [1]
    # 同名材料靠版本身份区分：原件 vs 工作副本
    assert original_item["file_version_kind"] == "original"
    assert working_item["file_version_kind"] == "working"
