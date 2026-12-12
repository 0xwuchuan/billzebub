"""Read-only statement field probe.

Runs each configured adapter's ``extract()`` on PDF files and prints, per card,
which fields were found plus their dates and amounts. It opens the PDFs for
reading only: no database, no inbox, no artifact store, nothing written. It
prints no transaction rows, descriptions, card numbers beyond the last four
digits, or file contents.

    python -m billzebub.statement_probe [--account LAST4] [--sibling FILE.pdf ...] \\
        [--password-env NAME] FILE.pdf [FILE.pdf ...]

``--sibling`` names another card's statement from the same cycle. A card whose statement
prints no statement date (Citi 7045) then takes its real statement date, period and
minimum from it, as the worker does, and the line reports ``statement_date_source``.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import SecretStr

from billzebub.statement_adapters import configured_statement_adapters
from billzebub.statement_adapters.log_once import drop_repeats, once_per_call
from billzebub.statement_extraction import (
    SiblingSource,
    StatementAdapterError,
    StatementCandidate,
    link_to_sibling,
)

_LOGGER = logging.getLogger(__name__)
drop_repeats(_LOGGER)

_FIELDS = (
    "statement_date",
    "period_start",
    "period_end",
    "payment_due_date",
    "minimum_due",
    "amount_to_pay",
    "amount_past_due",
    "opening_balance_text",
    "closing_balance_text",
)


def parser() -> argparse.ArgumentParser:
    argument_parser = argparse.ArgumentParser(
        prog="python -m billzebub.statement_probe",
        description="Read-only: print per-card statement fields found by each adapter.",
    )
    argument_parser.add_argument("files", nargs="+", type=Path, help="statement PDF files")
    argument_parser.add_argument(
        "--account",
        metavar="LAST4",
        help="configured card last4, for statements that print no card number (Citi)",
    )
    argument_parser.add_argument(
        "--sibling",
        metavar="FILE.pdf",
        action="append",
        default=[],
        type=Path,
        help="another card's statement from the same cycle, read to fill a missing statement date",
    )
    argument_parser.add_argument(
        "--password-env",
        metavar="NAME",
        help="environment variable holding the PDF password; never printed",
    )
    return argument_parser


def format_candidate(candidate: StatementCandidate, source: str = "printed") -> str:
    parts = [f"card=****{candidate.account_identifier}"]
    missing = []
    for field in _FIELDS:
        value = getattr(candidate, field)
        label = field.removesuffix("_text")
        if value is None:
            missing.append(label)
            parts.append(f"{label}=-")
        else:
            parts.append(f"{label}={value}")
    parts.append(f"statement_date_source={source}")
    parts.append(f"rows={candidate.candidate_row_count}")
    parts.append(f"missing={','.join(missing) if missing else 'none'}")
    return "  " + " ".join(parts)


@once_per_call
def probe_file(
    path: Path,
    passwords: tuple[SecretStr, ...],
    account: str | None,
    siblings: Sequence[SiblingSource] = (),
) -> list[str]:
    output = [f"file={path.name}"]
    errors: list[str] = []
    for adapter in configured_statement_adapters():
        try:
            identifiers = adapter.discover_account_identifiers(path, passwords)
        except StatementAdapterError as error:
            if account is None:
                errors.append(f"{adapter.key}:{error.code}")
                continue
            identifiers = (account,)
        cards: list[str] = []
        accepted = False
        for identifier in identifiers:
            try:
                candidate = adapter.extract(path, passwords, expected_account_identifier=identifier)
            except StatementAdapterError as error:
                cards.append(f"  card=****{identifier} error={error.code}")
                errors.append(f"{adapter.key}:{error.code}")
                continue
            accepted = True
            link = link_to_sibling(adapter, candidate, siblings)
            candidate = link.candidate
            if link.source is not None:
                source = f"sibling({link.source.label})"
            elif candidate.statement_date_derived:
                source = "derived"
                _LOGGER.warning(
                    "sibling statements disagree; statement_date derived from payment_due_date"
                    if link.ambiguous
                    else "statement_date derived from payment_due_date; no sibling statement linked"
                )
            else:
                source = "printed"
            cards.append(format_candidate(candidate, source))
        if accepted:
            return [*output, f" adapter={adapter.version} cards={len(identifiers)}", *cards]
    return [*output, f" no adapter accepted this file ({'; '.join(errors)})"]


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format="  warning: %(message)s")
    secret = os.environ.get(arguments.password_env) if arguments.password_env else None
    passwords = (SecretStr(secret),) if secret else ()
    siblings = [SiblingSource(path, passwords, path.name) for path in arguments.sibling]
    for path in arguments.files:
        for line in probe_file(path, passwords, arguments.account, siblings):
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
