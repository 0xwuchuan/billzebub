"""A Citi card that prints no statement date takes it from its sibling's statement."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pymupdf
import pytest
from sqlalchemy import select
from uuid6 import uuid7

from billzebub.artifact_capture import ArtifactArrivalInput, ArtifactCapture
from billzebub.artifacts import ContentAddressedStore
from billzebub.persistence.database import Database
from billzebub.persistence.models import Extraction, FinancialAccount
from billzebub.statement_adapters import configured_statement_adapters
from billzebub.statement_extraction import (
    ExtractionStatus,
    StatementAdapterRegistry,
    StatementExtraction,
)

Cell = tuple[float, float, str]
_DUE = "November 30, 2026"


def _write_cells(path: Path, pages: Sequence[Sequence[Cell]]) -> None:
    document = pymupdf.open()  # type: ignore[no-untyped-call]
    for cells in pages:
        page = document.new_page()
        for x, y, text in cells:
            page.insert_text((x, y), text, fontname="cour", fontsize=8)
    document.save(path)  # type: ignore[no-untyped-call]
    document.close()  # type: ignore[no-untyped-call]


def _sibling_pdf(path: Path, *, due: str = _DUE, rows: Sequence[str] = ("6421", "7045")) -> None:
    """Synthetic combined-bill page: summary dates, then one slip row per card."""
    cells: list[Cell] = [
        (309, 130, "Statement Date"),
        (447, 130, "November 5, 2026"),
        (309, 200, "Payment Due Date"),
        (447, 200, due),
        (61, 622, "CREDIT CARD NAME"),
        (165, 622, "ACCOUNT NUMBER"),
        (284, 622, "CURRENT BALANCE $"),
        (391, 622, "MINIMUM PAYMENT $"),
        (481, 622, "PAYMENT AMOUNT $"),
    ]
    values = {"6421": ("1000.00", "100.00"), "7045": ("1000.00", "50.00")}
    for index, last4 in enumerate(rows):
        y = 639 + 30 * index
        balance, minimum = values[last4]
        cells += [(154, y, f"111122223333{last4}"), (315, y, balance), (432, y, minimum)]
    card_page: list[Cell] = [
        (51, 109, "CITI REWARDS WORLD MASTERCARD 6421"),
        (417, 109, f"Payment Due Date: {due}"),
        (50, 125, "BALANCE PREVIOUS STATEMENT 900.00"),
        (54, 140, "DATE"),
        (109, 140, "DESCRIPTION"),
        (400, 140, "AMOUNT (SGD)"),
        (54, 163, "10 OCT"),
        (109, 163, "FICTIONAL BOOKSHOP"),
        (247, 163, "100.00"),
        (54, 300, "GRAND TOTAL | 1000.00"),
    ]
    _write_cells(path, [cells, card_page])


def _card_pdf(path: Path) -> None:
    """Synthetic 7045 statement: a due date on the page header and no statement date."""
    _write_cells(
        path,
        [
            [
                (51, 109, "CITI PREMIERMILES WORLD MASTERCARD 7045"),
                (417, 109, f"Payment Due Date: {_DUE}"),
                (50, 125, "BALANCE PREVIOUS STATEMENT 900.00"),
                (54, 140, "DATE"),
                (109, 140, "DESCRIPTION"),
                (400, 140, "AMOUNT (SGD)"),
                (54, 163, "10 OCT"),
                (109, 163, "FICTIONAL BOOKSHOP"),
                (247, 163, "100.00"),
                (54, 300, "GRAND TOTAL | 1000.00"),
            ]
        ],
    )


class _Setup:
    def __init__(self, database: Database, tmp_path: Path) -> None:
        self.database = database
        self.tmp_path = tmp_path
        self.store = ContentAddressedStore(tmp_path / "artifacts")
        self.accounts: dict[str, UUID] = {}
        for last4 in ("6421", "7045"):
            account_id: UUID = uuid7()
            self.accounts[last4] = account_id
            with database.transaction() as session:
                session.add(
                    FinancialAccount(
                        id=account_id,
                        slug=f"citi-{last4}",
                        display_name=f"Citi {last4}",
                        institution="citi",
                        kind="credit_card",
                        default_currency="SGD",
                        statement_adapter_key="citi-credit-card",
                        statement_account_identifier=last4,
                    )
                )
        self.extraction = StatementExtraction(
            database,
            self.store,
            StatementAdapterRegistry(configured_statement_adapters()),
            password_root=tmp_path / "statement-passwords",
        )

    def extract(self, last4: str, build: Callable[[Path], object], name: str) -> UUID:
        pdf = self.tmp_path / name
        build(pdf)  # type: ignore[operator]
        artifact = ArtifactCapture(self.store, self.database).capture_file(
            pdf,
            ArtifactArrivalInput(
                source_type="statement_inbox",
                media_type="application/pdf",
                received_at=datetime(2026, 12, 1, tzinfo=UTC),
                original_name=name,
            ),
        )
        outcome = self.extraction.extract(
            artifact_id=artifact.id, financial_account_id=self.accounts[last4]
        )
        assert outcome.status is ExtractionStatus.ACCEPTED, outcome.failure
        return outcome.extraction_id

    def stored(self, extraction_id: UUID) -> Extraction:
        with self.database.transaction() as session:
            row = session.scalar(select(Extraction).where(Extraction.id == extraction_id))
            assert row is not None
            session.expunge(row)
            return row


@pytest.mark.integration
def test_7045_takes_its_real_statement_date_period_and_minimum_from_the_6421_sibling(
    database: Database, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    setup = _Setup(database, tmp_path)
    sibling_id = setup.extract("6421", _sibling_pdf, "citi-6421.pdf")
    with caplog.at_level(logging.WARNING):
        card_id = setup.extract("7045", _card_pdf, "citi-7045.pdf")

    card = setup.stored(card_id)
    assert card.statement_date == card.period_end == date(2026, 11, 5)
    assert card.period_start == date(2026, 10, 6)
    assert card.payment_due_date == date(2026, 11, 30)
    assert card.minimum_due == Decimal("50.00")
    assert card.statement_identity is not None
    assert card.statement_identity.startswith("citi:2026-11-05:")
    assert card.validation_report["sibling_link"] == {
        "account_identifier": "6421",
        "extraction_id": str(sibling_id),
        "fields": ["statement_date", "period_start", "period_end", "minimum_due"],
    }
    assert not [r for r in caplog.records if "derived" in r.getMessage()]


@pytest.mark.integration
def test_7045_without_an_extracted_sibling_keeps_the_derived_date_and_warns(
    database: Database, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    setup = _Setup(database, tmp_path)
    with caplog.at_level(logging.WARNING):
        card_id = setup.extract("7045", _card_pdf, "citi-7045.pdf")

    card = setup.stored(card_id)
    assert card.statement_date == card.period_end == date(2026, 11, 30)
    assert card.minimum_due is None
    assert "sibling_link" not in card.validation_report
    messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert (
        messages.count("statement_date derived from payment_due_date; no sibling statement linked")
        == 1
    )


@pytest.mark.integration
def test_7045_ignores_a_sibling_statement_from_another_cycle(
    database: Database, tmp_path: Path
) -> None:
    setup = _Setup(database, tmp_path)
    setup.extract(
        "6421",
        lambda path: _sibling_pdf(path, due="December 30, 2026"),
        "citi-6421-december.pdf",
    )
    card = setup.stored(setup.extract("7045", _card_pdf, "citi-7045.pdf"))
    assert card.statement_date == date(2026, 11, 30)
    assert card.minimum_due is None


@pytest.mark.integration
def test_7045_stays_derived_when_the_sibling_slip_does_not_list_it(
    database: Database, tmp_path: Path
) -> None:
    setup = _Setup(database, tmp_path)
    setup.extract("6421", lambda path: _sibling_pdf(path, rows=("6421",)), "citi-6421-solo.pdf")
    card = setup.stored(setup.extract("7045", _card_pdf, "citi-7045.pdf"))
    assert card.statement_date == date(2026, 11, 30)
    assert card.minimum_due is None
