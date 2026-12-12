"""Optional payment labels shared by statement adapters; never cycle anchors.

These fields are informational: an ambiguous or inconsistent label leaves the
field null and logs the field name only, so it can never fail an extraction
that would otherwise be accepted.

Real statements print a label in one of four shapes, all handled here:

* ``Label value`` on one line (``MINIMUM PAYMENT: S$25.00``);
* a header line of labels followed by one value row, left to right
  (``Minimum Payment   Due Date`` then ``55.00   20 Feb 2026``);
* stacked labels followed by stacked values in the same order;
* a lone label with its value on the next line.

Matching is case-insensitive. A label only counts when nothing but other
labels, values and currency marks precede it on the line, so prose such as
``pay the minimum payment by the payment Due Date`` and prefixed variants such
as ``Monthly Minimum Payment`` never match.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from billzebub.statement_adapters.log_once import drop_repeats

logger = logging.getLogger(__name__)
drop_repeats(logger)

ValueKind = Literal["date", "amount"]

_MONTH_NUMBERS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
    r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DATE_TOKEN = re.compile(
    rf"(?<![\w/])(?:"
    rf"(?P<dmy>\d{{1,2}}[\s-]+{_MONTH}\.?,?[\s-]+\d{{4}})"
    rf"|(?P<mdy>{_MONTH}\.?\s+\d{{1,2}},?\s+\d{{4}})"
    rf"|(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})"
    rf"|(?P<num>\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{4}})"
    rf")(?![\w/])",
    re.IGNORECASE,
)
_AMOUNT_TOKEN = re.compile(
    r"(?<![\w.,])(?P<open>\(\s*)?(?:(?:S\$|SGD|\$)\s*)?(?P<number>\d{1,3}(?:,\d{3})+\.\d{2}|\d+\.\d{2})"
    r"(?!\d)(?P<close>\s*\))?(?:\s*(?P<polarity>CR|DR|DB)\b)?",
    re.IGNORECASE,
)
_CURRENCY_NOISE = re.compile(r"\(\s*S\$\s*\)|\bS\$|\bSGD\b|\$|\bCR\b|\bDR\b|\bDB\b", re.IGNORECASE)

# Labels that can share a table header or a line with the one being read.
# They exist so one label's value is never read from another label's column.
_KNOWN_LABELS: tuple[tuple[str, ValueKind, int], ...] = (
    (r"statement\s+date", "date", 1),
    (r"(?:payment\s+)?due\s+date", "date", 1),
    (r"please\s+pay\s+by", "date", 1),
    (r"(?:statement|billing)\s+(?:period|cycle)", "date", 2),
    (r"(?:total\s+)?minimum\s+(?:payment|amount)(?:\s+due)?", "amount", 1),
    (r"amount\s+to\s+pay", "amount", 1),
    (r"(?:total\s+)?amount\s+(?:due|past\s+due)", "amount", 1),
    (r"(?:new|previous|current|outstanding|total)\s+balance", "amount", 1),
    (r"(?:total\s+)?credit\s+limit", "amount", 1),
    (r"available\s+(?:credit|limit)(?:\s+limit)?", "amount", 1),
    (r"payment\s+amount", "amount", 1),
    (r"grand\s+total", "amount", 1),
)
_LABEL_PATTERN = re.compile(
    "|".join(
        f"(?P<l{index}>{pattern})" for index, (pattern, _kind, _width) in enumerate(_KNOWN_LABELS)
    ),
    re.IGNORECASE,
)
_PREFIX_NOISE = re.compile(r"\btotal\b|[\s:|()$\-\u2013\u2014]|\bsgd\b|\bs\$", re.IGNORECASE)
_MAX_HEADER_WORDS = 8
_COLUMN_GAP = re.compile(r"\s{2,}$")
_COLUMN_SLACK = 12
_TRAILING_TOTAL = re.compile(r"\btotal\s+$", re.IGNORECASE)
# A printed blank (--- or a dash) means "no value", not "look further down the page".
_BLANK_VALUE = re.compile(r"^[\s:]*(?:-{2,}|[\u2014\u2013\u2015])\s*$")
_MAX_VALUE_ROWS = 3
_MAX_ROW_SEARCH = 8


def _label_shape(match: re.Match[str]) -> tuple[ValueKind, int]:
    for index, (_pattern, kind, width) in enumerate(_KNOWN_LABELS):
        if match.group(f"l{index}") is not None:
            return kind, width
    return "amount", 1


def parse_date_token(text: str) -> date | None:
    """Parse a printed date; return None rather than guess."""
    stripped = text.strip().replace(",", " ").replace(".", " ")
    iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", stripped)
    if iso is not None:
        return _calendar_date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
    numeric = re.fullmatch(r"(\d{1,2})[/ -](\d{1,2})[/ -](\d{4})", stripped)
    if numeric is not None:
        return _calendar_date(int(numeric.group(3)), int(numeric.group(2)), int(numeric.group(1)))
    parts = re.split(r"[\s-]+", stripped)
    if len(parts) != 3:
        return None
    if parts[0].isdigit() and parts[2].isdigit():
        day_text, month_text, year_text = parts
    elif parts[1].isdigit() and parts[2].isdigit():
        month_text, day_text, year_text = parts
    else:
        return None
    month = _MONTH_NUMBERS.get(month_text[:3].casefold())
    if month is None:
        return None
    return _calendar_date(int(year_text), month, int(day_text))


def _calendar_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _amount_value(match: re.Match[str]) -> Decimal:
    amount = Decimal(match.group("number").replace(",", ""))
    parenthesized = match.group("open") is not None and match.group("close") is not None
    if parenthesized or (match.group("polarity") or "").upper() == "CR":
        return -amount
    return amount


@dataclass(frozen=True, slots=True)
class _Token:
    value: date | Decimal
    start: int
    end: int

    @property
    def center(self) -> float:
        return (self.start + self.end) / 2


def _token_spans(text: str, kind: ValueKind) -> list[_Token]:
    found: list[_Token] = []
    if kind == "date":
        for match in _DATE_TOKEN.finditer(text):
            parsed = parse_date_token(match.group(0))
            if parsed is not None:
                found.append(_Token(parsed, match.start(), match.end()))
        return found
    masked = _DATE_TOKEN.sub(lambda match: " " * len(match.group(0)), text)
    return [
        _Token(_amount_value(match), match.start(), match.end())
        for match in _AMOUNT_TOKEN.finditer(masked)
    ]


def _tokens(text: str, kind: ValueKind) -> list[date | Decimal]:
    return [token.value for token in _token_spans(text, kind)]


def _has_values(line: str) -> bool:
    return _DATE_TOKEN.search(line) is not None or _AMOUNT_TOKEN.search(line) is not None


def _is_value_row(line: str) -> bool:
    """True when a line is only values: dates, amounts, currency marks, dashes."""
    if not _has_values(line):
        return False
    remainder = _AMOUNT_TOKEN.sub(" ", _DATE_TOKEN.sub(" ", line))
    remainder = _CURRENCY_NOISE.sub(" ", remainder)
    return re.sub(r"[\s:|()\-\u2013\u2014.]", "", remainder) == ""


def _is_header_row(line: str) -> bool:
    if _has_values(line) or _LABEL_PATTERN.search(line) is None:
        return False
    leftover = _LABEL_PATTERN.sub(" ", line)
    leftover = _CURRENCY_NOISE.sub(" ", leftover)
    words = re.findall(r"[A-Za-z]+", leftover)
    return len(words) <= _MAX_HEADER_WORDS


def _clean_prefix(prefix: str) -> str:
    remainder = _LABEL_PATTERN.sub(" ", _AMOUNT_TOKEN.sub(" ", _DATE_TOKEN.sub(" ", prefix)))
    return _PREFIX_NOISE.sub("", remainder)


@dataclass(frozen=True, slots=True)
class _Occurrence:
    line_index: int
    match: re.Match[str]


def _occurrences(lines: list[str], label: str) -> list[_Occurrence]:
    """Label hits that are a label, not a word inside a sentence.

    Layout text puts unrelated columns on one baseline, so a label may follow
    other text when a gap of two or more spaces separates it. A single space
    means prose (``Monthly Minimum Payment``, ``pay the minimum payment``).
    """
    pattern = re.compile(label, re.IGNORECASE)
    found = []
    for index, line in enumerate(lines):
        for match in pattern.finditer(line):
            prefix = _TRAILING_TOTAL.sub("", line[: match.start()])
            if _clean_prefix(prefix) == "" or _COLUMN_GAP.search(prefix) is not None:
                found.append(_Occurrence(index, match))
    return found


def _same_line_values(line: str, end: int, kind: ValueKind) -> list[date | Decimal]:
    tail = line[end:]
    next_label = _LABEL_PATTERN.search(tail)
    segment = tail[: next_label.start()] if next_label is not None else tail
    return _tokens(segment, kind)


@dataclass(frozen=True, slots=True)
class _Column:
    line_index: int
    start: int
    end: int
    width: int

    @property
    def center(self) -> float:
        return (self.start + self.end) / 2


def _header_columns(
    lines: list[str],
    occurrence: _Occurrence,
    kind: ValueKind,
    width: int,
) -> tuple[int, list[_Column], _Column] | None:
    """The header group around a label: its last line, same-kind columns, and its own column."""
    first = last = occurrence.line_index
    while first > 0 and _is_header_row(lines[first - 1]):
        first -= 1
    while last + 1 < len(lines) and _is_header_row(lines[last + 1]):
        last += 1
    columns: list[_Column] = []
    for line_index in range(first, last + 1):
        for found in _LABEL_PATTERN.finditer(lines[line_index]):
            found_kind, found_width = _label_shape(found)
            if found_kind == kind:
                columns.append(_Column(line_index, found.start(), found.end(), found_width))
    own = _Column(occurrence.line_index, occurrence.match.start(), occurrence.match.end(), width)
    matching = [column for column in columns if column == own]
    if matching:
        own = matching[0]
    else:
        # The caller's label regex may be narrower or wider than the known label.
        overlapping = [
            column
            for column in columns
            if column.line_index == own.line_index
            and column.start < own.end
            and own.start < column.end
        ]
        if len(overlapping) != 1:
            return None
        own = overlapping[0]
    return last, columns, own


def _assigned(tokens: list[_Token], columns: list[_Column], own: _Column) -> list[_Token]:
    """Tokens whose nearest header column is ``own``.

    Layout text keeps each value under its header, offset a little either way, so
    the nearest header centre owns the token. A value row with a blank cell
    therefore never shifts another column's value into this one.
    """
    owned = [
        token
        for token in tokens
        if min(columns, key=lambda column: abs(column.center - token.center)) is own
    ]
    if len(columns) > 1:
        slack = max(own.end - own.start, 12) + _COLUMN_SLACK
        owned = [token for token in owned if abs(own.center - token.center) <= slack]
    return owned


def _value_rows(lines: list[str], last: int) -> list[str]:
    rows: list[str] = []
    row_index = last + 1
    blank_run = 0
    while row_index < len(lines) and len(rows) < _MAX_VALUE_ROWS:
        line = lines[row_index]
        if not line.strip() and blank_run < 1 and not rows:
            blank_run += 1
            row_index += 1
            continue
        if not _is_value_row(line):
            break
        rows.append(line)
        row_index += 1
    return rows


def _aligned_values(
    lines: list[str],
    occurrence: _Occurrence,
    kind: ValueKind,
    width: int,
) -> list[date | Decimal]:
    """Read a label's values from the value rows under a header row or stacked labels."""
    header = _header_columns(lines, occurrence, kind, width)
    if header is None:
        return []
    last, columns, own = header
    tokens = [token for row in _value_rows(lines, last) for token in _token_spans(row, kind)]
    owned = _assigned(tokens, columns, own)
    if len(owned) != width:
        return []
    return [token.value for token in owned]


def row_amount(
    lines: list[str],
    label: str,
    row_pattern: re.Pattern[str],
    any_row_pattern: re.Pattern[str] | None = None,
) -> tuple[Decimal | None, bool]:
    """The ``label`` column of the table row matching ``row_pattern``.

    Returns the amount, and whether the table had any row matching
    ``any_row_pattern`` (another card's row), so a caller can tell "this card has no
    value" from "no per-card table". Values are placed by column, so a blank
    cell in the row never shifts a neighbour's amount into this column.
    """
    found: set[Decimal] = set()
    saw_other_row = False
    for occurrence in _occurrences(lines, label):
        if _same_line_values(lines[occurrence.line_index], occurrence.match.end(), "amount"):
            continue
        header = _header_columns(lines, occurrence, "amount", 1)
        if header is None:
            continue
        last, columns, own = header
        for row_index in range(last + 1, min(len(lines), last + 1 + _MAX_ROW_SEARCH)):
            line = lines[row_index]
            if any_row_pattern is not None and any_row_pattern.search(line) is not None:
                saw_other_row = True
            if row_pattern.search(line) is None:
                continue
            owned = _assigned(_token_spans(line, "amount"), columns, own)
            if len(owned) == 1 and isinstance(owned[0].value, Decimal):
                found.add(owned[0].value)
            break
    return (next(iter(found)) if len(found) == 1 else None), saw_other_row


def _occurrence_values(
    lines: list[str], occurrence: _Occurrence, kind: ValueKind, width: int
) -> list[date | Decimal]:
    line = lines[occurrence.line_index]
    same_line = _same_line_values(line, occurrence.match.end(), kind)
    if len(same_line) >= width:
        return same_line[:width]
    if _BLANK_VALUE.search(line[occurrence.match.end() :]) is not None:
        return []
    return _aligned_values(lines, occurrence, kind, width)


def labeled_values(
    lines: list[str],
    label: str,
    kind: ValueKind,
) -> list[date | Decimal]:
    """Every value printed for ``label``, in document order."""
    values: list[date | Decimal] = []
    for occurrence in _occurrences(lines, label):
        found = _occurrence_values(lines, occurrence, kind, 1)
        if found:
            values.append(found[0])
    return values


def labeled_date_ranges(lines: list[str], label: str) -> list[tuple[date, date]]:
    """Every ``start - end`` date range printed for ``label``, in document order."""
    ranges: list[tuple[date, date]] = []
    for occurrence in _occurrences(lines, label):
        found = _occurrence_values(lines, occurrence, "date", 2)
        if len(found) == 2 and isinstance(found[0], date) and isinstance(found[1], date):
            ranges.append((found[0], found[1]))
    return ranges


def label_present(lines: list[str], label: str) -> bool:
    return bool(_occurrences(lines, label))


def optional_due_date(
    lines: list[str],
    label: str,
    *,
    after: date | None = None,
    within_days: int = 62,
) -> date | None:
    """The due date printed for ``label``; null when absent, ambiguous or implausible.

    ``after`` is the statement date: a due date is later than it and within
    ``within_days``. A printed date outside that window is another date, not
    the due date, so it is dropped with a field-only warning.
    """
    dates = {value for value in labeled_values(lines, label, "date") if isinstance(value, date)}
    if after is not None:
        plausible = {d for d in dates if after < d <= after + timedelta(days=within_days)}
        if dates and not plausible:
            logger.warning("statement payment_due_date outside the statement cycle; ignoring it")
        dates = plausible
    if len(dates) > 1:
        logger.warning("statement payment_due_date ambiguous; leaving it null")
        return None
    return next(iter(dates), None)


def optional_amount(lines: list[str], label: str, field: str) -> Decimal | None:
    amounts = {
        value for value in labeled_values(lines, label, "amount") if isinstance(value, Decimal)
    }
    if len(amounts) > 1:
        logger.warning("statement %s ambiguous; leaving it null", field)
        return None
    return next(iter(amounts), None)


def check_balance(balance: str, other: Decimal | None) -> None:
    """Warn when a secondary total label disagrees with the parsed card balance."""
    if other is not None and Decimal(balance) != other:
        logger.warning("statement secondary balance label differs from closing_balance")


__all__ = [
    "check_balance",
    "label_present",
    "labeled_date_ranges",
    "labeled_values",
    "optional_amount",
    "optional_due_date",
    "parse_date_token",
    "row_amount",
]
