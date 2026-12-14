"""T06: classification, display names, working copies, registered versions."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from legal_workbench import materials, models
from legal_workbench.errors import ErrorCode, WorkbenchError
from legal_workbench.storage import Storage

from . import factories


@pytest.fixture
def store(tmp_path) -> Storage:
    return Storage(root=tmp_path / "data")


@pytest.fixture
def built(db, store):
    return factories.build_material_with_storage(db, store, content=b"TEST-ONLY original bytes",
                                                 name="合同原件.txt")


def test_classification_does_not_touch_original(db, store, built):
    before = db.get(models.Material, built["material_id"])
    original_path = before.original_file_version_id
    object_before = db.get(models.StoredObject, built["stored_object_id"])
    path_before = object_before.relative_path
    revision = materials.update_classification(
        db, case_id=built["case_id"], material_id=built["material_id"],
        category="合同", expected_revision=0,
    )
    assert revision == 1
    after = db.get(models.Material, built["material_id"])
    assert after.category == "合同" and after.original_file_version_id == original_path
    object_after = db.get(models.StoredObject, built["stored_object_id"])
    assert object_after.relative_path == path_before
    assert store.managed_path(path_before).read_bytes() == b"TEST-ONLY original bytes"


def test_blank_category_becomes_default(db, store, built):
    materials.update_classification(db, case_id=built["case_id"], material_id=built["material_id"],
                                    category="   ", expected_revision=0)
    assert db.get(models.Material, built["material_id"]).category == "待分类"


def test_stale_revision_conflicts(db, store, built):
    materials.update_classification(db, case_id=built["case_id"], material_id=built["material_id"],
                                    category="合同", expected_revision=0)
    with pytest.raises(WorkbenchError) as exc:
        materials.update_classification(db, case_id=built["case_id"],
                                        material_id=built["material_id"],
                                        category="证据", expected_revision=0)
    assert exc.value.code == ErrorCode.CONFLICT


def test_display_name_is_sanitized(db, store, built):
    revision = materials.update_display_name(
        db, case_id=built["case_id"], material_id=built["material_id"],
        display_name="../../新名字.docx", expected_revision=0,
    )
    assert revision == 1
    assert db.get(models.Material, built["material_id"]).display_name == "新名字.docx"


def test_working_copy_is_editable_without_touching_history(db, store, built):
    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="编辑稿.txt",
    )
    working_path = store.managed_path(relative)
    original_path = store.managed_path(built["relative_path"])
    assert working_path.read_bytes() == original_path.read_bytes()
    working_path.write_bytes(b"externally edited bytes")
    assert original_path.read_bytes() == b"TEST-ONLY original bytes"
    version = db.get(models.FileVersion, built["file_version_id"])
    stored = db.get(models.StoredObject, version.stored_object_id)
    assert store.managed_path(stored.relative_path).read_bytes() == b"TEST-ONLY original bytes"


def test_register_version_snapshots_current_bytes(db, store, built):
    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="编辑稿.txt",
    )
    working_path = store.managed_path(relative)
    working_path.write_bytes(b"first edit")
    version_id, job_id = materials.register_file_version(
        db, store, case_id=built["case_id"], working_copy_id=working_id, expected_revision=0,
    )
    version = db.get(models.FileVersion, version_id)
    stored = db.get(models.StoredObject, version.stored_object_id)
    assert version.kind == "working" and version.parent_version_id == built["file_version_id"]
    assert store.managed_path(stored.relative_path).read_bytes() == b"first edit"
    assert db.get(models.WorkingCopy, working_id).revision == 1
    job = db.get(models.Job, job_id)
    run = db.get(models.ParseRun, job.target_id)
    assert job.kind == "parse" and job.status == "queued"
    assert run.file_version_id == version_id and run.sequence == 0
    working_path.write_bytes(b"second edit not registered")
    assert store.managed_path(stored.relative_path).read_bytes() == b"first edit"
    with pytest.raises(WorkbenchError) as exc:
        materials.register_file_version(
            db, store, case_id=built["case_id"], working_copy_id=working_id, expected_revision=0,
        )
    assert exc.value.code == ErrorCode.CONFLICT
    second_version, _ = materials.register_file_version(
        db, store, case_id=built["case_id"], working_copy_id=working_id, expected_revision=1,
    )
    second = db.get(models.FileVersion, second_version)
    assert second.parent_version_id == version_id


def test_second_version_on_same_copy_chains_from_it(db, store, built):
    """Sequential registrations on one copy chain; the copy's base advances."""
    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="编辑稿.txt",
    )
    store.managed_path(relative).write_bytes(b"first edit")
    first_id, _ = materials.register_file_version(
        db, store, case_id=built["case_id"], working_copy_id=working_id, expected_revision=0,
    )
    store.managed_path(relative).write_bytes(b"second edit")
    second_id, _ = materials.register_file_version(
        db, store, case_id=built["case_id"], working_copy_id=working_id, expected_revision=1,
    )
    first = db.get(models.FileVersion, first_id)
    second = db.get(models.FileVersion, second_id)
    copy = db.get(models.WorkingCopy, working_id)
    assert first.parent_version_id == built["file_version_id"]
    assert second.parent_version_id == first_id
    assert copy.base_version_id == second_id


def test_independent_copies_do_not_take_the_material_latest_as_parent(db, store, built):
    """A/B are independent copies: B's parent is B's own base, not A's version."""
    first_copy, first_relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="甲.txt",
    )
    second_copy, second_relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="乙.txt",
    )
    store.managed_path(first_relative).write_bytes(b"TEST-ONLY A edit")
    store.managed_path(second_relative).write_bytes(b"TEST-ONLY B edit")

    first_version, _ = materials.register_file_version(
        db, store, case_id=built["case_id"], working_copy_id=first_copy, expected_revision=0,
    )
    second_version, _ = materials.register_file_version(
        db, store, case_id=built["case_id"], working_copy_id=second_copy, expected_revision=0,
    )

    first = db.get(models.FileVersion, first_version)
    second = db.get(models.FileVersion, second_version)
    first_row = db.get(models.WorkingCopy, first_copy)
    second_row = db.get(models.WorkingCopy, second_copy)
    assert first.parent_version_id == built["file_version_id"]
    assert second.parent_version_id == built["file_version_id"], \
        "独立副本乙不应以甲的新版本作为父版本"
    assert first_row.base_version_id == first_version
    assert second_row.base_version_id == second_version


def test_register_commit_landed_but_confirmation_lost_keeps_the_file(db, store, built, monkeypatch):
    """A commit that landed but raised must return success and keep the bytes."""
    from sqlalchemy.orm import Session

    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="提交已落库.txt",
    )
    store.managed_path(relative).write_bytes(b"TEST-ONLY committed edit")
    real_commit = Session.commit

    def commit_then_raise(self):
        real_commit(self)
        raise RuntimeError("TEST-ONLY lost commit confirmation")

    monkeypatch.setattr(Session, "commit", commit_then_raise)
    try:
        version_id, job_id = materials.register_file_version(
            db, store, case_id=built["case_id"], working_copy_id=working_id,
            expected_revision=0,
        )
    finally:
        monkeypatch.setattr(Session, "commit", real_commit)

    db.expire_all()
    version = db.get(models.FileVersion, version_id)
    assert version is not None and version.kind == "working"
    stored = db.get(models.StoredObject, version.stored_object_id)
    assert store.managed_path(stored.relative_path).read_bytes() == b"TEST-ONLY committed edit"
    assert db.get(models.Job, job_id) is not None


def test_register_version_flush_failure_leaves_no_orphan_and_original_usable(
        db, store, built, monkeypatch):
    """A real flush failure after publishing must not leave the new file behind."""
    from sqlalchemy.orm import Session

    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="flush失败.txt",
    )
    store.managed_path(relative).write_bytes(b"TEST-ONLY flush failure edit")

    original_version = db.get(models.FileVersion, built["file_version_id"])
    original_stored = db.get(models.StoredObject, original_version.stored_object_id)
    original_bytes = store.managed_path(original_stored.relative_path).read_bytes()

    real_flush = Session.flush
    state = {"armed": True}

    def fail_on_version_flush(self, *args, **kwargs):
        if state["armed"]:
            for obj in self.new:
                if isinstance(obj, models.FileVersion):
                    state["armed"] = False
                    raise RuntimeError("TEST-ONLY register flush failure")
        return real_flush(self, *args, **kwargs)

    monkeypatch.setattr(Session, "flush", fail_on_version_flush)
    try:
        with pytest.raises(RuntimeError, match="TEST-ONLY register flush failure"):
            materials.register_file_version(
                db, store, case_id=built["case_id"], working_copy_id=working_id,
                expected_revision=0,
            )
    finally:
        monkeypatch.setattr(Session, "flush", real_flush)

    db.expire_all()
    assert db.get(models.WorkingCopy, working_id).revision == 0
    assert db.execute(select(models.FileVersion)
                      .where(models.FileVersion.kind == "working")).scalars().all() == []

    # 本轮发布的新文件已被清理（失败的版本目录即使为空，也不能再有文件）。
    versions_dir = store.root / "cases" / str(built["case_id"]) / "versions"
    new_files = [path for path in versions_dir.rglob("*") if path.is_file()] \
        if versions_dir.exists() else []
    assert new_files == [], new_files

    # 原版本仍然可用：对象校验通过，字节未变，版本列表仍只有原件。
    original = db.get(models.FileVersion, built["file_version_id"])
    assert original is not None
    stored = db.get(models.StoredObject, original.stored_object_id)
    assert store.verify(stored.relative_path, stored.sha256, stored.size)
    assert store.managed_path(stored.relative_path).read_bytes() == original_bytes
    listed = materials.list_file_versions(
        db, case_id=built["case_id"], material_id=built["material_id"])
    assert [item.file_version_id for item in listed] == [built["file_version_id"]]


def test_register_commit_unknown_keeps_the_file_and_reports(db, store, built, monkeypatch):
    """An unconfirmed commit is never treated as permission to delete the file."""
    from sqlalchemy.orm import Session

    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="提交未决.txt",
    )
    store.managed_path(relative).write_bytes(b"TEST-ONLY undecided edit")
    real_commit = Session.commit

    def commit_never_landed(self):
        raise RuntimeError("TEST-ONLY commit never landed")

    monkeypatch.setattr(Session, "commit", commit_never_landed)
    try:
        with pytest.raises(WorkbenchError) as exc:
            materials.register_file_version(
                db, store, case_id=built["case_id"], working_copy_id=working_id,
                expected_revision=0,
            )
    finally:
        monkeypatch.setattr(Session, "commit", real_commit)

    assert exc.value.code is ErrorCode.INTERNAL_ERROR
    assert exc.value.details["committed"] == "unknown"

    db.expire_all()
    assert db.get(models.WorkingCopy, working_id).revision == 0
    assert db.execute(select(models.FileVersion)
                      .where(models.FileVersion.kind == "working")).scalars().all() == []
    # 未决保留：本轮发布的版本文件仍在，不能被当成可安全删除的孤儿。
    version_dir = store.root / "cases" / str(built["case_id"]) / "versions"
    files = [path for path in version_dir.rglob("*") if path.is_file()]
    assert len(files) == 1, files
    assert files[0].read_bytes() == b"TEST-ONLY undecided edit"


def test_cross_case_file_version_rejected(db, store, built):
    other_case = factories.create_case(db, "另一案件")
    with pytest.raises(WorkbenchError) as exc:
        materials.create_working_copy(db, store, case_id=other_case,
                                      file_version_id=built["file_version_id"],
                                      display_name="x.txt")
    assert exc.value.code == ErrorCode.CASE_MISMATCH


def test_missing_working_file_rejected(db, store, built):
    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="编辑稿.txt",
    )
    store.managed_path(relative).unlink()
    with pytest.raises(WorkbenchError) as exc:
        materials.register_file_version(db, store, case_id=built["case_id"],
                                        working_copy_id=working_id, expected_revision=0)
    assert exc.value.code == ErrorCode.INVALID_PATH


def test_symlinked_working_file_rejected(db, store, built, tmp_path):
    working_id, relative = materials.create_working_copy(
        db, store, case_id=built["case_id"], file_version_id=built["file_version_id"],
        display_name="编辑稿.txt",
    )
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    path = store.managed_path(relative)
    path.unlink()
    factories.symlink_or_skip(path, outside)
    with pytest.raises(WorkbenchError) as exc:
        materials.register_file_version(db, store, case_id=built["case_id"],
                                        working_copy_id=working_id, expected_revision=0)
    assert exc.value.code == ErrorCode.INVALID_PATH


def test_list_materials_filters_and_pagination(db, store, built):
    second = factories.build_material_with_storage(db, store, case_id=built["case_id"],
                                                   content=b"second", name="第二份.txt")
    materials.update_classification(db, case_id=built["case_id"], material_id=second["material_id"],
                                    category="证据", expected_revision=0)
    page, total, _case_total, _cats = materials.list_materials(
        db, case_id=built["case_id"], limit=1, offset=0)
    assert total == 2 and len(page) == 1 and page[0].coverage.pending == 1
    filtered, filtered_total, _ct, _cs = materials.list_materials(
        db, case_id=built["case_id"], category="证据")
    assert filtered_total == 1 and filtered[0].material_id == second["material_id"]
    assert filtered[0].source_label == "TEST-ONLY"
    assert filtered[0].relative_source == "虚构/第二份.txt"
    none, none_total, _ct2, _cs2 = materials.list_materials(
        db, case_id=built["case_id"], category="不存在")
    assert none_total == 0 and none == []
    with pytest.raises(WorkbenchError):
        materials.list_materials(db, case_id=uuid.uuid4())


def test_numbered_material_names_sort_naturally(db, store):
    """TEST-ONLY: inside one import batch, numbered names paginate in numeric order.

    Rows of a single batch share created_at, so the tiebreaker decides the whole
    list.  Pure lexical order would put 材料10 before 材料2 and bury 材料101 far
    from 材料100.
    """
    case = factories.create_case(db)
    stamp = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
    for number in (1, 2, 9, 10, 11, 99, 100, 101, 120):
        built = factories.build_material_with_storage(
            db, store, content=f"TEST-ONLY {number}".encode(), name=f"材料{number}.txt",
            case_id=case)
        db.get(models.Material, built["material_id"]).created_at = stamp
    db.commit()

    names = [m.display_name for m in materials.list_materials(
        db, case_id=case, limit=100)[0]]
    assert names == [f"材料{n}.txt" for n in (1, 2, 9, 10, 11, 99, 100, 101, 120)], names


def test_list_and_diff_file_versions_same_case_and_cross_case_rejected(db, client, tmp_path):
    """P2-H7 / TP-2.3B: list versions & diff segments within case; reject cross-case version."""
    from legal_workbench.errors import ErrorCode, WorkbenchError
    from legal_workbench.storage import Storage
    from .graph_factories import build_segment

    store = Storage(root=tmp_path / "data")
    c1 = factories.create_case(db)
    c2 = factories.create_case(db)
    db.commit()

    t1 = "第一条 借款本金 100 万元。\n第二条 利息按年利率 6% 计算。"
    t2 = "第一条 借款本金 100 万元。\n第二条 利息按年利率 12% 计算。\n第三条 违约金。"
    b1 = factories.build_material_with_storage(db, store, case_id=c1, name="合同初稿.txt", content=t1.encode("utf-8"))
    b2 = factories.build_material_with_storage(db, store, case_id=c1, name="合同回传稿.txt", content=t2.encode("utf-8"))
    other = factories.build_material_with_storage(db, store, case_id=c2, name="他案合同.txt", content=b"other")
    build_segment(db, case_id=c1, material_id=b1["material_id"], file_version_id=b1["file_version_id"], text=t1)
    build_segment(db, case_id=c1, material_id=b2["material_id"], file_version_id=b2["file_version_id"], text=t2)
    build_segment(db, case_id=c2, material_id=other["material_id"], file_version_id=other["file_version_id"], text="他案内容")
    db.commit()

    listed = client.get(f"/api/v1/cases/{c1}/file-versions")
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 2

    diff_res = client.get(
        f"/api/v1/cases/{c1}/materials/diff",
        params={"left_version_id": str(b1["file_version_id"]),
                "right_version_id": str(b2["file_version_id"])},
    )
    assert diff_res.status_code == 200, diff_res.text
    payload = diff_res.json()
    assert payload["summary"]["changed_blocks"] >= 1
    assert payload["summary"]["added_lines"] >= 1
    assert payload["left"]["material_name"] == "合同初稿.txt"
    assert payload["right"]["material_name"] == "合同回传稿.txt"

    # 跨案版本对比必须拒绝（CASE_MISMATCH 统一映射为 404 不泄露他案资源存在性）
    cross = client.get(
        f"/api/v1/cases/{c1}/materials/diff",
        params={"left_version_id": str(b1["file_version_id"]),
                "right_version_id": str(other["file_version_id"])},
    )
    assert cross.status_code == 404
    assert cross.json()["code"] == ErrorCode.CASE_MISMATCH.value
    try:
        materials.diff_file_versions(
            db, case_id=c1,
            left_version_id=b1["file_version_id"],
            right_version_id=other["file_version_id"],
        )
    except WorkbenchError as exc:
        assert exc.code is ErrorCode.CASE_MISMATCH
    else:
        raise AssertionError("expected CASE_MISMATCH")
