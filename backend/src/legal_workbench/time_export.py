"""工时导出格式化层（纯函数，不依赖数据库与会话）。

导出只负责把已经取好的工时行渲染成可下载的字节流，业务口径固定在这里：

- 金额小计 = 时长 × 费率标准，取整方式 ``ROUND_HALF_UP``（两位小数），
  不用银行家舍入；行内已带 ``fee_amount`` 时以它为准（快照优先）。
- 费率标准与金额小计按行给出，紧邻的 ``币种`` 列说明该行计价币种。格式化层
  只渲染行里带来的币种；旧调用不传时留空，不自行补默认币种（旧条目回落到
  默认费率及其币种由导出服务 ``time_entries`` 决定）。
- 文本一律经 :func:`sanitize_csv_cell` 消毒：以 ``=`` ``+`` ``-`` ``@``
  ``\\t`` ``\\r`` 开头（含去掉前导空白后开头）的文本加前导单引号，
  Excel/WPS 会按文本处理而不执行公式；``Decimal``/``int`` 等真实数值
  正常渲染，负数金额不会被误判为公式。
- 默认 CSV 带 UTF-8 BOM，Excel 打开中文表头不乱码。
"""
from __future__ import annotations

import csv
import io
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

__all__ = [
    "CSV_MEDIA_TYPE",
    "GenericCsvTimeFormatter",
    "TimeSheetFormatter",
    "UTF8_BOM",
    "format_time_entries",
    "sanitize_csv_cell",
]

UTF8_BOM = b"\xef\xbb\xbf"
CSV_MEDIA_TYPE = "text/csv; charset=utf-8"

#: 会被表格软件当成公式起点的字符。制表符与回车也算：部分实现会先剥掉再解析。
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
#: CSV 中合法出现的控制空白，原样保留；其余 C0 控制符与 DEL 视为非法。
_ALLOWED_CONTROLS = frozenset("\t\n\r")
_CENT = Decimal("0.01")


def _is_illegal_control(character: str) -> bool:
    code = ord(character)
    return (code < 0x20 or code == 0x7F) and character not in _ALLOWED_CONTROLS


def _strip_controls(text: str) -> str:
    """去掉首尾非法控制字符（只削两端，不动正文）。"""
    start, end = 0, len(text)
    while start < end and _is_illegal_control(text[start]):
        start += 1
    while end > start and _is_illegal_control(text[end - 1]):
        end -= 1
    return text[start:end]


def _looks_like_formula(text: str) -> bool:
    return text.startswith(_FORMULA_PREFIXES) or text.lstrip().startswith(_FORMULA_PREFIXES)


def sanitize_csv_cell(value: object) -> str:
    """把任意值渲染成可安全写入 CSV 的单元格文本。

    - ``None`` → 空串；``Decimal`` 用普通十进制写法（不出科学计数法），
      ``int``/``float`` 直接输出，数值不加前导单引号——它们是数字不是公式。
    - 字符串先去掉首尾非法控制字符（保留 ``\\t`` ``\\n`` ``\\r``），再判断危险前缀。
      判断在「原文」「去前导空白」「去控制字符」三种形态上取并集，因此
      ``"\\x00=SUM(A1)"`` 削掉 NUL 后暴露出来的公式仍会被加引号。
    - 字符串口径统一按文本处理：``"-2.50"`` 也会加引号；需要真正的负数请传
      ``Decimal``/``int``（那时输出 ``-2.50``，Excel 按数字解析）。
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value, "f") if value.is_finite() else str(value)
    if isinstance(value, (int, float)):
        return str(value)
    text = _strip_controls(str(value))
    if _looks_like_formula(text) or _looks_like_formula(str(value)):
        return "'" + text
    return text


def _to_decimal(value: object) -> Decimal | None:
    """能确定是有限数字就返回 ``Decimal``，否则 ``None``（不猜、不吞成 0）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        number = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = Decimal(text)
        except InvalidOperation:
            return None
    else:
        return None
    return number if number.is_finite() else None


def _number_text(value: object) -> str:
    """数值列：可解析则两位小数，否则退回文本消毒（不静默丢弃原值）。"""
    number = _to_decimal(value)
    if number is None:
        return sanitize_csv_cell(value)
    return format(number.quantize(_CENT, rounding=ROUND_HALF_UP), "f")


def _fee_amount(row: Mapping[str, Any], hours: Decimal | None,
                rate: Decimal | None) -> Decimal | None:
    """金额小计：行内已算好的 ``fee_amount`` 优先，否则按时长 × 费率现算。"""
    explicit = _to_decimal(row.get("fee_amount"))
    if explicit is not None:
        return explicit
    if hours is None or rate is None:
        return None
    return hours * rate


@runtime_checkable
class TimeSheetFormatter(Protocol):
    """可替换的工时导出实现：返回 ``(内容字节, MIME 类型)``。"""

    def format(self, rows: Sequence[Mapping[str, Any]]) -> tuple[bytes, str]:
        """将工时行序列格式化为 ``(导出字节流, MIME 类型)`` 元组。"""
        ...


class GenericCsvTimeFormatter:
    """默认导出：Excel 友好的 UTF-8(BOM) CSV，中文表头，空记录只出表头。"""

    HEADERS: tuple[str, ...] = ("日期", "案件名称", "工作项", "时长(小时)", "来源",
                                "费率类别", "币种", "费率标准", "金额小计")
    #: 与 ``HEADERS`` 一一对应的行字段名（子类可整体替换）。
    KEYS: tuple[str, ...] = ("work_date", "case_name", "node_title", "hours", "source",
                             "rate_category", "currency", "rate_amount", "fee_amount")
    MEDIA_TYPE = CSV_MEDIA_TYPE

    def format(self, rows: Sequence[Mapping[str, Any]]) -> tuple[bytes, str]:
        """将工时记录渲染为带 UTF-8 BOM 的安全 CSV 字节流与对应 MIME 类型。"""
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(self.HEADERS)
        for row in rows:
            writer.writerow(self._cells(row))
        return UTF8_BOM + buffer.getvalue().encode("utf-8"), self.MEDIA_TYPE

    def _cells(self, row: Mapping[str, Any]) -> tuple[str, ...]:
        hours = _to_decimal(row.get("hours"))
        rate = _to_decimal(row.get("rate_amount"))
        return (
            sanitize_csv_cell(row.get("work_date")),
            sanitize_csv_cell(row.get("case_name")),
            sanitize_csv_cell(row.get("node_title")),
            _number_text(hours),
            sanitize_csv_cell(row.get("source")),
            sanitize_csv_cell(row.get("rate_category")),
            sanitize_csv_cell(row.get("currency")),
            _number_text(rate),
            _number_text(_fee_amount(row, hours, rate)),
        )


_DEFAULT_FORMATTERS: Mapping[str, TimeSheetFormatter] = {"csv": GenericCsvTimeFormatter()}


def format_time_entries(rows: Sequence[Mapping[str, Any]], *, fmt: str = "csv",
                        formatter: TimeSheetFormatter | None = None) -> tuple[bytes, str]:
    """渲染工时行；``formatter`` 显式给出时优先于 ``fmt``，未知格式抛 ``ValueError``。"""
    if formatter is not None:
        if not isinstance(formatter, TimeSheetFormatter):
            raise TypeError("formatter 须实现 format(rows) -> (content_bytes, media_type)")
        return formatter.format(rows)
    key = fmt.strip().lower() if isinstance(fmt, str) else ""
    chosen = _DEFAULT_FORMATTERS.get(key)
    if chosen is None:
        raise ValueError(
            f"不支持的工时导出格式：{fmt!r}；可用：{', '.join(sorted(_DEFAULT_FORMATTERS))}")
    return chosen.format(rows)
