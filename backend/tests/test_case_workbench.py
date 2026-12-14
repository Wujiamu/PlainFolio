"""The dashboard and annotation review use real PostgreSQL and fixed source versions."""
from datetime import datetime, timezone
from io import BytesIO
from uuid import UUID, uuid4

from PIL import Image
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from legal_workbench import cases as cases_service
from legal_workbench import models, progress, source_notes
from legal_workbench.app import app
from legal_workbench.schemas import (AddNodeInput, AnnotationBBox, CreateAnnotationInput, NodeChanges,
                                     SetActiveStageInput, UpdateNodeInput)

from .factories import build_material_with_storage
from .test_api import new_case


def test_dashboard_orders_across_pages_and_only_counts_open_deadlines(client):
    first = new_case(client, "TEST-ONLY A")
    second = new_case(client, "TEST-ONLY B")
    third = new_case(client, "TEST-ONLY C")
    url = f"/api/v1/cases/{first}/schedule"
    schedule = {
        "case_id": first, "expected_revision": 0, "stage": "庭审准备", "next_action": "核对原件",
        "deadlines": [
            {"title": "已完成", "due": "2026-11-05", "kind": "external", "completed": True},
            {"title": "内部计划", "due": "2026-11-26", "kind": "internal"},
            {"title": "提交证据", "due": "2026-11-24", "kind": "external"},
        ],
    }
    saved = client.patch(url, json=schedule)
    assert saved.status_code == 200, saved.text
    assert saved.json()["stage"] == "庭审准备"
    assert saved.json()["revision"] == 1
    assert client.patch(url, json=schedule).status_code == 409
    assert client.patch(url, json={**schedule, "case_id": third}).json()["code"] == "case_mismatch"
    saved = client.patch(f"/api/v1/cases/{second}/schedule", json={
        "case_id": second, "expected_revision": 0, "deadlines": [
            {"title": "收到法院通知", "due": "2026-11-25", "kind": "external"}]})
    assert saved.status_code == 200
    assert client.get("/api/v1/dashboard?limit=1").json()["items"][0]["case_id"] == first
    assert client.get("/api/v1/dashboard?offset=1&limit=1").json()["items"][0]["case_id"] == second
    schedule["expected_revision"] = 1
    schedule["deadlines"][2]["completed"] = True
    assert client.patch(url, json=schedule).status_code == 200
    assert [item["case_id"] for item in client.get("/api/v1/dashboard").json()["items"]] == [
        second, first, third]
    assert client.get(f"/api/v1/cases/{third}").json()["deadlines"] == []


def test_overview_shows_all_active_stages_and_nested_work(client, db):
    """审查末节：首页并行程序——两个程序各有进行中阶段全部展示，嵌套未完成工作计入。"""
    case_id = new_case(client, "TEST-ONLY 并行程序")
    case_uuid = UUID(case_id)
    snap = progress.get_progress(db, case_uuid)
    pretrial = next(n for n in snap.nodes if n.title == "庭前程序")
    progress.set_active_stage(db, SetActiveStageInput(
        case_id=case_uuid, stage_id=pretrial.id, expected_revision=pretrial.revision),
        actor="human", entry="local-web")
    # 第二个并行程序「二审」＋进行中阶段
    p2 = progress.add_node(db, AddNodeInput(
        case_id=case_uuid, parent_id=None, kind="program", title="二审"),
        actor="human", entry="local-web")
    second_program = next(n for n in p2.nodes if n.title == "二审")
    s2 = progress.add_node(db, AddNodeInput(
        case_id=case_uuid, parent_id=second_program.id, kind="stage", title="二审审理"),
        actor="human", entry="local-web")
    second_stage = next(n for n in s2.nodes if n.title == "二审审理")
    progress.set_active_stage(db, SetActiveStageInput(
        case_id=case_uuid, stage_id=second_stage.id, expected_revision=second_stage.revision),
        actor="human", entry="local-web")
    # 嵌套工作：庭前程序 → 事件 → 工作；以及直接子工作
    ev = progress.add_node(db, AddNodeInput(
        case_id=case_uuid, parent_id=pretrial.id, kind="event", title="证据交换"),
        actor="human", entry="local-web")
    event = next(n for n in ev.nodes if n.title == "证据交换")
    progress.add_node(db, AddNodeInput(
        case_id=case_uuid, parent_id=event.id, kind="work", title="补充证据"),
        actor="human", entry="local-web")
    progress.add_node(db, AddNodeInput(
        case_id=case_uuid, parent_id=pretrial.id, kind="work", title="质证意见"),
        actor="human", entry="local-web")
    progress.add_node(db, AddNodeInput(
        case_id=case_uuid, parent_id=pretrial.id, kind="work", title="开庭准备"),
        actor="human", entry="local-web")
    # 已完成工作不计入未完成
    w = progress.add_node(db, AddNodeInput(
        case_id=case_uuid, parent_id=second_stage.id, kind="work", title="已办结"),
        actor="human", entry="local-web")
    done = next(n for n in w.nodes if n.title == "已办结")
    progress.update_node(db, UpdateNodeInput(
        case_id=case_uuid, node_id=done.id, expected_revision=done.revision,
        changes=NodeChanges(state="done")), actor="human", entry="local-web")
    overview = client.get(f"/api/v1/cases/{case_id}").json()
    assert set(overview["active_stages"]) == {"庭前程序", "二审审理"}
    assert overview["active_stage"] in {"庭前程序", "二审审理"}
    # 顺序：同级按 position 正序（质证意见→开庭准备），嵌套工作（证据交换下的补充证据）就地展开。
    assert overview["pending_work"] == ["补充证据", "质证意见", "开庭准备"]


def test_fixed_pdf_page_and_scoped_review(client, db):
    original = BytesIO()
    red = Image.new("RGB", (200, 240), "red")
    red.save(original, "PDF", save_all=True, append_images=[Image.new("RGB", (200, 240), "blue")])
    built = build_material_with_storage(db, app.state.storage, content=original.getvalue(), name="TEST-ONLY.pdf")
    case_id, version_id = built["case_id"], built["file_version_id"]
    other = new_case(client, "TEST-ONLY unrelated")
    path = f"/api/v1/cases/{case_id}/file-versions/{version_id}/page-preview"
    page = client.get(path, params={"page": 2})
    assert page.status_code == 200
    with Image.open(BytesIO(page.content)) as rendered:
        assert rendered.getpixel((40, 40))[2] > 240
    assert client.get(path, params={"page": 3}).status_code == 404
    assert client.get(path.replace(str(case_id), other), params={"page": 2}).status_code == 404

    base = f"/api/v1/cases/{case_id}/annotations"
    note = {"case_id": str(case_id), "file_version_id": str(version_id), "page": 2,
            "body": "TEST-ONLY exact original text", "kind": "transcription"}
    invalid = client.post(base, json={**note, "page": 3})
    assert invalid.json()["code"] == "invalid_input"
    human = client.post(base, json={**note, "kind": "interpretation"}).json()
    assert human["author"] == "human"
    agent = source_notes.create_annotation(db, CreateAnnotationInput.model_validate(note),
                                           author="agent", storage=app.state.storage)
    listed = client.get(base, params={"query": "exact original"}).json()
    assert listed["total"] == 2
    assert [item for item in listed["items"] if item["author"] == "agent"][0]["reviewed_text"] is None
    review_path = f"{base}/{agent.annotation_id}/review"
    body = {"case_id": str(case_id), "annotation_id": str(agent.annotation_id),
            "reviewed_text": "TEST-ONLY matched original page"}
    conflict = client.post(review_path.replace(str(case_id), other),
                           json={**body, "case_id": other})
    assert conflict.json()["code"] == "case_mismatch"
    reviewed = client.post(review_path, json=body)
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["page"] == 2 and reviewed.json()["revision"] == 1
    assert reviewed.json()["body"] == note["body"]
    assert client.get(base, params={"query": "matched original"}).json()["total"] == 1
    assert client.post(review_path, json={**body, "reviewed_text": "do not overwrite"}).status_code == 409
    stored = db.scalar(select(models.Annotation).where(models.Annotation.id == UUID(reviewed.json()["annotation_id"])))
    assert stored.reviewed_text == body["reviewed_text"]


def test_acquisition_is_per_material_and_readable_from_a_fixed_source(client, db):
    from legal_workbench import search
    from legal_workbench.db import get_engine
    from legal_workbench.schemas import SearchMode
    from legal_workbench.worker import run_worker
    from .test_api import upload

    case_id = new_case(client)
    assert upload(client, case_id, [("TEST-ONLY.txt", b"TEST-ONLY transfer receipt")]).status_code == 200
    run_worker(get_engine(), app.state.storage, once=True)
    materials = f"/api/v1/cases/{case_id}/materials"
    item = client.get(materials).json()["items"][0]
    assert item["acquisition"] is None
    body = {"case_id": case_id, "material_id": item["material_id"],
            "acquisition": "纸件扫描", "expected_revision": item["revision"]}
    path = f"{materials}/{item['material_id']}/acquisition"
    assert client.patch(path, json=body).status_code == 200
    assert client.patch(path, json=body).status_code == 409
    result = search.search_case(db, case_id=UUID(case_id), query="transfer", mode=SearchMode.LITERAL)
    ref = result.hits[0].source.source_ref
    source = client.get(f"/api/v1/cases/{case_id}/sources/{ref}").json()
    assert source["acquisition"] == "纸件扫描"
    assert source["source_label"] == "TEST-ONLY"


def test_preview_uses_indexed_image_frame(client, db):
    original = BytesIO()
    Image.new("RGB", (20, 20), "red").save(
        original, "TIFF", save_all=True, append_images=[Image.new("RGB", (20, 20), "blue")])
    built = build_material_with_storage(db, app.state.storage, content=original.getvalue(), name="TEST-ONLY.tiff")
    route = f"/api/v1/cases/{built['case_id']}/file-versions/{built['file_version_id']}/preview"
    response = client.get(route, params={"frame": 1})
    assert response.status_code == 200
    with Image.open(BytesIO(response.content)) as rendered:
        assert rendered.getpixel((10, 10)) == (0, 0, 255)


def test_dashboard_deadlines_cover_all_open_cases_beyond_the_dashboard_page(client, db):
    """首页时间轴：全部在办案件（含第 2 页），排除归档，字段与案件概览一致。"""
    # 52 个批量案件排在 /dashboard 一页（limit=50）之外，目标案件是第 53 个。
    for index in range(52):
        db.add(models.Case(
            id=uuid4(), title=f"TEST-ONLY 批量 {index:02d}",
            deadlines=[{"title": f"批量事项 {index:02d}", "due": "2026-12-01",
                        "kind": "internal", "completed": False}]))
    archived = models.Case(
        id=uuid4(), title="TEST-ONLY 已归档", archived_at=datetime.now(timezone.utc),
        deadlines=[{"title": "归档后不应出现", "due": "2026-11-20",
                    "kind": "external", "completed": False}])
    db.add(archived)
    db.commit()

    late = new_case(client, "TEST-ONLY 后页案件")
    scheduled = client.patch(f"/api/v1/cases/{late}/schedule", json={
        "case_id": late, "expected_revision": 0, "deadlines": [
            {"title": "二审开庭", "due": "2027-03-01", "kind": "external"},
        ]})
    assert scheduled.status_code == 200, scheduled.text
    same_day = new_case(client, "TEST-ONLY 同日案件")
    assert client.patch(f"/api/v1/cases/{same_day}/schedule", json={
        "case_id": same_day, "expected_revision": 0, "deadlines": [
            {"title": "提交答辩状", "due": "2026-11-01", "kind": "external"},
            {"title": "内部复核", "due": "2026-11-01", "kind": "internal"},
            {"title": "已完成的送达", "due": "2026-11-02", "kind": "external", "completed": True},
        ]}).status_code == 200

    # 前提：后页案件确实不在 /dashboard 第一页，只在第二页。
    first_page = client.get("/api/v1/dashboard", params={"limit": 50}).json()
    assert late not in {item["case_id"] for item in first_page["items"]}
    second_page = client.get("/api/v1/dashboard", params={"offset": 50, "limit": 50}).json()
    assert late in {item["case_id"] for item in second_page["items"]}

    response = client.get("/api/v1/dashboard/deadlines")
    assert response.status_code == 200, response.text
    payload = response.json()
    # 52 批量 + 后页 + 同日 = 54 个未归档案件；归档案件不计数。
    assert payload["case_total"] == 54
    items = payload["items"]
    assert len(items) == 52 + 1 + 3
    assert payload["as_of"] == cases_service.shanghai_today().isoformat()
    dues = [item["due"] for item in items]
    assert dues == sorted(dues)
    # 第 2 页案件的期限没有被 50 条分页截断。
    assert {"case_id": late, "case_title": "TEST-ONLY 后页案件", "title": "二审开庭",
            "due": "2027-03-01", "kind": "external", "completed": False} in items
    # 归档案件不出现。
    assert all(item["case_id"] != str(archived.id) for item in items)
    assert "归档后不应出现" not in {item["title"] for item in items}
    # 同日堆叠：日期相同按案件标题 → 事项标题稳定排序；完成状态照实返回。
    same_day_items = [item for item in items if item["case_id"] == same_day]
    assert [item["title"] for item in same_day_items] == ["内部复核", "提交答辩状", "已完成的送达"]
    assert [item["kind"] for item in same_day_items] == ["internal", "external", "external"]
    assert [item["completed"] for item in same_day_items] == [False, False, True]
    # 验收条件 1：时间轴条目与案件概览页的期限逐项一致（标题、日期、类别、完成）。
    # 时间轴同日按标题排序，概览保留录入顺序，因此比对内容集合而不是顺序。
    overview = client.get(f"/api/v1/cases/{same_day}").json()
    timeline_view = sorted((item["title"], item["due"], item["kind"], item["completed"])
                           for item in same_day_items)
    overview_view = sorted((entry["title"], entry["due"], entry["kind"], entry["completed"])
                           for entry in overview["deadlines"])
    assert timeline_view == overview_view


def test_dashboard_deadlines_skips_malformed_jsonb_and_empty_database(client, db):
    """存量 JSONB 的坏条目被跳过，不拖垮首页；无期限时返回空列表。"""
    assert client.get("/api/v1/dashboard/deadlines").json() == {
        "items": [], "as_of": cases_service.shanghai_today().isoformat(), "case_total": 0}
    db.add(models.Case(id=uuid4(), title="TEST-ONLY 脏数据", deadlines=[
        {"title": "缺日期", "kind": "external"},
        {"title": "类别非法", "due": "2026-12-06", "kind": "court"},
        {"title": "合法条目", "due": "2026-12-05", "kind": "external"},
    ]))
    db.commit()
    payload = client.get("/api/v1/dashboard/deadlines").json()
    assert payload["case_total"] == 1
    assert [(item["title"], item["due"]) for item in payload["items"]] == [
        ("合法条目", "2026-12-05")]


def test_update_schedule_records_case_schedule_audit_event(client, db):
    created = client.post("/api/v1/cases", json={"title": "TEST-ONLY 调度审计案"}).json()
    case_id = created["case_id"]
    ov = client.get(f"/api/v1/cases/{case_id}").json()
    res = client.patch(
        f"/api/v1/cases/{case_id}/schedule",
        json={
            "case_id": case_id,
            "expected_revision": ov["revision"],
            "stage": "一审审理",
            "next_action": "准备开庭",
            "deadlines": [{"title": "一审开庭", "due": "2026-12-20", "kind": "external", "completed": False}],
        },
    )
    assert res.status_code == 200, res.text
    ops = [
        row.operation
        for row in db.query(models.AuditEvent).filter(models.AuditEvent.case_id == case_id).all()
    ]
    assert "case.schedule" in ops


def test_annotation_bbox_validation_and_boxed_excerpt_png_export(client, db, store):
    from io import BytesIO
    from PIL import Image
    from .factories import build_material_with_storage

    buf = BytesIO()
    Image.new("RGB", (60, 40), (255, 255, 255)).save(buf, format="PNG")
    built = build_material_with_storage(db, store, content=buf.getvalue(), name="TEST-ONLY 收据.png")
    case_id = str(built["case_id"])
    fv_id = str(built["file_version_id"])

    # 越界 bbox 必须被 Pydantic 拒绝 (422)
    bad = client.post(
        f"/api/v1/cases/{case_id}/annotations",
        json={
            "case_id": case_id,
            "file_version_id": fv_id,
            "kind": "transcription",
            "body": "越界框选",
            "bbox": {"x": 0.8, "y": 0.2, "w": 0.5, "h": 0.3},
        },
    )
    assert bad.status_code == 422

    # 合法归一化 bbox 保存并在列表返回
    good = client.post(
        f"/api/v1/cases/{case_id}/annotations",
        json={
            "case_id": case_id,
            "file_version_id": fv_id,
            "kind": "transcription",
            "body": "印章区域签字",
            "bbox": {"x": 0.1, "y": 0.2, "w": 0.4, "h": 0.3},
        },
    )
    assert good.status_code == 200, good.text
    assert good.json()["bbox"] == {"x": 0.1, "y": 0.2, "w": 0.4, "h": 0.3}

    listed = client.get(f"/api/v1/cases/{case_id}/annotations")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["bbox"] == {"x": 0.1, "y": 0.2, "w": 0.4, "h": 0.3}

    # 带框局部摘录导出接口返回带红框的有效 PNG
    exported = client.get(
        f"/api/v1/cases/{case_id}/file-versions/{fv_id}/boxed-excerpt",
        params={"x": 0.1, "y": 0.2, "w": 0.4, "h": 0.3},
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("image/png")
    img_out = Image.open(BytesIO(exported.content))
    assert img_out.size == (60, 40)


# --- 期限镜像隐藏项不进首页/筛选（0.1.1 复审，真实 API）---------------------

def _add_stage(client, case_id, title, **extra):
    res = client.post(f"/api/v1/cases/{case_id}/progress/nodes", json={
        "case_id": case_id, "parent_id": None, "kind": "stage", "title": title, **extra})
    assert res.status_code == 200, res.text
    return res.json()


def _stage_id(snapshot, title):
    return next(n["id"] for n in snapshot["nodes"] if n["title"] == title)


def _case_deadlines(client, case_id):
    return client.get(f"/api/v1/cases/{case_id}").json()["deadlines"]


def test_hidden_deadline_excluded_from_dashboard_and_filters(client):
    """节点删除后其自动期限隐藏：不进首页列表、不参与计数与筛选，手工期限保留。"""
    case_id = new_case(client, "TEST-ONLY 隐藏期限")
    ov = client.get(f"/api/v1/cases/{case_id}").json()
    saved = client.patch(f"/api/v1/cases/{case_id}/schedule", json={
        "case_id": case_id, "expected_revision": ov["revision"],
        "deadlines": [{"title": "手工期限", "due": "2027-06-30", "kind": "internal"}]})
    assert saved.status_code == 200, saved.text

    snap = _add_stage(client, case_id, "TEST-ONLY 开庭节点",
                      date_end="2026-11-01", sync_deadline=True)
    node_id = _stage_id(snap, "TEST-ONLY 开庭节点")
    auto = [d for d in _case_deadlines(client, case_id) if d["node_id"] == node_id]
    assert len(auto) == 1 and auto[0]["due"] == "2026-11-01"

    def timeline():
        payload = client.get("/api/v1/dashboard/deadlines").json()
        return [(i["case_id"], i["title"]) for i in payload["items"]]

    def filtered(flt):
        items = client.get(f"/api/v1/dashboard?deadline_filter={flt}&limit=50").json()["items"]
        return [item["case_id"] for item in items]

    assert (case_id, "TEST-ONLY 开庭节点") in timeline()
    assert (case_id, "手工期限") in timeline()
    # 删除前：自动条目的过期日期使该案命中 overdue
    assert case_id in filtered("overdue")

    revision = next(n["revision"] for n in snap["nodes"] if n["id"] == node_id)
    removed = client.post(f"/api/v1/cases/{case_id}/progress/nodes/{node_id}/remove",
                          json={"case_id": case_id, "node_id": node_id,
                                "expected_revision": revision})
    assert removed.status_code == 200, removed.text

    titles = [d["title"] for d in _case_deadlines(client, case_id)]
    assert titles == ["手工期限"]
    assert (case_id, "TEST-ONLY 开庭节点") not in timeline()
    assert (case_id, "手工期限") in timeline()
    # 隐藏后不再命中 overdue/due_soon；手工期限仍使该案命中 has_open
    assert case_id not in filtered("overdue")
    assert case_id not in filtered("due_soon")
    assert case_id in filtered("has_open")


def test_hidden_deadline_not_counted_when_only_mirror_remains(client):
    """只有隐藏镜像的案件不因「有期限」而命中 has_open 筛选。"""
    case_id = new_case(client, "TEST-ONLY 仅镜像")
    snap = _add_stage(client, case_id, "TEST-ONLY 镜像节点",
                      date_end="2026-12-22", sync_deadline=True)
    node_id = _stage_id(snap, "TEST-ONLY 镜像节点")
    revision = next(n["revision"] for n in snap["nodes"] if n["id"] == node_id)
    client.post(f"/api/v1/cases/{case_id}/progress/nodes/{node_id}/remove",
                json={"case_id": case_id, "node_id": node_id, "expected_revision": revision})
    assert _case_deadlines(client, case_id) == []
    for flt in ("has_open", "due_soon", "overdue"):
        items = client.get(f"/api/v1/dashboard?deadline_filter={flt}&limit=50").json()["items"]
        assert all(item["case_id"] != case_id for item in items), flt


def test_schedule_api_preserves_auto_link_on_full_list_save(client):
    """网页整份清单保存后，自动期限仍按 node_id 关联、日期不被手工项覆盖。"""
    case_id = new_case(client, "TEST-ONLY 整单保存")
    snap = _add_stage(client, case_id, "开庭", date_end="2026-12-22", sync_deadline=True)
    node_id = _stage_id(snap, "开庭")
    ov = client.get(f"/api/v1/cases/{case_id}").json()
    payload = [{"title": d["title"], "due": d["due"], "kind": d["kind"],
                "completed": d["completed"], "node_id": d.get("node_id")}
               for d in ov["deadlines"]]
    payload.append({"title": "开庭", "due": "2026-12-01", "kind": "internal"})
    saved = client.patch(f"/api/v1/cases/{case_id}/schedule", json={
        "case_id": case_id, "expected_revision": ov["revision"], "deadlines": payload})
    assert saved.status_code == 200, saved.text
    deadlines = saved.json()["deadlines"]
    auto = [d for d in deadlines if d.get("node_id") == node_id]
    assert len(auto) == 1 and auto[0]["due"] == "2026-12-22"
    manual = [d for d in deadlines if not d.get("node_id")]
    assert len(manual) == 1 and manual[0]["due"] == "2026-12-01"


def test_annotation_page_and_frame_are_exclusive_at_contract_level():
    """页与帧互斥、帧必须随框选：在协议层就拒绝，避免落到数据库 CHECK 才报错。"""
    case_id, fv_id = uuid4(), uuid4()
    box = AnnotationBBox(x=0.1, y=0.1, w=0.2, h=0.2)
    with pytest.raises(ValidationError):
        CreateAnnotationInput(case_id=case_id, file_version_id=fv_id, page=1, frame=0,
                              kind="transcription", body="TEST-ONLY", bbox=box)
    with pytest.raises(ValidationError):
        CreateAnnotationInput(case_id=case_id, file_version_id=fv_id, frame=0,
                              kind="transcription", body="TEST-ONLY")
    with pytest.raises(ValidationError):
        CreateAnnotationInput(case_id=case_id, file_version_id=fv_id, frame=-1,
                              kind="transcription", body="TEST-ONLY", bbox=box)
    ok = CreateAnnotationInput(case_id=case_id, file_version_id=fv_id, frame=0,
                               kind="transcription", body="TEST-ONLY", bbox=box)
    assert ok.frame == 0 and ok.page is None


def test_multiframe_annotation_frame_roundtrip_and_boxed_excerpt_uses_that_frame(client, db, store):
    """多帧 TIFF：框选保存帧号，带框摘录必须从该帧而不是首帧导出。"""
    from .factories import build_material_with_storage

    original = BytesIO()
    Image.new("RGB", (40, 30), "red").save(
        original, "TIFF", save_all=True, append_images=[Image.new("RGB", (40, 30), "blue")])
    built = build_material_with_storage(
        db, store, content=original.getvalue(), name="TEST-ONLY 双帧.tiff")
    case_id, fv_id = str(built["case_id"]), str(built["file_version_id"])
    base = f"/api/v1/cases/{case_id}/annotations"
    box = {"x": 0.6, "y": 0.6, "w": 0.3, "h": 0.3}

    # 帧号随框选保存，并在列表按同帧回显
    created = client.post(base, json={
        "case_id": case_id, "file_version_id": fv_id, "kind": "transcription",
        "body": "TEST-ONLY 第二帧印章", "bbox": box, "frame": 1})
    assert created.status_code == 200, created.text
    assert created.json()["frame"] == 1 and created.json()["page"] is None
    listed = client.get(base).json()["items"]
    assert [(item["frame"], item["bbox"]) for item in listed] == [(1, box)]

    # 带框摘录必须画在第二帧（蓝）上：框外像素为蓝，而非首帧红
    exported = client.get(f"/api/v1/cases/{case_id}/file-versions/{fv_id}/boxed-excerpt",
                          params={**box, "frame": 1})
    assert exported.status_code == 200, exported.text
    with Image.open(BytesIO(exported.content)) as rendered:
        pixel = rendered.convert("RGB").getpixel((3, 3))
    assert isinstance(pixel, tuple)
    assert pixel[2] > 240 and pixel[0] < 40

    # 未指定帧时仍取首帧（红），保持既有行为
    first = client.get(f"/api/v1/cases/{case_id}/file-versions/{fv_id}/boxed-excerpt", params=box)
    with Image.open(BytesIO(first.content)) as rendered:
        pixel = rendered.convert("RGB").getpixel((3, 3))
    assert isinstance(pixel, tuple)
    assert pixel[0] > 240 and pixel[2] < 40

    # 帧越界、页帧并用、非多帧格式带帧号都必须报范围/输入错误
    out_of_range = client.get(f"/api/v1/cases/{case_id}/file-versions/{fv_id}/boxed-excerpt",
                              params={**box, "frame": 2})
    assert out_of_range.status_code == 422
    assert out_of_range.json()["code"] == "invalid_input"
    both = client.post(base, json={
        "case_id": case_id, "file_version_id": fv_id, "kind": "transcription",
        "body": "TEST-ONLY 页帧并用", "bbox": box, "frame": 1, "page": 1})
    assert both.status_code == 422
    too_high = client.post(base, json={
        "case_id": case_id, "file_version_id": fv_id, "kind": "transcription",
        "body": "TEST-ONLY 越界帧", "bbox": box, "frame": 2})
    assert too_high.status_code == 422
    assert too_high.json()["code"] == "invalid_input"

    # 纯文本标注（无框、无帧）仍走原有流程
    plain = client.post(base, json={
        "case_id": case_id, "file_version_id": fv_id, "kind": "transcription",
        "body": "TEST-ONLY 纯文本"})
    assert plain.status_code == 200, plain.text
    assert plain.json()["bbox"] is None and plain.json()["frame"] is None

    # 两帧 GIF：首帧预览与不带 frame 的带框导出同为首帧色，指定第二帧后颜色不同。
    gif = BytesIO()
    Image.new("RGB", (40, 30), "red").save(
        gif, "GIF", save_all=True, append_images=[Image.new("RGB", (40, 30), "blue")])
    gif_built = build_material_with_storage(
        db, store, content=gif.getvalue(), name="TEST-ONLY 双帧.gif")
    gif_case, gif_fv = str(gif_built["case_id"]), str(gif_built["file_version_id"])
    preview = f"/api/v1/cases/{gif_case}/file-versions/{gif_fv}/preview"
    excerpt = f"/api/v1/cases/{gif_case}/file-versions/{gif_fv}/boxed-excerpt"

    def corner(url, params):
        response = client.get(url, params=params)
        assert response.status_code == 200, response.text
        with Image.open(BytesIO(response.content)) as rendered:
            pixel = rendered.convert("RGB").getpixel((3, 3))
        assert isinstance(pixel, tuple)
        return pixel

    first_color = corner(preview, {"frame": 0})
    assert first_color[0] > 240 and first_color[2] < 40           # 首帧红
    assert corner(excerpt, box) == first_color                     # 未传 frame 也取首帧
    second_color = corner(preview, {"frame": 1})
    assert second_color[2] > 240 and second_color[0] < 40          # 第二帧蓝
    assert corner(excerpt, {**box, "frame": 1}) == second_color
    assert second_color != first_color

    # 附件名按人读帧号：第二帧 excerpt-f2.png，首帧 excerpt-f1.png，不再恒为 p1。
    second_name = client.get(excerpt, params={**box, "frame": 1}).headers["content-disposition"]
    assert 'filename="excerpt-f2.png"' in second_name
    first_name = client.get(excerpt, params=box).headers["content-disposition"]
    assert 'filename="excerpt-f1.png"' in first_name

    # 图片没有页概念：带 page 的带框导出必须 422，而不是静默导出首帧。
    wrong_page = client.get(excerpt, params={**box, "page": 1})
    assert wrong_page.status_code == 422
    assert wrong_page.json()["code"] == "invalid_input"
