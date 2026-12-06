import re
from datetime import date
from pathlib import Path

import pymupdf
import pytest

from billzebub.statement_adapters.uob import uob_credit_card_adapter
from billzebub.statement_extraction import StatementAdapterError


def _write_uob_credit_card_statement(
    path: Path,
    extra_rows: tuple[str, ...] = (),
) -> None:
    document = pymupdf.open()  # type: ignore[no-untyped-call]
    page = document.new_page()
    page.insert_text(
        (72, 72),
        "\n".join(
            [
                "UOB",
                "Statement Date 31 Jan 2026",
                "1111-2222-3333-4444",
                "Description of Transaction Transaction Amount",
                "PREVIOUS BALANCE 100.00",
                "11 Jan 10 Jan FICTIONAL BOOKSHOP 10.00",
                "12 Jan 11 Jan DIN TAI FUNG-JEWEL CHANGISINGAPORE Ref No. : 12345678 6.00",
                "13 Jan 12 Jan BUS/MRT RIDE Ref No. : 99887766 4.00",
                "21 Jan 20 Jan UOB BILL PAYMENT 5.00 CR",
                "26 Jan 25 Jan FICTIONAL MERCHANT REFUND (2.00)",
                "27 Jan 26 Jan FICTIONAL ZERO-VALUE NOTICE 0.00",
                *extra_rows,
                "TOTAL BALANCE 103.00",
            ]
        ),
        fontname="cour",
        fontsize=10,
    )
    document.save(path)  # type: ignore[no-untyped-call]
    document.close()  # type: ignore[no-untyped-call]


def test_uob_adapter_scopes_rows_and_preserves_posting_dates(tmp_path: Path) -> None:
    pdf = tmp_path / "uob-synthetic.pdf"
    _write_uob_credit_card_statement(pdf)

    assert uob_credit_card_adapter().discover_account_identifiers(pdf, ()) == ("4444",)

    candidate = uob_credit_card_adapter().extract(
        pdf,
        (),
        expected_account_identifier="4444",
    )

    assert candidate.account_identifier == "4444"
    assert candidate.statement_date == date(2026, 1, 31)
    assert candidate.period_start == date(2026, 1, 1)
    assert candidate.period_end == date(2026, 1, 31)
    assert candidate.currency == "SGD"
    assert candidate.opening_balance_text == "100.00"
    assert candidate.closing_balance_text == "103.00"
    assert candidate.candidate_row_count == 5
    assert [row.posted_amount_text for row in candidate.rows] == [
        "-10.00",
        "-6.00",
        "-4.00",
        "5.00",
        "2.00",
    ]
    assert [row.raw_description for row in candidate.rows] == [
        "FICTIONAL BOOKSHOP",
        "DIN TAI FUNG-JEWEL CHANGISINGAPORE",
        "BUS/MRT RIDE",
        "UOB BILL PAYMENT",
        "FICTIONAL MERCHANT REFUND",
    ]
    assert [row.provider_transaction_date for row in candidate.rows] == [
        date(2026, 1, 10),
        date(2026, 1, 11),
        date(2026, 1, 12),
        date(2026, 1, 20),
        date(2026, 1, 25),
    ]
    assert [row.posting_date for row in candidate.rows] == [
        date(2026, 1, 11),
        date(2026, 1, 12),
        date(2026, 1, 13),
        date(2026, 1, 21),
        date(2026, 1, 26),
    ]
    assert [row.transaction_kind_hint for row in candidate.rows] == [
        "expense",
        "expense",
        "expense",
        "transfer",
        "refund",
    ]
    assert all(row.locator.page_number == 1 for row in candidate.rows)
    assert re.fullmatch(r"uob:2026-01-31:[0-9a-f]{16}", candidate.statement_identity)


def test_uob_adapter_fails_closed_for_an_unconfigured_card(tmp_path: Path) -> None:
    pdf = tmp_path / "uob-synthetic.pdf"
    _write_uob_credit_card_statement(pdf)

    with pytest.raises(StatementAdapterError, match="account_mismatch"):
        uob_credit_card_adapter().extract(
            pdf,
            (),
            expected_account_identifier="9999",
        )


def test_uob_adapter_version_includes_monopoly_and_billzebub_versions() -> None:
    assert uob_credit_card_adapter().version == "monopoly-0.21.6+uob-credit-4"


def test_uob_adapter_does_not_strip_mid_string_ref_no(tmp_path: Path) -> None:
    pdf = tmp_path / "uob-mid-string.pdf"
    _write_uob_credit_card_statement(
        pdf,
        extra_rows=("14 Jan 13 Jan REF NO CAFE SINGAPORE 1.00",),
    )

    candidate = uob_credit_card_adapter().extract(
        pdf,
        (),
        expected_account_identifier="4444",
    )

    assert "REF NO CAFE SINGAPORE" in [row.raw_description for row in candidate.rows]
    assert all("Ref No." not in row.raw_description for row in candidate.rows)


def _write_combined_uob(
    path: Path,
    *,
    include_summary_table: bool = True,
    include_slip: bool = True,
    visa_amount: str = "110.00",
    visa_minimum: str = "25.00",
    visa_balance: str = "110.00",
) -> None:
    document = pymupdf.open()  # type: ignore[no-untyped-call]
    page1 = document.new_page()
    summary = [
        "UOB",
        "Statement Date 31 Jan 2026",
        "Payment Summary",
        "Amount to Pay 330.00",
        "Minimum Payment 55.00",
        "Due Date 20 Feb 2026",
    ]
    if include_summary_table:
        summary.extend(
            [
                "Card Name Card Number Name on Card Amount to Pay SGD Minimum Payment SGD",
                f"PREFERRED VISA 1111-2222-3333-4444 SYNTHETIC HOLDER {visa_amount} {visa_minimum}",
                "LADY'S CARD 5555-6666-7777-8888 SYNTHETIC HOLDER 220.00 30.00",
                "330.00 55.00",
            ]
        )
    summary.extend(
        [
            "PREFERRED VISA",
            "1111-2222-3333-4444",
            "Description of Transaction Transaction Amount",
            "PREVIOUS BALANCE 100.00",
            "11 Jan 10 Jan FICTIONAL BOOKSHOP 10.00",
            f"TOTAL BALANCE FOR PREFERRED VISA {visa_balance}",
            "REWARDS POINTS",
            "Current Balance 9999.00",
            "LADY'S CARD",
            "5555-6666-7777-8888",
            "Description of Transaction Transaction Amount",
        ]
    )
    page1.insert_text((40, 36), "\n".join(summary), fontname="cour", fontsize=8)
    page2 = document.new_page()
    advice = [
        "PREVIOUS BALANCE 200.00",
        "12 Jan 11 Jan FICTIONAL CAFE 20.00",
        "TOTAL BALANCE FOR LADY'S CARD 220.00",
        "REWARDS POINTS",
        "Current Balance 8888.00",
        "Please pay the minimum payment by the payment Due Date to avoid late charges.",
        "Payment Advice",
        "Please pay by 20 Feb 2026",
    ]
    if include_slip:
        advice.extend(
            [
                "ACCOUNT NUMBERS AMOUNT TO PAY MINIMUM PAYMENT PAYMENT AMOUNT",
                "1111-2222-3333-4444 110.00 25.00",
                "5555-6666-7777-8888 220.00 30.00",
                "TOTAL 330.00 55.00",
            ]
        )
    page2.insert_text((40, 36), "\n".join(advice), fontname="cour", fontsize=8)
    document.save(path)  # type: ignore[no-untyped-call]
    document.close()  # type: ignore[no-untyped-call]


def test_uob_combined_card_payment_metadata_is_scoped(tmp_path: Path) -> None:
    from decimal import Decimal

    pdf = tmp_path / "combined-synthetic.pdf"
    _write_combined_uob(pdf)
    adapter = uob_credit_card_adapter()
    expected = {
        "4444": (Decimal("110.00"), Decimal("25.00"), "110.00"),
        "8888": (Decimal("220.00"), Decimal("30.00"), "220.00"),
    }
    for last4, (amount, minimum, balance) in expected.items():
        candidate = adapter.extract(pdf, (), expected_account_identifier=last4)
        assert candidate.account_identifier == last4
        assert candidate.payment_due_date == date(2026, 2, 20)
        assert candidate.amount_to_pay == amount
        assert candidate.minimum_due == minimum
        assert candidate.closing_balance_text == balance
        assert candidate.statement_date == candidate.period_end == date(2026, 1, 31)
        assert candidate.amount_past_due is None
        assert candidate.minimum_due != Decimal("55.00")
        assert candidate.amount_to_pay != Decimal("330.00")
        assert len(candidate.rows) == 1


def test_uob_combined_totals_rows_are_never_attributed(tmp_path: Path) -> None:
    from decimal import Decimal

    pdf = tmp_path / "combined-totals.pdf"
    _write_combined_uob(pdf)
    adapter = uob_credit_card_adapter()
    amounts = {
        last4: adapter.extract(pdf, (), expected_account_identifier=last4)
        for last4 in ("4444", "8888")
    }
    for candidate in amounts.values():
        assert candidate.amount_to_pay not in {Decimal("330.00"), Decimal("55.00")}
        assert candidate.minimum_due not in {Decimal("330.00"), Decimal("55.00")}
        assert candidate.payment_due_date == date(2026, 2, 20)


def test_uob_combined_slip_is_fallback_when_summary_table_missing(tmp_path: Path) -> None:
    from decimal import Decimal

    pdf = tmp_path / "combined-slip.pdf"
    _write_combined_uob(pdf, include_summary_table=False)
    candidate = uob_credit_card_adapter().extract(pdf, (), expected_account_identifier="4444")
    assert candidate.payment_due_date == date(2026, 2, 20)
    assert candidate.amount_to_pay == Decimal("110.00")
    assert candidate.minimum_due == Decimal("25.00")
    assert candidate.closing_balance_text == "110.00"


def test_uob_amount_to_pay_differs_from_closing_balance_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from decimal import Decimal

    pdf = tmp_path / "combined-mismatch.pdf"
    _write_combined_uob(pdf, visa_amount="105.00", visa_balance="110.00")
    with caplog.at_level("WARNING", logger="billzebub.statement_adapters.uob"):
        candidate = uob_credit_card_adapter().extract(pdf, (), expected_account_identifier="4444")
    assert candidate.amount_to_pay == Decimal("105.00")
    assert candidate.closing_balance_text == "110.00"
    messages = [record.getMessage() for record in caplog.records]
    assert any("amount_to_pay" in message and "closing_balance" in message for message in messages)
    assert all("105" not in message and "110" not in message for message in messages)
