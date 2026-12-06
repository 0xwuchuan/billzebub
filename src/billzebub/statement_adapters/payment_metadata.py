"""Optional payment labels shared by statement adapters; never cycle anchors.

These fields are informational: an ambiguous or inconsistent label leaves the
field null and logs the field name only, so it can never fail an extraction
that would otherwise be accepted.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from decimal import Decimal

logger = logging.getLogger(__name__)

_DATE_FORMATS = (
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d %B, %Y",
    "%d %b, %Y",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%Y-%m-%d",
    "%d-%b-%Y",
)


def labeled_values(lines: list[str], label: str) -> list[str]:
    pattern = re.compile(rf"^\s*(?:{label})\s*:?\s*(.*?)\s*$", re.IGNORECASE)
    values = []
    for index, line in enumerate(lines):
        match = pattern.search(line)
        if match is None:
            continue
        value = match.group(1).strip()
        if not value and index + 1 < len(lines):
            value = lines[index + 1].strip()
        values.append(value)
    return values


def optional_due_date(lines: list[str], label: str) -> date | None:
    dates = set()
    for value in labeled_values(lines, label):
        for date_format in _DATE_FORMATS:
            try:
                parsed = datetime.strptime(value, date_format).date()  # noqa: DTZ007
            except ValueError:
                continue
            dates.add(parsed)
            break
    if len(dates) > 1:
        logger.warning("statement payment_due_date ambiguous; leaving it null")
        return None
    return next(iter(dates), None)


def optional_amount(lines: list[str], label: str, field: str) -> Decimal | None:
    amounts = set()
    for value in labeled_values(lines, label):
        match = re.fullmatch(
            r"(?:\(\s*S\$\s*\)|S\$|SGD|\$)?\s*(\(?\s*\d[\d,]*\.\d{2}\s*\)?)(?:\s*(CR|DR|DB))?",
            value,
            re.IGNORECASE,
        )
        if match is not None:
            amount = Decimal(re.sub(r"[^\d.]", "", match.group(1)))
            if match.group(1).strip().startswith("(") or (match.group(2) or "").upper() == "CR":
                amount = -amount
            amounts.add(amount)
    if len(amounts) > 1:
        logger.warning("statement %s ambiguous; leaving it null", field)
        return None
    return next(iter(amounts), None)


def check_balance(balance: str, other: Decimal | None) -> None:
    """Warn when a secondary total label disagrees with the parsed card balance."""
    if other is not None and Decimal(balance) != other:
        logger.warning("statement secondary balance label differs from closing_balance")
