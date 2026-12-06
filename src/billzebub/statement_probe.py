"""Read-only statement field probe.

Runs each configured adapter's ``extract()`` on PDF files and prints, per card,
which fields were found plus their dates and amounts. It opens the PDFs for
reading only: no database, no inbox, no artifact store, nothing written. It
prints no transaction rows, descriptions, card numbers beyond the last four
digits, or file contents.

    python -m billzebub.statement_probe [--password-env NAME] FILE.pdf [FILE.pdf ...]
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
from billzebub.statement_extraction import StatementAdapterError, StatementCandidate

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
        "--password-env",
        metavar="NAME",
        help="environment variable holding the PDF password; never printed",
    )
    return argument_parser


def format_candidate(candidate: StatementCandidate) -> str:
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
    parts.append(f"rows={candidate.candidate_row_count}")
    parts.append(f"missing={','.join(missing) if missing else 'none'}")
    return "  " + " ".join(parts)


def probe_file(path: Path, passwords: tuple[SecretStr, ...], account: str | None) -> list[str]:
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
            cards.append(format_candidate(candidate))
        if accepted:
            return [*output, f" adapter={adapter.version} cards={len(identifiers)}", *cards]
    return [*output, f" no adapter accepted this file ({'; '.join(errors)})"]


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format="  warning: %(message)s")
    secret = os.environ.get(arguments.password_env) if arguments.password_env else None
    passwords = (SecretStr(secret),) if secret else ()
    for path in arguments.files:
        for line in probe_file(path, passwords, arguments.account):
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
