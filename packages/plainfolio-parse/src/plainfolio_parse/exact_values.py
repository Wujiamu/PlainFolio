"""精确值提取：日期、分币种金额（含表格单元格配对）与编号。

从工作台 ``legal_workbench/search.py`` 完整迁出的纯函数版本——原来这些逻辑直接
构造 ORM 行并 ``session.add``，无法在零数据库场景复用。核对规则逐条保留：

* 金额必须带**币种前缀或后缀**（``USD`` / ``CNY`` / ``美元`` / ``元`` …）才算数，
  裸数字不提取，避免把页码、案号、条款号当金额；
* 同一段文本里先日期、再金额、后编号，先命中者占位，后命中不得重叠；
* 表格按金额列与币种列配对；无明确表头时仅在同行有可区分的相邻金额时配对。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

_TABULAR_CURRENCIES = {
    "CNY": "CNY", "RMB": "CNY", "人民币": "CNY",
    "USD": "USD", "美元": "USD", "美金": "USD",
    "EUR": "EUR", "欧元": "EUR",
    "HKD": "HKD", "港币": "HKD", "港元": "HKD",
    "JPY": "JPY", "日元": "JPY",
    "GBP": "GBP", "英镑": "GBP",
}
_CURRENCY_TOKENS = "|".join(_TABULAR_CURRENCIES)
_SIGNED_NUMBER = r"[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,6})?"
_AMOUNT_RE = re.compile(
    r"(?<![0-9A-Za-z+-])(?<![0-9][.,])"
    rf"(?:(?P<prefix>{_CURRENCY_TOKENS})\s*)?"
    rf"(?P<number>{_SIGNED_NUMBER})(?![0-9]|[.,][0-9])"
    r"(?:\s*(?P<scale>万))?"
    rf"(?:\s*(?P<suffix>{_CURRENCY_TOKENS}|元)(?![A-Za-z]))?"
    ,
    re.IGNORECASE | re.ASCII,
)
_WIDTH_MAP = {**{code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)},
              ord("−"): "-", ord("　"): " "}
_DATE_RE = re.compile(r"(?<!\d)(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?(?!\d)")
_CELL_LINE_RE = re.compile(r"^([A-Z]{1,3})(\d+):[ \t]*(.+?)[ \t]*$", re.MULTILINE)
_TABULAR_NUM_RE = re.compile(_SIGNED_NUMBER)
_IDENTIFIER_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:[A-Za-z]+[-_/]?\d+[A-Za-z0-9\-_/]*|\d{6,})(?![A-Za-z0-9_-])"
)

IDENTIFIER_KIND = "identifier"
AMOUNT_KIND = "amount"
DATE_KIND = "date"


@dataclass
class ExactValueHit:
    """一个原始文本跨度的提取结果（偏移是原文下标，不是归一化文本下标）。"""

    kind: str
    raw_text: str
    start: int
    end: int
    canonical: dict[str, Any] = field(default_factory=dict)
    amount: Decimal | None = None
    currency: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "raw_text": self.raw_text,
            "span": {"start": self.start, "end": self.end},
            "canonical": self.canonical,
            "amount": str(self.amount) if self.amount is not None else None,
            "currency": self.currency,
        }


def _overlaps(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(start < existing_end and end > existing_start
               for existing_start, existing_end in spans)


def _amount_from_match(match: re.Match[str]) -> tuple[Decimal, str | None]:
    prefix = _TABULAR_CURRENCIES.get((match["prefix"] or "").upper())
    suffix = _TABULAR_CURRENCIES.get((match["suffix"] or "").upper())
    if prefix is not None and suffix is not None and prefix != suffix:
        raise ValueError("conflicting currencies")
    currency = prefix or suffix or ("CNY" if match["suffix"] == "元" else None)
    amount = Decimal(match["number"].replace(",", ""))
    if match["scale"]:
        amount *= Decimal(10000)
    return amount, currency


def parse_amount_text(text: str) -> tuple[Decimal, str | None]:
    match = _AMOUNT_RE.fullmatch(text.translate(_WIDTH_MAP).strip())
    if match is None:
        raise ValueError("invalid amount")
    return _amount_from_match(match)


def _visible_cell_values(text: str, locator: dict[str, Any],
                         has_value_spans: bool) -> list[tuple[str, str, int, int]]:
    if has_value_spans:
        values = []
        for cell in locator["cells"]:
            address = re.fullmatch(r"([A-Z]+)(\d+)", cell["cell"])
            span = cell.get("value_span")
            if address and span:
                values.append((address[1], address[2], *span))
        return values
    values = []
    for cell in _CELL_LINE_RE.finditer(text):
        start = cell.start(3)
        value = cell[3]
        if value.startswith("="):
            if " => " not in value or value.endswith(" (缓存缺失)"):
                continue
            start = cell.end(3) - len(value.rsplit(" => ", 1)[1])
        values.append((cell[1], cell[2], start, cell.end(3)))
    return values


def extract_exact_values(text: str, locator: dict[str, Any] | None = None) -> list[ExactValueHit]:
    """Extract dates, currency amounts and identifiers with original-text spans."""
    locator = locator or {}
    normalized = text.translate(_WIDTH_MAP)
    has_value_spans = locator.get("type") == "xlsx" and any(
        "value_span" in cell for cell in locator.get("cells", ())
    )
    cells = _visible_cell_values(normalized, locator, has_value_spans)
    headers = locator.get("headers")
    row_currencies = header_currencies(headers, ((column, normalized[start:end])
                                                 for column, _, start, end in cells))
    if has_value_spans:
        visible = ["|"] * len(normalized)
        for _, _, start, end in cells:
            visible[start:end] = normalized[start:end]
        scan_text = "".join(visible)
    else:
        visible = list(normalized)
        visible_starts = {end: start for _, _, start, end in cells}
        for cell in _CELL_LINE_RE.finditer(normalized):
            if cell[3].startswith("="):
                end = visible_starts.get(cell.end(3), cell.end(3))
                visible[cell.start(3):end] = "|" * (end - cell.start(3))
        scan_text = "".join(visible)
    spans: list[tuple[int, int]] = []
    values: list[ExactValueHit] = []

    def add(kind: str, raw: str, start: int, end: int, canonical: dict,
            amount: Decimal | None = None, currency: str | None = None) -> None:
        values.append(ExactValueHit(kind=kind, raw_text=raw, start=start, end=end,
                                    canonical=canonical, amount=amount, currency=currency))
        spans.append((start, end))

    for match in _DATE_RE.finditer(scan_text):
        try:
            iso = date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            continue
        if not _overlaps(spans, match.start(), match.end()):
            add(DATE_KIND, text[match.start():match.end()], match.start(), match.end(), {"date": iso})

    for match in _AMOUNT_RE.finditer(scan_text):
        try:
            amount, currency = _amount_from_match(match)
        except (InvalidOperation, ValueError):
            continue
        if currency is None or _overlaps(spans, match.start(), match.end()):
            continue
        if headers and row_currencies and any(
            start <= match.start() < end and amount_column_header(headers.get(column, ""))
            for column, _, start, end in cells
        ) and row_currencies != {currency}:
            continue
        add(AMOUNT_KIND, text[match.start():match.end()], match.start(), match.end(),
            {"value": str(amount), "currency": currency}, amount=amount, currency=currency)

    if cells:
        _extract_tabular_cell_amounts(text, normalized, cells, headers, spans, add)

    for match in _IDENTIFIER_RE.finditer(scan_text):
        if _overlaps(spans, match.start(), match.end()):
            continue
        add(IDENTIFIER_KIND, text[match.start():match.end()], match.start(), match.end(),
            {"value": match.group(0)})

    return values


def parse_tabular_currency(cell_val: str) -> str | None:
    """``'=C2 => CNY'`` / ``'人民币'`` → 币种代码；不是币种单元格则为 ``None``。"""
    text = cell_val.strip()
    if "=>" in text:
        text = text.rsplit("=>", 1)[-1].strip()
    return _TABULAR_CURRENCIES.get(text.upper()) or _TABULAR_CURRENCIES.get(text)


def amount_column_header(value: str) -> bool:
    name = value.casefold()
    if any(term in name for term in ("编号", "账号", "尾号", "比例", "税率", "日期", "数量")):
        return False
    return any(term in name for term in (
        "金额", "价款", "amount", "实际支付", "实际收到", "实收", "实付",
    ))


def currency_column_header(value: str) -> bool:
    return value.strip().casefold() in {"币种", "币别", "结算币种", "交易币种", "货币", "currency", "currency code"}


def header_currencies(headers, cells) -> set[str]:
    if not headers:
        return set()
    return {currency for column, value in cells
            if currency_column_header(headers.get(column, ""))
            and (currency := parse_tabular_currency(value)) is not None}


def _extract_tabular_cell_amounts(
    text: str, normalized: str, cells: list[tuple[str, str, int, int]],
    headers: dict[str, str] | None, spans: list[tuple[int, int]], add: Callable[..., None],
) -> None:
    if len(header_currencies(headers, ((column, normalized[start:end])
                                       for column, _, start, end in cells))) > 1:
        return
    used_cell_indices: set[int] = set()
    for c_idx, (column, row, start, end) in enumerate(cells):
        currency = parse_tabular_currency(normalized[start:end])
        if currency is None or (headers and not currency_column_header(headers.get(column, ""))):
            continue
        candidates = []
        neighbors = range(len(cells)) if headers else (c_idx - 1, c_idx + 1)
        for n_idx in neighbors:
            if not (0 <= n_idx < len(cells)) or n_idx in used_cell_indices:
                continue
            n_column, n_row, n_start, n_end = cells[n_idx]
            if n_row != row or (headers and not amount_column_header(headers.get(n_column, ""))):
                continue
            number = normalized[n_start:n_end].strip()
            if not _TABULAR_NUM_RE.fullmatch(number):
                continue
            if _overlaps(spans, n_start, n_end):
                continue
            has_money_format = "." in number or "," in number
            if not headers and not has_money_format and len(cells) > 2:
                continue
            candidates.append((n_idx, n_start, n_end, number))
        if len(candidates) != 1:
            continue
        chosen_idx, num_start, num_end, number = candidates[0]
        amount = Decimal(number.replace(",", ""))
        if headers:
            heading = headers.get(cells[chosen_idx][0], "").translate(_WIDTH_MAP)
            if re.search(r"(?:\(|单位\s*:?\s*)\s*万", heading) or "万元" in heading:
                amount *= Decimal(10000)
        used_cell_indices.add(chosen_idx)
        add(AMOUNT_KIND, text[num_start:num_end], num_start, num_end,
            {"value": str(amount), "currency": currency}, amount=amount, currency=currency)


def group_amounts(hits: list[ExactValueHit]) -> dict[str, dict[str, Any]]:
    """按币种汇总金额（**绝不跨币种相加**）。"""
    totals: dict[str, dict[str, Any]] = {}
    for hit in hits:
        if hit.kind != AMOUNT_KIND or hit.amount is None or hit.currency is None:
            continue
        bucket = totals.setdefault(hit.currency, {"currency": hit.currency,
                                                "total": Decimal(0), "count": 0})
        bucket["total"] += hit.amount
        bucket["count"] += 1
    return {
        currency: {"currency": currency, "total": str(bucket["total"]),
                   "count": bucket["count"]}
        for currency, bucket in sorted(totals.items())
    }


def group_dates(hits: list[ExactValueHit]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for hit in hits:
        if hit.kind != DATE_KIND:
            continue
        iso = str(hit.canonical.get("date", ""))
        if iso:
            counts[iso] = counts.get(iso, 0) + 1
    return dict(sorted(counts.items()))
