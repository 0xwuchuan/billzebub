"""Payment fields on real statement layouts, rebuilt from synthetic cells.

Real PDFs put labels in table headers and in columns beside unrelated text, and
Monopoly reads them as ``pdftotext -layout`` lines. Each fixture here places
invented cells at the x positions the live layouts use (digits, names and dates
are made up; no real statement data is kept), so ``pdftotext`` reproduces the
same column structure.
"""

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest

from billzebub.statement_adapters.citi import citi_credit_card_adapter
from billzebub.statement_adapters.dbs import dbs_credit_card_adapter
from billzebub.statement_adapters.payment_metadata import (
    labeled_values,
    optional_amount,
    optional_due_date,
)
from billzebub.statement_adapters.uob import uob_credit_card_adapter
from billzebub.statement_extraction import (
    SiblingSource,
    StatementCandidate,
    StatementExtraction,
    link_to_sibling,
)
from billzebub.statement_probe import main as probe_main

Cell = tuple[float, float, str]


def _write_cells(path: Path, pages: Sequence[Sequence[Cell]]) -> None:
    document = pymupdf.open()  # type: ignore[no-untyped-call]
    for cells in pages:
        page = document.new_page()
        for x, y, text in cells:
            page.insert_text((x, y), text, fontname="cour", fontsize=8)
    document.save(path)  # type: ignore[no-untyped-call]
    document.close()  # type: ignore[no-untyped-call]


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


# --- UOB: combined statement, cards 4444 and 8888 -------------------------------------------


def _uob_pages(
    *,
    summary_due: str | None = "20 FEB 2026",
    slip_due: str | None = "20 FEB 2026",
    slip_table: bool = True,
    summary_table: bool = True,
) -> list[list[Cell]]:
    page1: list[Cell] = [
        (47, 100, "Statement Date 31 Jan 2026"),
        (54, 135, "SYNTHETIC HOLDER"),
        (380, 154, "Payment Summary"),
        (380, 167, "Amount to Pay"),
        (506, 167, "SGD 330.00"),
        (380, 180, "Minimum Payment"),
        (512, 180, "SGD 55.00"),
        (47, 192, "Credit Limit Statement"),
        (61, 217, "Summary"),
    ]
    if summary_due is not None:
        page1 += [(380, 192, "Due Date"), (504, 192, summary_due)]
    if summary_table:
        page1 += [
            (61, 234, "Card Name"),
            (152, 234, "Card Number"),
            (257, 234, "Name on Card"),
            (411, 234, "Amount to"),
            (503, 234, "Minimum"),
            (418, 243, "Pay SGD"),
            (488, 243, "Payment SGD"),
            (61, 256, "PREFERRED VISA"),
            (152, 256, "1111-2222-3333-4444"),
            (428, 256, "110.00"),
            (523, 256, "25.00"),
            (61, 277, "LADY'S CARD"),
            (152, 277, "5555-6666-7777-8888"),
            (428, 277, "220.00"),
            (523, 277, "30.00"),
            (421, 298, "330.00"),
            (518, 298, "55.00"),
        ]
    page1 += [
        (61, 330, "PREFERRED VISA"),
        (61, 339, "1111-2222-3333-4444"),
        (61, 350, "Description of Transaction Transaction Amount"),
        (61, 360, "PREVIOUS BALANCE 100.00"),
        (61, 370, "11 Jan 10 Jan FICTIONAL BOOKSHOP 10.00"),
        (61, 380, "TOTAL BALANCE FOR PREFERRED VISA 110.00"),
        (61, 390, "REWARDS POINTS"),
        (61, 420, "LADY'S CARD"),
        (61, 429, "5555-6666-7777-8888"),
        (61, 440, "Description of Transaction Transaction Amount"),
    ]
    page2: list[Cell] = [
        (61, 60, "PREVIOUS BALANCE 200.00"),
        (61, 70, "12 Jan 11 Jan FICTIONAL CAFE 20.00"),
        (61, 80, "TOTAL BALANCE FOR LADY'S CARD 220.00"),
        (61, 90, "REWARDS POINTS"),
        (61, 554, "Payment Advice"),
        (61, 570, "Please pay the minimum payment by the payment Due Date to avoid late charges."),
        (61, 616, "Please detach and send with cheque"),
    ]
    if slip_due is not None:
        page2.append((449, 616, f"Please pay by {slip_due}"))
    if slip_table:
        page2 += [
            (106, 644, "ACCOUNT NUMBERS"),
            (231, 644, "AMOUNT TO PAY"),
            (328, 644, "MINIMUM PAYMENT"),
            (440, 644, "PAYMENT AMOUNT"),
            (99, 663, "1111-2222-3333-4444"),
            (273, 663, "110.00"),
            (380, 663, "25.00"),
            (99, 680, "5555-6666-7777-8888"),
            (273, 680, "220.00"),
            (380, 680, "30.00"),
            (99, 697, "TOTAL"),
            (273, 697, "330.00"),
            (380, 697, "55.00"),
        ]
    return [page1, page2]


_UOB_CARDS = {
    "4444": (Decimal("25.00"), Decimal("110.00")),
    "8888": (Decimal("30.00"), Decimal("220.00")),
}


def _assert_uob_cards(pdf: Path, due: date | None = date(2026, 2, 20)) -> None:
    for last4, (minimum, balance) in _UOB_CARDS.items():
        candidate = uob_credit_card_adapter().extract(pdf, (), expected_account_identifier=last4)
        assert candidate.account_identifier == last4
        assert candidate.statement_date == candidate.period_end == date(2026, 1, 31)
        assert candidate.payment_due_date == due
        assert candidate.minimum_due == minimum
        assert candidate.closing_balance_text == str(balance)
        assert candidate.amount_to_pay == balance
        assert candidate.minimum_due not in {Decimal("55.00"), Decimal("330.00")}


def test_uob_due_date_in_the_summary_column_applies_to_both_cards(tmp_path: Path) -> None:
    pdf = tmp_path / "uob-columns.pdf"
    _write_cells(pdf, _uob_pages(slip_due=None))
    _assert_uob_cards(pdf)


def test_uob_slip_please_pay_by_is_the_due_date_fallback(tmp_path: Path) -> None:
    pdf = tmp_path / "uob-slip.pdf"
    _write_cells(pdf, _uob_pages(summary_due=None))
    _assert_uob_cards(pdf)


def test_uob_wrapped_summary_header_gives_per_card_minimums_without_the_slip(
    tmp_path: Path,
) -> None:
    pdf = tmp_path / "uob-summary-only.pdf"
    _write_cells(pdf, _uob_pages(slip_table=False))
    _assert_uob_cards(pdf)


def test_uob_prose_mentioning_due_date_is_not_a_label(tmp_path: Path) -> None:
    pdf = tmp_path / "uob-prose.pdf"
    _write_cells(pdf, _uob_pages(summary_due=None, slip_due=None))
    _assert_uob_cards(pdf, due=None)


def test_uob_due_date_not_after_the_statement_date_is_ignored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pdf = tmp_path / "uob-bad-due.pdf"
    _write_cells(pdf, _uob_pages(summary_due="20 JAN 2026", slip_due=None))
    with caplog.at_level(logging.WARNING, logger="billzebub.statement_adapters.payment_metadata"):
        _assert_uob_cards(pdf, due=None)
    assert any("payment_due_date" in message for message in _warnings(caplog))
    assert all("2026" not in message for message in _warnings(caplog))


# --- DBS: header row, values on the next line -----------------------------------------------


def _dbs_pages(*, due: str = "20 Feb 2026", minimum: str = "$25.00") -> list[list[Cell]]:
    page1: list[Cell] = [
        (70, 132, "SYNTHETIC HOLDER"),
        (450, 175, "DBS SYNTHETIC BANK"),
        (82, 222, "STATEMENT DATE"),
        (220, 222, "CREDIT LIMIT"),
        (335, 222, "MINIMUM PAYMENT"),
        (461, 222, "PAYMENT DUE DATE"),
        (95, 236, "31 Jan 2026"),
        (228, 236, "$5,000.00"),
        (361, 236, minimum),
        (479, 236, due),
        (60, 264, "Pay the Monthly Minimum Payment of $50.00 or 1% by the payment due date."),
        (70, 320, "CARD NUMBER 1111 2222 3333 4444"),
        (70, 330, "PREVIOUS BALANCE 100.00"),
        (70, 340, "DATE DESCRIPTION AMOUNT (S$)"),
        (70, 350, "10 Jan FICTIONAL BOOKSHOP 10.00"),
        (70, 360, "TOTAL: 110.00"),
    ]
    page2: list[Cell] = [
        (64, 607, "CARD"),
        (227, 607, "TOTAL OUTSTANDING"),
        (307, 607, "MINIMUM PAYMENT"),
        (227, 614, "BALANCE"),
        (65, 626, "DBS SYNTHETIC MASTERCARD"),
        (225, 626, "$"),
        (259, 626, "110.00"),
        (305, 626, "$"),
        (346, 626, "25.00."),
        (64, 722, "TOTAL"),
        (60, 739, "Monthly Minimum Payment"),
        (300, 739, "S$50.00"),
    ]
    return [page1, page2]


@pytest.mark.parametrize("due", ["20 Feb 2026", "20 FEB 2026"])
def test_dbs_due_date_and_minimum_come_from_their_header_columns(tmp_path: Path, due: str) -> None:
    pdf = tmp_path / "dbs-columns.pdf"
    _write_cells(pdf, _dbs_pages(due=due))
    candidate = dbs_credit_card_adapter().extract(pdf, ())
    assert candidate.account_identifier == "4444"
    assert candidate.statement_date == candidate.period_end == date(2026, 1, 31)
    assert candidate.payment_due_date == date(2026, 2, 20)
    assert candidate.minimum_due == Decimal("25.00")
    assert candidate.closing_balance_text == "110.00"


def test_dbs_monthly_minimum_payment_is_never_the_statement_minimum(tmp_path: Path) -> None:
    pages = _dbs_pages()
    pages[0] = [cell for cell in pages[0] if cell[0] != 335 and cell[0] != 361]
    pdf = tmp_path / "dbs-monthly-only.pdf"
    _write_cells(pdf, pages)
    candidate = dbs_credit_card_adapter().extract(pdf, ())
    assert candidate.minimum_due is None
    assert candidate.payment_due_date == date(2026, 2, 20)


def test_dbs_due_date_outside_the_cycle_is_ignored(tmp_path: Path) -> None:
    pdf = tmp_path / "dbs-bad-due.pdf"
    _write_cells(pdf, _dbs_pages(due="20 Dec 2025"))
    candidate = dbs_credit_card_adapter().extract(pdf, ())
    assert candidate.payment_due_date is None
    assert candidate.minimum_due == Decimal("25.00")


# --- Citi: 6421 combined bill summary, 7045 transaction pages only ---------------------------


def _citi_6421_pages(
    *,
    summary_minimum: bool = True,
    slip_rows: tuple[str, ...] = ("6421", "7045"),
) -> list[list[Cell]]:
    page1: list[Cell] = [
        (488, 67, "Citibank SYNTHETIC"),
        (309, 112, "YOUR BILL SUMMARY"),
        (54, 118, "SYNTHETIC ADDRESS 123456"),
        (309, 130, "Statement Date"),
        (447, 130, "November 5, 2026"),
        (54, 146, "(1234567)"),
        (309, 146, "Credit Limit"),
        (447, 146, "$8,000.00"),
        (309, 165, "Current Balance"),
        (447, 165, "$1,000.00"),
        (54, 194, "SYNTHETIC ADDRESS 654321"),
        (309, 200, "Payment Due Date"),
        (447, 200, "November 30, 2026"),
        (42, 284, "YOUR CITIBANK ACCOUNTS"),
        (223, 284, "CURRENT"),
        (307, 284, "AMOUNT"),
        (383, 284, "MINIMUM"),
        (223, 291, "BALANCE"),
        (303, 291, "PAST DUE"),
        (381, 291, "PAYMENT"),
        (42, 306, "CITI REWARDS WORLD MASTERCARD"),
        (222, 306, "1,000.00"),
        (318, 306, "0.00"),
        (391, 306, "100.00"),
        (44, 568, "PAYMENT SLIP"),
        (382, 595, "Statement Date: November 5, 2026"),
        (382, 605, "Payment Due Date: November 30, 2026"),
    ]
    if summary_minimum:
        page1 += [(54, 183, "SYNTHETIC ADDRESS"), (309, 183, "Total Minimum Payment")]
        page1.append((447, 183, "$150.00"))
    if slip_rows:
        page1 += [
            (61, 622, "CREDIT CARD NAME"),
            (165, 622, "ACCOUNT NUMBER"),
            (284, 622, "CURRENT BALANCE $"),
            (391, 622, "MINIMUM PAYMENT $"),
            (481, 622, "PAYMENT AMOUNT $"),
        ]
    row_values = {"6421": ("1000.00", "100.00"), "7045": ("500.00", "50.00")}
    for index, last4 in enumerate(slip_rows):
        y = 639 + 30 * index
        balance, minimum = row_values[last4]
        page1 += [
            (61, y, "CITI SYNTHETIC"),
            (154, y, f"111122223333{last4}"),
            (315, y, balance),
            (432, y, minimum),
            (61, y + 7, "WORLD MASTERCARD"),
        ]
    if slip_rows:
        page1 += [(61, 755, "TOTAL FOR THE ACCOUNTS"), (315, 755, "1500.00"), (427, 755, "150.00")]
    page2: list[Cell] = [
        (51, 109, "CITI REWARDS WORLD MASTERCARD 6421"),
        (417, 109, "Payment Due Date: November 30, 2026"),
        (50, 125, "BALANCE PREVIOUS STATEMENT 900.00"),
        (54, 140, "DATE"),
        (109, 140, "DESCRIPTION"),
        (400, 140, "AMOUNT (SGD)"),
        (54, 163, "10 OCT"),
        (109, 163, "FICTIONAL BOOKSHOP"),
        (247, 163, "100.00"),
        (54, 300, "GRAND TOTAL | 1000.00"),
    ]
    return [page1, page2]


def test_citi_6421_minimum_comes_from_its_own_payment_slip_row(tmp_path: Path) -> None:
    pdf = tmp_path / "citi-6421.pdf"
    _write_cells(pdf, _citi_6421_pages())
    candidate = citi_credit_card_adapter().extract(pdf, (), expected_account_identifier="6421")
    assert candidate.account_identifier == "6421"
    assert candidate.statement_date == candidate.period_end == date(2026, 11, 5)
    assert candidate.payment_due_date == date(2026, 11, 30)
    assert candidate.minimum_due == Decimal("100.00")
    assert candidate.closing_balance_text == "1000.00"
    assert candidate.minimum_due != Decimal("150.00")


def test_citi_total_minimum_payment_label_beside_other_columns(tmp_path: Path) -> None:
    pdf = tmp_path / "citi-single.pdf"
    _write_cells(pdf, _citi_6421_pages(slip_rows=()))
    candidate = citi_credit_card_adapter().extract(pdf, (), expected_account_identifier="6421")
    assert candidate.minimum_due == Decimal("150.00")
    assert candidate.statement_date == date(2026, 11, 5)
    assert candidate.payment_due_date == date(2026, 11, 30)


def test_citi_payment_stub_row_is_the_fallback_without_the_summary_label(tmp_path: Path) -> None:
    pdf = tmp_path / "citi-stub.pdf"
    _write_cells(pdf, _citi_6421_pages(summary_minimum=False))
    candidate = citi_credit_card_adapter().extract(pdf, (), expected_account_identifier="6421")
    assert candidate.minimum_due == Decimal("100.00")


def test_citi_combined_total_is_not_borrowed_by_a_card_without_a_stub_row(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pdf = tmp_path / "citi-other-card-row.pdf"
    _write_cells(pdf, _citi_6421_pages(slip_rows=("7045",)))
    with caplog.at_level(logging.WARNING, logger="billzebub.statement_adapters.citi"):
        candidate = citi_credit_card_adapter().extract(pdf, (), expected_account_identifier="6421")
    assert candidate.minimum_due is None
    assert any("minimum_due" in message for message in _warnings(caplog))


def _citi_7045_pages() -> list[list[Cell]]:
    return [
        [
            (517, 87, "Page 1 of 5"),
            (51, 109, "CITI PREMIERMILES WORLD MASTERCARD 7045"),
            (417, 109, "Payment Due Date: November 30, 2026"),
            (50, 125, "BALANCE PREVIOUS STATEMENT 900.00"),
            (54, 140, "DATE"),
            (109, 140, "DESCRIPTION"),
            (400, 140, "AMOUNT (SGD)"),
            (54, 163, "10 OCT"),
            (109, 163, "FICTIONAL BOOKSHOP"),
            (247, 163, "100.00"),
            (54, 300, "GRAND TOTAL | 1000.00"),
        ]
    ]


def test_citi_7045_page_header_due_date_is_read_and_minimum_stays_null(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pdf = tmp_path / "citi-7045.pdf"
    _write_cells(pdf, _citi_7045_pages())
    with caplog.at_level(logging.WARNING, logger="billzebub.statement_adapters.citi"):
        candidate = citi_credit_card_adapter().extract(pdf, (), expected_account_identifier="7045")
    assert candidate.payment_due_date == date(2026, 11, 30)
    assert candidate.minimum_due is None
    assert candidate.closing_balance_text == "1000.00"
    assert candidate.statement_date_derived
    assert candidate.statement_date == date(2026, 11, 30)
    assert _warnings(caplog) == []


def test_citi_printed_statement_period_end_beats_the_due_date(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pages = _citi_7045_pages()
    pages[0] += [(309, 75, "Statement Period"), (447, 75, "06 Oct 2026 - 05 Nov 2026")]
    pdf = tmp_path / "citi-7045-period.pdf"
    _write_cells(pdf, pages)
    with caplog.at_level(logging.WARNING, logger="billzebub.statement_adapters.citi"):
        candidate = citi_credit_card_adapter().extract(pdf, (), expected_account_identifier="7045")
    assert candidate.statement_date == candidate.period_end == date(2026, 11, 5)
    assert candidate.payment_due_date == date(2026, 11, 30)
    assert not any("derived" in message for message in _warnings(caplog))


# --- Citi 7045 takes its statement date and minimum from the 6421 sibling --------------------


def _citi_7045_candidate(tmp_path: Path) -> StatementCandidate:
    pdf = tmp_path / "citi-7045.pdf"
    _write_cells(pdf, _citi_7045_pages())
    return citi_credit_card_adapter().extract(pdf, (), expected_account_identifier="7045")


def test_citi_7045_without_a_sibling_is_marked_as_derived(tmp_path: Path) -> None:
    candidate = _citi_7045_candidate(tmp_path)
    assert candidate.statement_date_derived
    assert candidate.statement_date == candidate.period_end == date(2026, 11, 30)


def test_citi_7045_takes_the_real_statement_date_period_and_minimum_from_6421(
    tmp_path: Path,
) -> None:
    candidate = _citi_7045_candidate(tmp_path)
    sibling = tmp_path / "citi-6421.pdf"
    _write_cells(sibling, _citi_6421_pages())
    linked = citi_credit_card_adapter().link_sibling(candidate, sibling, ())
    assert linked is not None
    assert not linked.statement_date_derived
    assert linked.statement_date == linked.period_end == date(2026, 11, 5)
    assert linked.period_start == date(2026, 10, 6)
    assert linked.payment_due_date == date(2026, 11, 30)
    assert linked.minimum_due == Decimal("50.00")
    assert re.fullmatch(r"citi:2026-11-05:[0-9a-f]{16}", linked.statement_identity)
    assert (
        linked.statement_identity.rpartition(":")[2]
        == candidate.statement_identity.rpartition(":")[2]
    )
    assert linked.rows == candidate.rows
    assert linked.closing_balance_text == candidate.closing_balance_text


def test_citi_7045_sibling_link_is_ignored_when_the_sibling_is_another_cycle(
    tmp_path: Path,
) -> None:
    candidate = _citi_7045_candidate(tmp_path)
    pages = _citi_6421_pages()
    pages[0] = [
        (x, y, text.replace("November 30, 2026", "December 30, 2026")) for x, y, text in pages[0]
    ]
    sibling = tmp_path / "citi-6421-december.pdf"
    _write_cells(sibling, pages)
    assert citi_credit_card_adapter().link_sibling(candidate, sibling, ()) is None


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(
            lambda text: text if "7045" not in text else "ZZZZ", id="no-slip-row-for-card"
        ),
        pytest.param(
            lambda text: "SYNTHETIC" if text.startswith("Statement Date") else text,
            id="no-printed-statement-date",
        ),
    ],
)
def test_citi_7045_sibling_without_proof_of_the_cycle_is_not_used(
    tmp_path: Path, mutate: Callable[[str], str]
) -> None:
    candidate = _citi_7045_candidate(tmp_path)
    pages = _citi_6421_pages()
    pages[0] = [(x, y, mutate(text)) for x, y, text in pages[0]]
    sibling = tmp_path / "citi-6421-unproven.pdf"
    _write_cells(sibling, pages)
    assert citi_credit_card_adapter().link_sibling(candidate, sibling, ()) is None


def test_citi_7045_sibling_statement_that_ends_before_a_posted_row_is_not_used(
    tmp_path: Path,
) -> None:
    candidate = _citi_7045_candidate(tmp_path)
    pages = _citi_6421_pages()
    pages[0] = [
        (
            x,
            y,
            text.replace("November 5, 2026", "October 8, 2026").replace(
                "November 30", "November 9"
            ),
        )
        for x, y, text in pages[0]
    ]
    sibling = tmp_path / "citi-6421-early.pdf"
    _write_cells(sibling, pages)
    assert citi_credit_card_adapter().link_sibling(candidate, sibling, ()) is None


def test_link_to_sibling_leaves_a_printed_statement_date_alone(tmp_path: Path) -> None:
    pdf = tmp_path / "citi-6421.pdf"
    _write_cells(pdf, _citi_6421_pages())
    adapter = citi_credit_card_adapter()
    candidate = adapter.extract(pdf, (), expected_account_identifier="6421")
    assert not candidate.statement_date_derived
    link = link_to_sibling(adapter, candidate, [SiblingSource(pdf, (), "6421")])
    assert link.candidate is candidate
    assert link.source is None


def test_link_to_sibling_refuses_siblings_that_disagree(tmp_path: Path) -> None:
    candidate = _citi_7045_candidate(tmp_path)
    first = tmp_path / "citi-6421.pdf"
    _write_cells(first, _citi_6421_pages())
    pages = _citi_6421_pages()
    pages[0] = [
        (x, y, text.replace("November 5, 2026", "November 6, 2026")) for x, y, text in pages[0]
    ]
    second = tmp_path / "citi-other.pdf"
    _write_cells(second, pages)
    link = link_to_sibling(
        citi_credit_card_adapter(),
        candidate,
        [SiblingSource(first, (), "6421"), SiblingSource(second, (), "9999")],
    )
    assert link.ambiguous
    assert link.source is None
    assert link.candidate is candidate


def test_a_linked_candidate_hashes_like_a_printed_one_and_the_derived_flag_is_not_hashed(
    tmp_path: Path,
) -> None:
    candidate = _citi_7045_candidate(tmp_path)
    printed = replace(candidate, statement_date_derived=False)
    assert StatementExtraction._candidate_hash(candidate) == StatementExtraction._candidate_hash(
        printed
    )


def test_probe_with_a_sibling_reports_the_linked_fields_and_their_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    pdf = tmp_path / "citi-7045.pdf"
    _write_cells(pdf, _citi_7045_pages())
    sibling = tmp_path / "citi-6421.pdf"
    _write_cells(sibling, _citi_6421_pages())
    with caplog.at_level(logging.WARNING):
        assert probe_main(["--account", "7045", "--sibling", str(sibling), str(pdf)]) == 0
    out = capsys.readouterr().out
    assert _warnings(caplog) == []
    assert "statement_date=2026-11-05" in out
    assert "period_start=2026-10-06" in out
    assert "minimum_due=50.00" in out
    assert "statement_date_source=sibling(citi-6421.pdf)" in out
    assert "missing=minimum_due" not in out
    for private in ("1111222233", "SYNTHETIC", "BOOKSHOP"):
        assert private not in out


def test_probe_without_a_sibling_keeps_the_derived_date_and_warns_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    pdf = tmp_path / "citi-7045.pdf"
    _write_cells(pdf, _citi_7045_pages())
    with caplog.at_level(logging.WARNING):
        assert probe_main(["--account", "7045", str(pdf)]) == 0
    out = capsys.readouterr().out
    assert "statement_date=2026-11-30" in out
    assert "statement_date_source=derived" in out
    assert _warnings(caplog) == [
        "statement_date derived from payment_due_date; no sibling statement linked"
    ]


def test_probe_prints_each_distinct_citi_warning_once_per_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pdf = tmp_path / "citi-6421-other-card-row.pdf"
    _write_cells(pdf, _citi_6421_pages(slip_rows=("7045",)))
    with caplog.at_level(logging.WARNING):
        assert probe_main(["--account", "6421", str(pdf)]) == 0
    warnings = _warnings(caplog)
    assert any("minimum_due" in message for message in warnings)
    assert len(warnings) == len(set(warnings))


def test_repeated_adapter_warnings_are_logged_once_per_extraction(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pdf = tmp_path / "citi-6421-other-card-row.pdf"
    _write_cells(pdf, _citi_6421_pages(slip_rows=("7045",)))
    adapter = citi_credit_card_adapter()
    with caplog.at_level(logging.WARNING, logger="billzebub.statement_adapters.citi"):
        adapter.extract(pdf, (), expected_account_identifier="6421")
        once = _warnings(caplog)
        adapter.extract(pdf, (), expected_account_identifier="6421")
    assert len(once) == len(set(once))
    assert len(_warnings(caplog)) == 2 * len(once)


# --- label matching units ------------------------------------------------------------------


def test_labels_match_by_case_gap_and_column_not_line_start() -> None:
    lines = [
        "Credit Limit Statement                  DUE DATE            20 feb 2026",
        "MINIMUM PAYMENT:  S$25.00",
        "Pay the Monthly Minimum Payment of $50.00 by the due date 21 Feb 2026.",
    ]
    assert labeled_values(lines, r"Due\s+Date", "date") == [date(2026, 2, 20)]
    assert optional_amount(lines, r"Minimum\s+Payment", "minimum_due") == Decimal("25.00")


def test_header_values_follow_their_nearest_column() -> None:
    lines = [
        "   STATEMENT DATE      CREDIT LIMIT      MINIMUM PAYMENT      PAYMENT DUE DATE",
        "      31 Jan 2026        $5,000.00            $25.00               20 Feb 2026",
    ]
    assert optional_due_date(lines, r"PAYMENT\s+DUE\s+DATE", after=date(2026, 1, 31)) == date(
        2026, 2, 20
    )
    assert optional_amount(lines, r"MINIMUM\s+PAYMENT", "minimum_due") == Decimal("25.00")


def test_a_blank_cell_does_not_shift_a_neighbours_value() -> None:
    lines = [
        "  CURRENT BALANCE $        MINIMUM PAYMENT $        PAYMENT AMOUNT $",
        "         1000.00                                          50.00",
    ]
    assert optional_amount(lines, r"MINIMUM\s+PAYMENT", "minimum_due") is None


def test_printed_blank_value_is_not_read_from_the_next_line() -> None:
    lines = ["Payment Due Date: ---", "30 August 2026"]
    assert labeled_values(lines, r"Payment\s+Due\s+Date", "date") == []


# --- read-only probe -----------------------------------------------------------------------


def test_probe_prints_field_presence_only_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf = tmp_path / "uob-combined.pdf"
    _write_cells(pdf, _uob_pages())
    before = sorted(path.name for path in tmp_path.iterdir())
    assert probe_main([str(pdf)]) == 0
    out = capsys.readouterr().out
    assert sorted(path.name for path in tmp_path.iterdir()) == before
    assert "adapter=monopoly-0.21.6+uob-credit-4 cards=2" in out
    assert "card=****4444" in out
    assert "card=****8888" in out
    assert "payment_due_date=2026-02-20" in out
    assert "minimum_due=25.00" in out
    assert "minimum_due=30.00" in out
    for private in ("1111-2222", "5555-6666", "FICTIONAL", "SYNTHETIC", "BOOKSHOP"):
        assert private not in out


def test_probe_uses_the_configured_account_for_citi_and_reports_missing_fields(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf = tmp_path / "citi-7045.pdf"
    _write_cells(pdf, _citi_7045_pages())
    assert probe_main(["--account", "7045", str(pdf)]) == 0
    out = capsys.readouterr().out
    assert "card=****7045" in out
    assert "payment_due_date=2026-11-30" in out
    assert "minimum_due=-" in out
    assert "minimum_due" in out.split("missing=")[1]
