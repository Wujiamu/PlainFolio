"""工时记录、费率类别配置与工时表导出服务。

坚持 0.25 小时计价粒度：计时停止按总秒数向上取整到刻钟并跨日拆分（单段上限 24h），
补录工时须为 0.25h 整数倍；单案同一时刻最多一条进行中的计时，已归档案件只读。
"""
from __future__ import annotations

import math
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session

from . import audit, cases, models, time_export, workload
from .db import begin_write
from .errors import ErrorCode, WorkbenchError
from .schemas import (AddTimeEntryInput, ExportCaseTimeInput, RateCategoriesOutput,
                      RateCategoryOut, RemoveTimeEntryInput, SaveRateCategoryInput,
                      StartTimerInput, StopTimerInput, TimeDayOutput, TimeEntryOut,
                      TimeSummaryRow, WorkloadCalendarDay, WorkloadCalendarItem,
                      WorkloadCaseRow, WorkloadMonthRow, WorkloadProjectionOutput)

QUARTER_HOURS = Decimal("0.25")
QUARTER_SECONDS = 900


def _err(code: ErrorCode, message: str) -> WorkbenchError:
    return WorkbenchError(code, message)


def _utc_now() -> datetime:
    """当前 UTC 时刻（唯一取时入口，测试可替换本函数固定时钟）。"""
    return datetime.now(timezone.utc)


def _local_zone():
    """与 :func:`_local_today` 同源的本地时区（本机单用户口径）。"""
    return datetime.now().astimezone().tzinfo or timezone.utc


def _local_today() -> date:
    return datetime.now().astimezone().date()


def _split_timer_segments(started_at: datetime,
                          stopped_at: datetime) -> list[tuple[date, datetime, datetime]]:
    """按本地日历日把一段计时切成若干段，并保证单段不超过 24 小时。

    边界取「本地次日零点」，因此 ``work_date`` 是这段实际发生的本地日期；
    单段再以 24 小时封顶（夏令时回拨的 25 小时日、或时钟异常都不会撞
    ``hours <= 24`` 约束）。返回 ``(work_date, 段起点, 段终点)``，段首尾相接。
    """
    tz = _local_zone()
    segments: list[tuple[date, datetime, datetime]] = []
    cursor = started_at
    while cursor < stopped_at:
        local = cursor.astimezone(tz)
        next_midnight = datetime.combine(local.date() + timedelta(days=1), time.min, tzinfo=tz)
        end = min(stopped_at, next_midnight, cursor + timedelta(hours=24))
        if end <= cursor:  # 防御：时区或时钟异常时不制造空段/死循环
            break
        segments.append((local.date(), cursor, end))
        cursor = end
    if not segments:
        segments.append((started_at.astimezone(tz).date(), started_at, stopped_at))
    return segments


def _quarter_allocations(started_at: datetime, stopped_at: datetime,
                         segments: list[tuple[date, datetime, datetime]]) -> list[tuple[date, datetime, datetime, int]]:
    """把一次计时的计价刻钟数按本地日期边界分配。

    总时长先截到整秒（时钟精度就是秒，亚秒抖动不应多算一个刻钟），再整体
    向上取整到 0.25h；各段按「截至段终点的累计刻钟数」取差，因此各行之和
    恰好等于总时长取整后的刻钟数——跨日拆行不会重复或遗漏工时。某段落在
    同一刻钟内时差值为 0，并入上一段（这段时间不足一个计价单位）。
    """
    elapsed_seconds = max(0, int((stopped_at - started_at).total_seconds()))
    total = max(1, math.ceil(elapsed_seconds / QUARTER_SECONDS))
    allocations: list[int] = []
    previous = 0
    for _, _, end in segments:
        cumulative = min(total, math.ceil(
            max(0, int((end - started_at).total_seconds())) / QUARTER_SECONDS))
        allocations.append(max(0, cumulative - previous))
        previous = max(previous, cumulative)
    allocations[-1] += total - sum(allocations)
    merged: list[tuple[date, datetime, datetime, int]] = []
    for (work_date, start, end), quarters in zip(segments, allocations):
        if quarters == 0 and merged:
            last_date, last_start, _, last_quarters = merged[-1]
            merged[-1] = (last_date, last_start, end, last_quarters)
            continue
        merged.append((work_date, start, end, quarters))
    return merged


def _entry_out(row: models.TimeEntry) -> TimeEntryOut:
    return TimeEntryOut(
        id=row.id, case_id=row.case_id, node_id=row.node_id, node_title=row.node_title,
        work_date=row.work_date, hours=float(row.hours), source=row.source,
        started_at=row.started_at, stopped_at=row.stopped_at, note=row.note,
        rate_category=row.rate_category, created_at=row.created_at)


def _resolve_rate_category(session: Session, code: str | None) -> str | None:
    if code is not None:
        cleaned = code.strip()
        if not cleaned:
            return None
        found = session.execute(
            select(models.RateCategory.code).where(models.RateCategory.code == cleaned)
        ).scalar_one_or_none()
        if found is None:
            raise _err(ErrorCode.INVALID_INPUT, f"费率类别不存在：{cleaned}")
        return found
    return session.execute(
        select(models.RateCategory.code)
        .where(models.RateCategory.is_default.is_(True))
        .order_by(models.RateCategory.updated_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def running_entry(session: Session, case_id: uuid.UUID) -> models.TimeEntry | None:
    """进行中的计时（只认 timer；补录条目没有 stopped_at，不能被当成计时）。"""
    return session.execute(select(models.TimeEntry).where(
        models.TimeEntry.case_id == case_id,
        models.TimeEntry.source == "timer",
        models.TimeEntry.stopped_at.is_(None),
        models.TimeEntry.removed_at.is_(None))).scalar_one_or_none()


def start_timer(session: Session, payload: StartTimerInput) -> TimeEntryOut:
    """为指定可写案件启动一条新计时记录并写入审计。

    先对案件加写锁并校验同案无未停止计时；未传费率类别时自动绑定当前默认费率编码。
    """
    # 维护门禁 → 案件行锁（刷新归档状态）→ 归档复核；同案「先查后写」不再可能。
    cases.lock_case_writable(session, payload.case_id)
    if running_entry(session, payload.case_id) is not None:
        raise _err(ErrorCode.INVALID_INPUT, "已有进行中的计时，请先停止")
    now = _utc_now()
    rate_code = _resolve_rate_category(session, payload.rate_category)
    row = models.TimeEntry(
        id=uuid.uuid4(), case_id=payload.case_id, node_id=payload.node_id,
        node_title=payload.node_title.strip(), work_date=_local_today(),
        hours=Decimal("0"), source="timer", started_at=now, stopped_at=None,
        note=None, rate_category=rate_code, created_by=audit.current_actor())
    session.add(row)
    session.flush()
    audit.record(session, operation="time.start", target_type="time_entry",
                 target_id=row.id, case_id=payload.case_id)
    session.commit()
    session.refresh(row)
    return _entry_out(row)


def stop_timer(session: Session, payload: StopTimerInput) -> TimeEntryOut:
    """停止进行中的计时并按本地日历日拆行、按 0.25h 向上取整入账。

    校验记录存在、属于当前案件且为未停止的 timer；总时长只取整一次，跨日拆行保持首尾时间连续且不丢不重工时。
    """
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.TimeEntry, payload.entry_id)
    if row is None or row.case_id != payload.case_id or row.removed_at is not None:
        raise _err(ErrorCode.NOT_FOUND, "工时记录不存在")
    if row.source != "timer":
        raise _err(ErrorCode.INVALID_INPUT, "该记录是补录工时，不是计时记录")
    if row.stopped_at is not None:
        raise _err(ErrorCode.INVALID_INPUT, "该计时已停止")
    now = _utc_now()
    # 跨日拆分：按本地日历日（单段再以 24h 封顶）落成多行，总时长只取整一次，
    # 各行按累计刻钟数分配，行的 started_at/stopped_at 首尾相接。
    segments = _quarter_allocations(row.started_at, now,
                                    _split_timer_segments(row.started_at, now))
    first_date, first_start, first_stop, first_quarters = segments[0]
    row.work_date = first_date
    row.started_at = first_start
    row.stopped_at = first_stop
    row.hours = QUARTER_HOURS * first_quarters
    for work_date, start, stop, quarters in segments[1:]:
        session.add(models.TimeEntry(
            id=uuid.uuid4(), case_id=payload.case_id, node_id=row.node_id,
            node_title=row.node_title, work_date=work_date,
            hours=QUARTER_HOURS * quarters, source="timer",
            started_at=start, stopped_at=stop, note=row.note,
            rate_category=row.rate_category, created_by=row.created_by))
    session.flush()
    audit.record(session, operation="time.stop", target_type="time_entry",
                 target_id=row.id, case_id=payload.case_id)
    session.commit()
    session.refresh(row)
    return _entry_out(row)


def add_manual(session: Session, payload: AddTimeEntryInput) -> TimeEntryOut:
    """手工补录一条 0.25h 整数倍的工时记录并写入审计日志。"""
    cases.lock_case_writable(session, payload.case_id)
    hours = Decimal(str(payload.hours))
    if (hours * 4) != (hours * 4).to_integral_value():
        raise _err(ErrorCode.INVALID_INPUT, "时长须为 0.25 小时的整数倍")
    rate_code = _resolve_rate_category(session, payload.rate_category)
    row = models.TimeEntry(
        id=uuid.uuid4(), case_id=payload.case_id, node_id=payload.node_id,
        node_title=payload.node_title.strip(), work_date=payload.work_date,
        hours=hours, source="manual", started_at=None, stopped_at=None,
        note=payload.note, rate_category=rate_code, created_by=audit.current_actor())
    session.add(row)
    session.flush()
    audit.record(session, operation="time.add", target_type="time_entry",
                 target_id=row.id, case_id=payload.case_id)
    session.commit()
    session.refresh(row)
    return _entry_out(row)


def remove_entry(session: Session, payload: RemoveTimeEntryInput) -> TimeEntryOut:
    """软删除当前案件下未移除的指定工时记录并写入审计日志。"""
    cases.lock_case_writable(session, payload.case_id)
    row = session.get(models.TimeEntry, payload.entry_id)
    if row is None or row.case_id != payload.case_id or row.removed_at is not None:
        raise _err(ErrorCode.NOT_FOUND, "工时记录不存在")
    row.removed_at = _utc_now()
    session.flush()
    audit.record(session, operation="time.remove", target_type="time_entry",
                 target_id=row.id, case_id=payload.case_id)
    session.commit()
    session.refresh(row)
    return _entry_out(row)


def day(session: Session, case_id: uuid.UUID, work_date: date) -> TimeDayOutput:
    """查询指定案件某日的工时明细及全案按工作项汇总（不计入进行中的零小时计时）。"""
    rows = session.execute(select(models.TimeEntry).where(
        models.TimeEntry.case_id == case_id,
        models.TimeEntry.work_date == work_date,
        models.TimeEntry.removed_at.is_(None))
        .order_by(models.TimeEntry.created_at, models.TimeEntry.id)).scalars().all()
    total = sum((row.hours for row in rows), Decimal("0"))
    # 汇总只计已完成/补录记录：进行中的计时（hours=0）不计入标题汇总。
    summary_rows = session.execute(
        select(models.TimeEntry.node_title, func.sum(models.TimeEntry.hours),
               func.count(models.TimeEntry.id))
        .where(models.TimeEntry.case_id == case_id,
               models.TimeEntry.removed_at.is_(None),
               or_(models.TimeEntry.source == "manual",
                   models.TimeEntry.stopped_at.is_not(None)))
        .group_by(models.TimeEntry.node_title)
        .order_by(func.sum(models.TimeEntry.hours).desc(), models.TimeEntry.node_title)).all()
    return TimeDayOutput(
        work_date=work_date,
        entries=[_entry_out(row) for row in rows],
        total_hours=float(total),
        summary=[TimeSummaryRow(title=title, hours=float(hours or 0), entries=count)
                 for title, hours, count in summary_rows])


def get_workload_projection(
    session: Session,
    *,
    month: str | None = None,
) -> WorkloadProjectionOutput:
    """聚合全库已完结工时与各案期限日程，生成按案件、按月及月历密度的工作量投影。"""
    rows = session.execute(
        select(
            models.TimeEntry.case_id,
            models.Case.title,
            models.TimeEntry.work_date,
            models.TimeEntry.hours,
        )
        .join(models.Case, models.Case.id == models.TimeEntry.case_id)
        .where(
            models.TimeEntry.removed_at.is_(None),
            or_(
                models.TimeEntry.source == "manual",
                models.TimeEntry.stopped_at.is_not(None),
            ),
        )
    ).all()
    time_rows = [
        {
            "case_id": str(case_id),
            "case_title": case_title or "",
            "work_date": work_date,
            "hours": hours,
        }
        for case_id, case_title, work_date, hours in rows
    ]
    deadline_feed = cases.dashboard_deadlines(session)
    deadlines = [
        {
            "case_id": str(item.case_id),
            "case_title": item.case_title,
            "date": item.due,
            "label": item.title,
        }
        for item in deadline_feed.items
    ]
    try:
        projected = workload.build_workload_projection(time_rows, deadlines, month=month)
    except ValueError as exc:
        raise _err(ErrorCode.INVALID_INPUT, str(exc)) from exc
    return WorkloadProjectionOutput(
        by_case=[WorkloadCaseRow(**row) for row in projected["by_case"]],
        by_month=[WorkloadMonthRow(**row) for row in projected["by_month"]],
        calendar_days=[
            WorkloadCalendarDay(
                date=day["date"],
                count=day["count"],
                crowded=day["crowded"],
                items=[WorkloadCalendarItem(**item) for item in day["items"]],
            )
            for day in projected["calendar_days"]
        ],
    )


def _rate_out(row: models.RateCategory) -> RateCategoryOut:
    return RateCategoryOut(
        id=row.id,
        code=row.code,
        label=row.label,
        currency=row.currency,
        hourly_rate_cents=row.hourly_rate_cents,
        position=row.position,
        is_default=row.is_default,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def list_rate_categories(session: Session) -> RateCategoriesOutput:
    """列出全部工时费率类别（按 position 与编码排序）并标明默认费率。"""
    rows = session.execute(
        select(models.RateCategory).order_by(
            models.RateCategory.position.asc(),
            models.RateCategory.created_at.asc(),
            models.RateCategory.code.asc(),
        )
    ).scalars().all()
    default_row = next((r for r in rows if r.is_default), None)
    return RateCategoriesOutput(
        items=[_rate_out(r) for r in rows],
        has_default=default_row is not None,
        default_code=default_row.code if default_row else None,
    )


def save_rate_category(session: Session, payload: SaveRateCategoryInput) -> RateCategoriesOutput:
    """新增或更新费率类别，并通过事务级排他锁保证默认费率唯一。"""
    begin_write(session)
    # 排他事务锁串行化费率类别更新，避免并发切换 is_default 出现双默认行。
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 9021001})
    code = payload.code.strip()
    label = payload.label.strip()
    currency = payload.currency.strip().upper()
    if not code or not label or not currency:
        raise _err(ErrorCode.INVALID_INPUT, "费率编码、名称与币种不能为空")
    now = _utc_now()
    if payload.is_default:
        session.execute(
            update(models.RateCategory).values(is_default=False, updated_at=now)
        )
    existing = session.execute(
        select(models.RateCategory).where(models.RateCategory.code == code)
    ).scalar_one_or_none()
    if existing is None:
        row = models.RateCategory(
            id=uuid.uuid4(),
            code=code,
            label=label,
            currency=currency,
            hourly_rate_cents=payload.hourly_rate_cents,
            position=payload.position,
            is_default=payload.is_default,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
    else:
        row = existing
        row.label = label
        row.currency = currency
        row.hourly_rate_cents = payload.hourly_rate_cents
        row.position = payload.position
        row.is_default = payload.is_default
        row.updated_at = now
    session.flush()
    audit.record(
        session,
        operation="time.rate_save",
        target_type="rate_category",
        target_id=row.id,
        case_id=None,
    )
    session.commit()
    return list_rate_categories(session)


def export_case_time_csv(
    session: Session,
    payload: ExportCaseTimeInput,
) -> tuple[bytes, str]:
    """按案件、日期范围与费率条件导出工时 CSV（首次导出须已配置默认费率）。

    缺失费率编码的历史条目回落到默认费率及其币种，导出后记录审计并返回 ``(字节流, MIME 类型)``。
    """
    case = session.get(models.Case, payload.case_id)
    if case is None:
        raise _err(ErrorCode.NOT_FOUND, "案件不存在")
    rates = session.execute(
        select(models.RateCategory).order_by(models.RateCategory.position.asc())
    ).scalars().all()
    default_rate = next((r for r in rates if r.is_default), None)
    if default_rate is None:
        raise WorkbenchError(
            ErrorCode.INVALID_INPUT,
            "首次导出工时表前请先配置默认费率类别",
            details={"requires_rate_setup": True},
        )
    rate_by_code = {r.code: r for r in rates}
    if payload.rate_category is not None and payload.rate_category not in rate_by_code:
        raise _err(ErrorCode.INVALID_INPUT, f"费率类别不存在：{payload.rate_category}")

    stmt = select(models.TimeEntry).where(
        models.TimeEntry.case_id == payload.case_id,
        models.TimeEntry.removed_at.is_(None),
        or_(
            models.TimeEntry.source == "manual",
            models.TimeEntry.stopped_at.is_not(None),
        ),
    )
    if payload.from_date is not None:
        stmt = stmt.where(models.TimeEntry.work_date >= payload.from_date)
    if payload.to_date is not None:
        stmt = stmt.where(models.TimeEntry.work_date <= payload.to_date)
    rows = session.execute(
        stmt.order_by(
            models.TimeEntry.work_date.asc(),
            models.TimeEntry.created_at.asc(),
            models.TimeEntry.id.asc(),
        )
    ).scalars().all()

    export_rows: list[dict[str, object]] = []
    for entry in rows:
        # 旧约定：条目没有费率（或编码已失效）时按用户配置的默认费率计价，
        # 币种取实际参与计算的那条费率，避免旧账单金额丢失、也避免收件人
        # 把不同币种的金额直接相加。
        effective_code = entry.rate_category or default_rate.code
        if payload.rate_category is not None and effective_code != payload.rate_category:
            continue
        rate = rate_by_code.get(effective_code, default_rate)
        rate_amount = (Decimal(rate.hourly_rate_cents) / Decimal(100)).quantize(Decimal("0.01"))
        export_rows.append(
            {
                "work_date": entry.work_date.isoformat(),
                "case_name": case.title,
                "node_title": entry.node_title,
                "hours": entry.hours,
                "source": "计时" if entry.source == "timer" else "补录",
                "rate_category": rate.label,
                "currency": rate.currency,
                "rate_amount": rate_amount,
            }
        )
    try:
        content, media_type = time_export.format_time_entries(export_rows, fmt=payload.fmt)
    except ValueError as exc:
        raise _err(ErrorCode.INVALID_INPUT, str(exc)) from exc
    audit.record(
        session,
        operation="time.export",
        target_type="case",
        target_id=payload.case_id,
        case_id=payload.case_id,
        commit=True,
    )
    return content, media_type
