"""Stage checklist defaults and 7/3/0-day deadline alerts (TP-3.2A).

Pure functions only: standard library, no database, no I/O.  TP-3.2B builds the
API / MCP / front-end layer on top, so the two decisions that matter — which
checklist a stage starts with, and when a deadline is worth a banner — live here
and nowhere else.

Three rules are deliberate:

* **Templates are defaults, not facts.**  Every item names a document or an act
  (起诉状、生效证明 …), never a party, so a template carries no case-specific
  claim.  ``required=True`` marks the items a missed deadline actually hurts
  (立案材料、上诉状、执行依据), ``required=False`` the ones that are merely
  useful.
* **A reminder is about what is still missing.**  :func:`evaluate_deadline_alerts`
  fires inside the 7-day window *and* only while at least one ``required`` item
  is still ``pending``.  A checklist whose mandatory items are all ``ready`` /
  ``not_applicable`` never produces an alert, however close the deadline is —
  otherwise the banner would keep nagging after the work is done.
* **A checklist may borrow a date, never invent one.**  When the checklist row
  itself has no ``due_date``, the due date of the matching open deadline is used
  (same ``(case_id, progress_node_id)``, else same case + ``title``, else same
  case + ``stage_key``).  With no usable date the checklist is skipped, not
  guessed.

Templates and every accessor are read-only: callers get deep copies, so editing
what they receive cannot poison the module-level defaults.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

#: How far ahead a deadline starts being worth a banner.
ALERT_WINDOW_DAYS = 7

#: Alert buckets, ordered by urgency (matches the front-end banner colours).
ALERT_TIERS = ("overdue", "due_today", "due_3d", "due_7d")

#: Stage keys of the bundled defaults, in declaration order.
STAGE_KEYS = ("filing", "evidence", "hearing", "appeal", "execution")

_PENDING = "pending"


def _item(title: str, required: bool) -> dict[str, Any]:
    return {"title": title, "required": required}


# 民商事一审常见阶段：五套兜底清单。关键词用于从阶段标题（"一审开庭""举证期限
# 届满"…）反查模板；条目只写文书与动作，不写当事人，避免模板被当成案件事实。
DEFAULT_STAGE_CHECKLISTS: tuple[dict[str, Any], ...] = (
    {
        "stage_key": "filing",
        "title": "立案起诉核查清单",
        "keywords": ["立案", "起诉", "受理"],
        "items": [
            _item("起诉状及副本份数齐全", True),
            _item("主体资格材料（营业执照/身份证、授权委托书）", True),
            _item("管辖依据与受诉法院核对", True),
            _item("诉讼费预交凭证", False),
        ],
    },
    {
        "stage_key": "evidence",
        "title": "举证期限核查清单",
        "keywords": ["举证", "证据"],
        "items": [
            _item("证据清单及证据副本", True),
            _item("证据原件核对并连续编号", True),
            _item("举证期限届满日与延期举证申请", True),
            _item("对方证据的质证意见准备", False),
        ],
    },
    {
        "stage_key": "hearing",
        "title": "一审开庭核查清单",
        "keywords": ["开庭", "庭审"],
        "items": [
            _item("开庭传票与时间、地点确认", True),
            _item("出庭人员及授权手续", True),
            _item("庭审提纲与质证意见", True),
            _item("证人出庭申请与到庭安排", False),
            _item("证据原件与演示材料携带", False),
        ],
    },
    {
        "stage_key": "appeal",
        "title": "上诉期核查清单",
        "keywords": ["上诉"],
        "items": [
            _item("判决书送达日期与上诉期起算核对", True),
            _item("上诉状及副本", True),
            _item("上诉费预交", True),
            _item("一审认定与适用法律错误梳理", False),
        ],
    },
    {
        "stage_key": "execution",
        "title": "执行申请核查清单",
        "keywords": ["执行"],
        "items": [
            _item("裁判文书生效证明", True),
            _item("执行申请书与被执行人财产线索", True),
            _item("申请执行期间（二年）核对", True),
            _item("被执行人身份信息与送达地址", False),
        ],
    },
)


def _validate_templates() -> None:
    """Fail loudly at import when a template drifts from the contract."""
    seen: set[str] = set()
    for template in DEFAULT_STAGE_CHECKLISTS:
        stage_key = template["stage_key"]
        if not isinstance(stage_key, str) or not stage_key:
            raise ValueError(f"模板 stage_key 非法：{stage_key!r}")
        if stage_key in seen:
            raise ValueError(f"模板 stage_key {stage_key!r} 重复")
        seen.add(stage_key)
        if not str(template["title"]).strip():
            raise ValueError(f"模板 {stage_key!r} 缺少 title")
        keywords = template["keywords"]
        if not keywords or not all(isinstance(word, str) and word for word in keywords):
            raise ValueError(f"模板 {stage_key!r} 的 keywords 必须为非空字符串列表")
        items = template["items"]
        if len(items) < 3:
            raise ValueError(f"模板 {stage_key!r} 至少需要 3 条条目")
        if sum(1 for item in items if item["required"]) < 2:
            raise ValueError(f"模板 {stage_key!r} 至少需要 2 条必查条目")
        for item in items:
            if not str(item["title"]).strip():
                raise ValueError(f"模板 {stage_key!r} 有条目缺少 title")
            if not isinstance(item["required"], bool):
                raise ValueError(f"模板 {stage_key!r} 的 required 必须为 bool")
    missing = [key for key in STAGE_KEYS if key not in seen]
    if missing:
        raise ValueError(f"缺少默认阶段模板：{missing}")


_validate_templates()


def list_stage_templates() -> list[dict[str, Any]]:
    """All bundled stage checklists, in a stable order, as deep copies."""
    return copy.deepcopy([template for template in DEFAULT_STAGE_CHECKLISTS])


def _normalise_stage_text(value: Any) -> str:
    """Stage titles may carry blanks ("一 审 开 庭"); matching ignores them."""
    if not isinstance(value, str):
        return ""
    return "".join(value.split())


def match_stage_template(stage_text: str) -> dict[str, Any] | None:
    """Best default checklist for a stage title, or ``None`` when nothing fits.

    "Best" is decided by, in order: how many of the template's keywords appear
    in the text, the position of the earliest hit (Chinese stage titles lead with
    the operative word — 执行立案 is an execution stage), the longest hit (the
    more specific keyword wins a tie) and finally declaration order.
    """
    text = _normalise_stage_text(stage_text)
    if not text:
        return None
    best: dict[str, Any] | None = None
    best_rank: tuple[int, int, int, int] | None = None
    for order, template in enumerate(DEFAULT_STAGE_CHECKLISTS):
        hits = 0
        first_index = len(text)
        longest = 0
        for keyword in template["keywords"]:
            position = text.find(keyword)
            if position < 0:
                continue
            hits += 1
            first_index = min(first_index, position)
            longest = max(longest, len(keyword))
        if hits == 0:
            continue
        rank = (-hits, first_index, -longest, order)
        if best_rank is None or rank < best_rank:
            best_rank = rank
            best = template
    if best is None:
        return None
    return copy.deepcopy(best)


# --------------------------------------------------------------------- alerts


def _as_date(value: Any, *, label: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise TypeError(f"{label} 必须是 datetime.date，实际为 {type(value).__name__}")


def _parse_date(value: Any) -> date | None:
    """``date`` / ``datetime`` / ``"YYYY-MM-DD"`` (and ISO timestamps) -> date."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    text = text.replace("/", "-")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _is_removed(row: Mapping[str, Any]) -> bool:
    """Soft-deleted rows carry a non-empty ``removed_at`` (timestamp or text)."""
    value = row.get("removed_at")
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _as_id(value: Any) -> str:
    return "" if value is None else str(value)


def _first_present(row: Mapping[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None:
            return value
    return None


class _DeadlineIndex:
    """Open deadlines indexed by the three ways a checklist can claim a date."""

    def __init__(self, deadlines: Sequence[Mapping[str, Any]] | None) -> None:
        self._by_node: dict[tuple[str, str], list[tuple[date, Mapping[str, Any]]]] = {}
        self._by_title: dict[tuple[str, str], list[tuple[date, Mapping[str, Any]]]] = {}
        self._by_stage: dict[tuple[str, str], list[tuple[date, Mapping[str, Any]]]] = {}
        for deadline in deadlines or ():
            if not isinstance(deadline, Mapping):
                continue
            if _is_removed(deadline):
                continue
            # Only an open deadline can lend its date: a finished one says
            # nothing about what is still outstanding.
            if deadline.get("completed"):
                continue
            due = _parse_date(_first_present(deadline, ("due", "due_date")))
            if due is None:
                continue
            case_id = _as_id(deadline.get("case_id"))
            node_id = _normalise_stage_text(_first_present(
                deadline, ("progress_node_id", "node_id")))
            title = _normalise_stage_text(deadline.get("title"))
            stage_key = _normalise_stage_text(deadline.get("stage_key"))
            entry = (due, deadline)
            if node_id:
                self._by_node.setdefault((case_id, node_id), []).append(entry)
            if title:
                self._by_title.setdefault((case_id, title), []).append(entry)
            if stage_key:
                self._by_stage.setdefault((case_id, stage_key), []).append(entry)

    @staticmethod
    def _pick(bucket: list[tuple[date, Mapping[str, Any]]] | None) -> Mapping[str, Any] | None:
        """Earliest open deadline wins; ties keep input order (``min`` is stable)."""
        if not bucket:
            return None
        return min(bucket, key=lambda entry: entry[0])[1]

    def match(self, checklist: Mapping[str, Any]) -> Mapping[str, Any] | None:
        case_id = _as_id(checklist.get("case_id"))
        node_id = _normalise_stage_text(checklist.get("progress_node_id"))
        if node_id:
            hit = self._pick(self._by_node.get((case_id, node_id)))
            if hit is not None:
                return hit
        title = _normalise_stage_text(checklist.get("title"))
        if title:
            hit = self._pick(self._by_title.get((case_id, title)))
            if hit is not None:
                return hit
        stage_key = _normalise_stage_text(checklist.get("stage_key"))
        if stage_key:
            hit = self._pick(self._by_stage.get((case_id, stage_key)))
            if hit is not None:
                return hit
        return None


def _pending_required_titles(checklist: Mapping[str, Any]) -> list[str]:
    """Titles of the required items still outstanding, in checklist order.

    ``ready`` / ``not_applicable`` / anything else means the item is settled or
    out of scope, so it stops counting; a removed item stops counting too.
    """
    items = checklist.get("items") or ()
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return []
    titles: list[str] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        if not item.get("required"):
            continue
        if _is_removed(item):
            continue
        status = item.get("status")
        if not isinstance(status, str) or status.strip() != _PENDING:
            continue
        titles.append(str(item.get("title") or ""))
    return titles


def _tier(days_remaining: int) -> str:
    if days_remaining < 0:
        return "overdue"
    if days_remaining == 0:
        return "due_today"
    if days_remaining <= 3:
        return "due_3d"
    return "due_7d"


def evaluate_deadline_alerts(
    deadlines: Sequence[Mapping[str, Any]],
    checklists: Sequence[Mapping[str, Any]],
    today_local: date,
) -> list[dict[str, Any]]:
    """Checklists worth a 7/3/0-day banner as of ``today_local``.

    A checklist is reported when all of the following hold:

    * it is not removed (``removed_at`` empty);
    * it has a usable due date — its own ``due_date`` (``date`` or
      ``"YYYY-MM-DD"``), else the date of a matching open deadline
      (``completed`` falsy, same case; matched by ``progress_node_id``, then
      ``title``, then ``stage_key``);
    * that date is at most :data:`ALERT_WINDOW_DAYS` away (overdue included);
    * at least one ``required`` item is still ``pending`` and not removed.

    Results are sorted by ``(days_remaining, case_id, checklist_id)`` so the
    same input always produces the same order.
    """
    today = _as_date(today_local, label="today_local")
    index = _DeadlineIndex(deadlines)

    alerts: list[dict[str, Any]] = []
    for checklist in checklists or ():
        if not isinstance(checklist, Mapping):
            continue
        if _is_removed(checklist):
            continue
        matched = index.match(checklist)
        due = _parse_date(checklist.get("due_date"))
        if due is None and matched is not None:
            due = _parse_date(_first_present(matched, ("due", "due_date")))
        if due is None:
            continue
        days_remaining = (due - today).days
        if days_remaining > ALERT_WINDOW_DAYS:
            continue
        pending_titles = _pending_required_titles(checklist)
        if not pending_titles:
            continue
        case_title = ""
        if matched is not None:
            case_title = str(matched.get("case_title") or "")
        alerts.append({
            "case_id": _as_id(checklist.get("case_id")),
            "case_title": case_title,
            "checklist_id": _as_id(_first_present(checklist, ("checklist_id", "id"))),
            "stage_key": str(checklist.get("stage_key") or ""),
            "title": str(checklist.get("title") or ""),
            "due_date": due.isoformat(),
            "days_remaining": days_remaining,
            "tier": _tier(days_remaining),
            "pending_required_count": len(pending_titles),
            "pending_titles": pending_titles,
        })

    alerts.sort(key=lambda alert: (
        alert["days_remaining"], alert["case_id"], alert["checklist_id"]))
    return alerts
