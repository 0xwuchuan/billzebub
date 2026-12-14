"""Which Shortcut deliveries become Claims, which are ignored, and which reach the owner."""

import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from uuid6 import uuid7

from billzebub.apple_wallet import AppleWalletCaptureStatus, AppleWalletIngestion
from billzebub.artifact_capture import ArtifactCapture
from billzebub.artifacts import ContentAddressedStore
from billzebub.financial_account_aliases import FinancialAccountAliases
from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    Claim,
    Extraction,
    FinancialAccount,
    FinancialAccountKind,
    PendingReview,
    SourceArtifact,
)
from billzebub.reviews import ReviewDecision

CARD = "Synthetic Wallet Card"
NNBSP = "\u202f"
NBSP = "\u00a0"
MARCH_7_2105_UTC = datetime(2026, 3, 7, 13, 5, tzinfo=UTC)


def _account(database: Database, *, currency: str = "SGD") -> FinancialAccount:
    account = FinancialAccount(
        id=uuid7(),
        slug="synthetic-apple-card",
        display_name="Synthetic Apple Card",
        institution="synthetic",
        kind=FinancialAccountKind.CREDIT_CARD,
        default_currency=currency,
        statement_adapter_key="synthetic-card",
        statement_account_identifier="synthetic-account",
        active=True,
    )
    with database.transaction() as session:
        session.add(account)
    FinancialAccountAliases(database).add_apple_wallet_card(
        account_slug=account.slug, card_label=CARD
    )
    return account


def _paylah(database: Database) -> FinancialAccount:
    account = FinancialAccount(
        id=uuid7(),
        slug="synthetic-paylah",
        display_name="Synthetic PayLah",
        institution="dbs",
        kind=FinancialAccountKind.PAYLAH,
        default_currency="SGD",
        active=True,
    )
    with database.transaction() as session:
        session.add(account)
    return account


def _ingestion(database: Database, tmp_path: Path) -> AppleWalletIngestion:
    return AppleWalletIngestion(
        database,
        ArtifactCapture(ContentAddressedStore(tmp_path), database),
        FinancialAccountAliases(database),
        timezone=ZoneInfo("Asia/Singapore"),
    )


def _wallet(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "realtime-1",
        "source": "apple_wallet",
        "name": "Synthetic name",
        "merchant": "Synthetic merchant",
        "instrument": CARD,
        "amount": "$12.34",
        "date": "7 Mar 2026 at 9:05 PM",
    }
    for key, value in overrides.items():
        if value is _DROP:
            payload.pop(key, None)
        else:
            payload[key] = value
    return payload


_DROP = object()


def _body(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()


def _send(ingestion: AppleWalletIngestion, body: bytes) -> tuple[AppleWalletCaptureStatus, bool]:
    outcome = ingestion.ingest(body, received_at=datetime.now(UTC), actor_id=None)
    return outcome.status, outcome.duplicate


def _counts(database: Database) -> dict[str, int]:
    with database.transaction() as session:
        return {
            "claims": session.scalar(select(func.count()).select_from(Claim)) or 0,
            "reviews": session.scalar(select(func.count()).select_from(PendingReview)) or 0,
            "extractions": session.scalar(select(func.count()).select_from(Extraction)) or 0,
            "artifacts": session.scalar(select(func.count()).select_from(SourceArtifact)) or 0,
        }


def _only_claim(database: Database) -> Claim:
    with database.transaction() as session:
        claim = session.scalars(select(Claim)).one()
        session.expunge(claim)
        return claim


AMOUNT_VARIANTS = [
    ("$12.34", Decimal("12.34")),
    ("S$12.34", Decimal("12.34")),
    ("SG$12.34", Decimal("12.34")),
    ("SGD 12.34", Decimal("12.34")),
    ("12.34 SGD", Decimal("12.34")),
    ("12.34", Decimal("12.34")),
    ("$12", Decimal(12)),
    ("$12.3", Decimal("12.3")),
    ("$0.01", Decimal("0.01")),
    ("$1,234.50", Decimal("1234.50")),
    ("S$1,234.50", Decimal("1234.50")),
    ("$1,234", Decimal(1234)),
    ("$12,345.60", Decimal("12345.60")),
    ("12,34", Decimal("12.34")),
    ("S$12,34", Decimal("12.34")),
    ("1.234,56", Decimal("1234.56")),
    ("1 234.50", Decimal("1234.50")),
    ("$1" + NNBSP + "234.50", Decimal("1234.50")),
    ("S$" + NBSP + "12.34", Decimal("12.34")),
    (" $12.34\n", Decimal("12.34")),
    ("12.34", Decimal("12.34")),
    (12.34, Decimal("12.34")),
    (12, Decimal(12)),
    ("90.00", Decimal(90)),
    ("$90.00", Decimal(90)),
    ("SGD 12.30", Decimal("12.30")),
    ("550.00 via PayNow on 26 Nov 2026 at 3:05 PM", Decimal("550.00")),
    ("550.00 via PayNow", Decimal("550.00")),
    ("PayNow: 550.00", Decimal("550.00")),
    ("Paid S$1,234.50 to Acme Pte Ltd", Decimal("1234.50")),
    ("Transfer of SGD 45.60 via PayNow on 7 Mar 2026", Decimal("45.60")),
    ("On 26 Nov you paid 90.00 to Alex", Decimal("90.00")),
    ("12.34 dollars", Decimal("12.34")),
]


@pytest.mark.integration
@pytest.mark.parametrize(("amount", "expected"), AMOUNT_VARIANTS)
def test_amount_format_variants_ingest(
    database: Database, tmp_path: Path, amount: object, expected: Decimal
) -> None:
    _account(database)

    status, duplicate = _send(_ingestion(database, tmp_path), _body(_wallet(amount=amount)))

    assert (status, duplicate) == (AppleWalletCaptureStatus.ACCEPTED, False)
    claim = _only_claim(database)
    assert claim.authorized_amount == -expected
    assert claim.authorized_currency == "SGD"
    assert _counts(database)["reviews"] == 0


DATE_VARIANTS = [
    ("7 Mar 2026 at 9:05 PM", MARCH_7_2105_UTC),
    ("7 Mar 2026 at 9:05" + NNBSP + "PM", MARCH_7_2105_UTC),
    ("7 Mar 2026 at 9:05" + NBSP + "PM", MARCH_7_2105_UTC),
    ("7" + NBSP + "Mar 2026 at 9:05 PM", MARCH_7_2105_UTC),
    ("07 Mar 2026 at 9:05 pm", MARCH_7_2105_UTC),
    ("7 March 2026 at 9:05 PM", MARCH_7_2105_UTC),
    ("7 Mar 2026, 9:05 PM", MARCH_7_2105_UTC),
    ("7 Mar 2026 9:05 PM", MARCH_7_2105_UTC),
    ("7 Mar. 2026 at 9:05 p.m.", MARCH_7_2105_UTC),
    ("Sat, 7 Mar 2026 at 9:05 PM", MARCH_7_2105_UTC),
    ("Saturday 7 Mar 2026 at 9:05 PM", MARCH_7_2105_UTC),
    ("Mar 7, 2026 at 9:05 PM", MARCH_7_2105_UTC),
    ("7 Mar 2026 at 21:05", MARCH_7_2105_UTC),
    ("7 Mar 2026 at 9:05:30 PM", datetime(2026, 3, 7, 13, 5, 30, tzinfo=UTC)),
    ("2026-03-07 21:05", MARCH_7_2105_UTC),
    ("2026-03-07T21:05:00", MARCH_7_2105_UTC),
    ("2026-03-07T21:05:00+08:00", MARCH_7_2105_UTC),
    ("2026-03-07T13:05:00Z", MARCH_7_2105_UTC),
    ("2026-03-07T09:05:00-04:00", MARCH_7_2105_UTC),
    ("7 Sept 2026 at 9:05 PM", datetime(2026, 9, 7, 13, 5, tzinfo=UTC)),
    ("7 Mar 2026 at 12:05 AM", datetime(2026, 3, 6, 16, 5, tzinfo=UTC)),
    ("7 Mar 2026 at 12:05 PM", datetime(2026, 3, 7, 4, 5, tzinfo=UTC)),
]


@pytest.mark.integration
@pytest.mark.parametrize(("date", "expected"), DATE_VARIANTS)
def test_date_format_variants_ingest(
    database: Database, tmp_path: Path, date: str, expected: datetime
) -> None:
    _account(database)

    status, _ = _send(_ingestion(database, tmp_path), _body(_wallet(date=date)))

    assert status is AppleWalletCaptureStatus.ACCEPTED
    assert _only_claim(database).occurrence_at == expected


SHAPE_VARIANTS = {
    "merchant_key_missing": _wallet(merchant=_DROP),
    "merchant_blank": _wallet(merchant=""),
    "merchant_null": _wallet(merchant=None),
    "name_missing": _wallet(name=_DROP),
    "name_and_merchant_blank": _wallet(name="", merchant=""),
    "schema_version_missing": _wallet(schema_version=_DROP),
    "schema_version_case": _wallet(schema_version="Realtime_1"),
    "key_case_and_spaces": {
        "Schema_Version": "realtime-1",
        " Source ": "apple_wallet",
        "Name": "n",
        "Merchant": "m",
        "Instrument": CARD,
        "Amount": "$12.34",
        "Date": "7 Mar 2026 at 9:05 PM",
    },
    "card_alias": _wallet(instrument=_DROP, card=CARD),
    "card_alias_with_blank_instrument": _wallet(instrument="", card=CARD),
    "source_apple_pay": _wallet(source="Apple Pay"),
    "source_apple_pay_snake": _wallet(source="apple_pay"),
    "source_wallet": _wallet(source="Wallet"),
    "source_missing_with_card": _wallet(source=_DROP),
    "unknown_extra_fields": _wallet(currency="SGD", time="21:05", device="iPhone"),
    "probe2_with_source": _wallet(schema_version="probe-2"),
}


@pytest.mark.integration
@pytest.mark.parametrize("name", sorted(SHAPE_VARIANTS))
def test_payload_shape_variants_ingest(database: Database, tmp_path: Path, name: str) -> None:
    _account(database)

    status, _ = _send(_ingestion(database, tmp_path), _body(SHAPE_VARIANTS[name]))

    assert status is AppleWalletCaptureStatus.ACCEPTED
    assert _only_claim(database).authorized_amount == Decimal("-12.34")
    assert _counts(database)["reviews"] == 0


@pytest.mark.integration
def test_unknown_extra_fields_are_recorded_by_name_only(database: Database, tmp_path: Path) -> None:
    _account(database)

    _send(_ingestion(database, tmp_path), _body(_wallet(zeta="private", alpha="private")))

    with database.transaction() as session:
        extraction = session.scalars(select(Extraction)).one()
        assert extraction.validation_report["ignored_fields"] == ["alpha", "zeta"]
        assert "private" not in json.dumps(extraction.validation_report)


@pytest.mark.integration
def test_names_blank_falls_back_to_a_neutral_description(
    database: Database, tmp_path: Path
) -> None:
    _account(database)

    _send(_ingestion(database, tmp_path), _body(_wallet(name="", merchant=None)))

    assert _only_claim(database).raw_description == "Apple Wallet payment"


@pytest.mark.integration
def test_name_only_and_merchant_only_descriptions(database: Database, tmp_path: Path) -> None:
    _account(database)
    ingestion = _ingestion(database, tmp_path)

    _send(ingestion, _body(_wallet(merchant="", name="Only name", amount="$1.00")))
    _send(ingestion, _body(_wallet(merchant="Only merchant", name="", amount="$2.00")))

    with database.transaction() as session:
        described = {
            claim.authorized_amount: claim.raw_description
            for claim in session.scalars(select(Claim))
        }
    assert described == {Decimal("-1.00"): "Only name", Decimal("-2.00"): "Only merchant"}


@pytest.mark.integration
def test_card_label_with_raw_newline_inside_json_string_ingests(
    database: Database, tmp_path: Path
) -> None:
    _account(database)
    body = (
        b'{"schema_version":"realtime-1","source":"apple_wallet","name":"n","merchant":"m",'
        b'"instrument":"' + CARD.encode() + b'\n","amount":"$12.34",'
        b'"date":"7 Mar 2026 at 9:05 PM"}'
    )

    status, _ = _send(_ingestion(database, tmp_path), body)

    assert status is AppleWalletCaptureStatus.ACCEPTED


@pytest.mark.integration
def test_utf8_bom_body_ingests(database: Database, tmp_path: Path) -> None:
    _account(database)

    status, _ = _send(_ingestion(database, tmp_path), b"\xef\xbb\xbf" + _body(_wallet()))

    assert status is AppleWalletCaptureStatus.ACCEPTED


@pytest.mark.integration
def test_paylah_variants_ingest(database: Database, tmp_path: Path) -> None:
    _paylah(database)
    ingestion = _ingestion(database, tmp_path)
    payload = {
        "schema_version": "realtime-1",
        "source": "PayLah",
        "name": "",
        "amount": "S$8,50",
        "date": "7 Mar 2026 at 9:05" + NNBSP + "PM",
        "extra": "ignored",
        "merchant": "",
    }

    status, _ = _send(ingestion, _body(payload))

    assert status is AppleWalletCaptureStatus.ACCEPTED
    claim = _only_claim(database)
    assert claim.authorized_amount == Decimal("-8.50")
    assert claim.raw_description == "PayLah payment"


REJECTED = {
    "not_json": (b"{not-json", "invalid_json", "Shortcut: body is not valid JSON", "valid JSON"),
    "unescaped_quote_in_merchant": (
        b'{"schema_version":"realtime-1","source":"apple_wallet","merchant":"Joe"s Bar",'
        b'"instrument":"x","amount":"$1.00","date":"7 Mar 2026 at 9:05 PM"}',
        "invalid_json",
        "Shortcut: body is not valid JSON",
        "quote",
    ),
    "json_array": (
        b'[{"amount":"$1.00"}]',
        "invalid_payload_shape",
        "Shortcut: body is not a JSON object",
        "JSON object",
    ),
    "json_string": (
        b'"hello"',
        "invalid_payload_shape",
        "Shortcut: body is not a JSON object",
        "JSON object",
    ),
    "duplicate_key_after_normalising": (
        b'{"amount":"$1","Amount":"$2","date":"x"}',
        "invalid_payload_shape",
        "Shortcut: duplicate field",
        "amount",
    ),
    "amount_missing": (
        _body(_wallet(amount=_DROP)),
        "invalid_payload_shape",
        "Shortcut: amount missing",
        "amount",
    ),
    "amount_blank": (
        _body(_wallet(amount="  ")),
        "invalid_payload_values",
        "Shortcut: amount missing",
        "amount",
    ),
    "amount_null": (
        _body(_wallet(amount=None)),
        "invalid_payload_values",
        "Shortcut: amount missing",
        "amount",
    ),
    "date_missing": (
        _body(_wallet(date=_DROP)),
        "invalid_payload_shape",
        "Shortcut: date missing",
        "date",
    ),
    "card_missing": (
        _body(_wallet(instrument=_DROP)),
        "invalid_payload_shape",
        "Shortcut: card missing",
        "card",
    ),
    "card_blank": (
        _body(_wallet(instrument="")),
        "invalid_payload_values",
        "Shortcut: card missing",
        "card",
    ),
    "several_missing": (
        _body(_wallet(amount=_DROP, date="")),
        "invalid_payload_shape",
        "Shortcut: fields missing",
        "amount, date",
    ),
    "amount_is_list": (
        _body(_wallet(amount=["$1.00", "$2.00"])),
        "invalid_payload_values",
        "Shortcut: amount must be text",
        "amount",
    ),
    "amount_is_bool": (
        _body(_wallet(amount=True)),
        "invalid_payload_values",
        "Shortcut: amount must be text",
        "amount",
    ),
    "amount_words": (
        _body(_wallet(amount="twelve dollars")),
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "amount_sub_cent": (
        _body(_wallet(amount="$12.345")),
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "amount_ambiguous_dot_thousands": (
        _body(_wallet(amount="1.234")),
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "amount_misgrouped": (
        _body(_wallet(amount="$12,34,567.00")),
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "amount_notification_text_without_an_amount": (
        _body(_wallet(amount="paid via PayNow on 26 Nov")),
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "amount_only_reference_numbers": (
        _body(_wallet(amount="ref 1234 5678")),
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "amount_sub_cent_inside_notification_text": (
        _body(_wallet(amount="$12.345 via PayNow")),
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "amount_not_available": (
        _body(_wallet(amount="N/A")),
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "amount_two_distinct_with_currency": (
        _body(_wallet(amount="$12 and $5")),
        "ambiguous_amount",
        "Shortcut: more than one amount",
        "$12 and $5",
    ),
    "amount_huge": (
        _body(_wallet(amount="$99,999,999.00")),
        "invalid_amount",
        "Shortcut: amount unreasonably large",
        "above",
    ),
    "amount_nan": (
        b'{"schema_version":"realtime-1","source":"apple_wallet","instrument":"'
        + CARD.encode()
        + b'","amount":NaN,"date":"7 Mar 2026 at 9:05 PM"}',
        "invalid_amount",
        "Shortcut: amount not readable",
        "money",
    ),
    "date_words": (
        _body(_wallet(date="yesterday evening")),
        "invalid_occurrence_time",
        "Shortcut: date not readable",
        "date",
    ),
    "date_slashes_are_ambiguous": (
        _body(_wallet(date="7/3/2026 9:05 PM")),
        "invalid_occurrence_time",
        "Shortcut: date not readable",
        "date",
    ),
    "date_not_a_day": (
        _body(_wallet(date="31 Feb 2026 at 9:05 PM")),
        "invalid_occurrence_time",
        "Shortcut: date not readable",
        "date",
    ),
    "date_24h_with_meridiem": (
        _body(_wallet(date="7 Mar 2026 at 13:05 PM")),
        "invalid_occurrence_time",
        "Shortcut: date not readable",
        "date",
    ),
    "date_unknown_month": (
        _body(_wallet(date="7 Foo 2026 at 9:05 PM")),
        "invalid_occurrence_time",
        "Shortcut: date not readable",
        "date",
    ),
    "date_without_time": (
        _body(_wallet(date="7 Mar 2026")),
        "invalid_occurrence_time",
        "Shortcut: time missing from date",
        "time",
    ),
    "date_in_the_future": (
        _body(_wallet(date="7 Mar 2099 at 9:05 PM")),
        "invalid_occurrence_time",
        "Shortcut: date is in the future",
        "ahead",
    ),
    "schema_version_unknown": (
        _body(_wallet(schema_version="realtime-9")),
        "unsupported_schema_version",
        "Shortcut: unsupported schema_version",
        "realtime-9",
    ),
    "schema_version_missing_and_nothing_to_infer_from": (
        _body({"amount": "$1.00", "date": "7 Mar 2026 at 9:05 PM"}),
        "invalid_payload_shape",
        "Shortcut: schema_version missing",
        "schema_version",
    ),
    "source_unknown": (
        _body(_wallet(source="venmo")),
        "unsupported_source",
        "Shortcut: unknown source",
        "venmo",
    ),
    "source_missing_without_card": (
        _body(_wallet(source=_DROP, instrument=_DROP)),
        "invalid_payload_shape",
        "Shortcut: source missing",
        "source",
    ),
    "source_not_text": (
        _body(_wallet(source=7)),
        "invalid_payload_values",
        "Shortcut: source must be text",
        "source",
    ),
}


@pytest.mark.integration
@pytest.mark.parametrize("name", sorted(REJECTED))
def test_rejections_the_owner_must_act_on_are_surfaced_with_a_human_reason(
    database: Database, tmp_path: Path, name: str
) -> None:
    _account(database)
    body, code, subject, hint = REJECTED[name]

    status, duplicate = _send(_ingestion(database, tmp_path), body)

    assert (status, duplicate) == (AppleWalletCaptureStatus.REVIEW_REQUIRED, False)
    counts = _counts(database)
    assert counts["claims"] == 0
    assert counts["reviews"] == 1
    assert counts["artifacts"] == 1
    with database.transaction() as session:
        review = session.scalars(select(PendingReview)).one()
        extraction = session.scalars(select(Extraction)).one()
    assert extraction.failure_code == code
    assert review.condition_code == "shortcut_payload_invalid"
    assert review.severity == "attention"
    assert review.context["failure_code"] == code
    assert review.context["subject"] == subject
    assert hint in review.context["body"]
    assert "Shortcut payload rejected" not in json.dumps(review.context)
    assert "ingest failed closed" not in review.context["body"]


@pytest.mark.integration
def test_paylah_payload_with_a_card_field_is_surfaced(database: Database, tmp_path: Path) -> None:
    _paylah(database)
    payload = {
        "schema_version": "realtime-1",
        "source": "paylah",
        "name": "n",
        "amount": "$8.50",
        "date": "7 Mar 2026 at 9:05 PM",
        "instrument": "Some card",
    }

    status, _ = _send(_ingestion(database, tmp_path), _body(payload))

    assert status is AppleWalletCaptureStatus.REVIEW_REQUIRED
    with database.transaction() as session:
        review = session.scalars(select(PendingReview)).one()
    assert review.context["subject"] == "Shortcut: PayLah payload has a card field"
    assert "instrument" in review.context["body"]


@pytest.mark.integration
def test_unmapped_card_is_surfaced_as_blocking_without_leaking_the_label(
    database: Database, tmp_path: Path
) -> None:
    _account(database)

    status, _ = _send(
        _ingestion(database, tmp_path), _body(_wallet(instrument="Secret Platinum 1234"))
    )

    assert status is AppleWalletCaptureStatus.REVIEW_REQUIRED
    with database.transaction() as session:
        review = session.scalars(select(PendingReview)).one()
    assert review.severity == "blocking"
    assert review.condition_code == "apple_wallet_unmapped_card"
    assert "not linked to a Financial Account" in review.context["body"]
    assert "Secret Platinum" not in json.dumps(review.context)


IGNORED = {
    "empty_body": b"",
    "whitespace_body": b" \r\n\t ",
    "empty_object": b"{}",
    "json_null": b"null",
    "empty_array": b"[]",
    "empty_string": b'""',
    "editor_test_run_all_blank": _body(
        {"schema_version": "", "name": "", "merchant": "", "card": "", "amount": "", "date": ""}
    ),
    "editor_test_run_nulls": _body(
        {"schema_version": None, "amount": None, "date": None, "card": None}
    ),
    "probe_flag": _body({"probe": True}),
    "ping_text": _body({"ping": "1", "source": "apple_wallet"}),
    "healthcheck_flag": _body({"healthcheck": "yes"}),
    "zero_amount": _body(_wallet(amount="$0.00")),
    "zero_amount_bare": _body(_wallet(amount="0")),
    "negative_amount_refund": _body(_wallet(amount="-$5.00")),
    "negative_amount_unicode_minus": _body(_wallet(amount="\u2212S$5.00")),
    "negative_amount_parentheses": _body(_wallet(amount="($5.00)")),
    "foreign_usd_symbol": _body(_wallet(amount="US$12.00")),
    "foreign_usd_code": _body(_wallet(amount="USD 12.00")),
    "foreign_eur": _body(_wallet(amount="€12,50")),
    "foreign_jpy": _body(_wallet(amount="¥1,200")),
    "foreign_unlisted_iso": _body(_wallet(amount="CHF 12.00")),
    "foreign_in_notification_text": _body(_wallet(amount="USD 12.00 via PayNow on 26 Nov")),
    "refund_in_notification_text": _body(_wallet(amount="Refund -$5.00 via PayNow")),
}


@pytest.mark.integration
@pytest.mark.parametrize("name", sorted(IGNORED))
def test_expected_traffic_is_logged_and_never_shown_to_the_owner(
    database: Database, tmp_path: Path, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    _account(database)
    caplog.set_level(logging.INFO, logger="billzebub.apple_wallet")

    status, duplicate = _send(_ingestion(database, tmp_path), IGNORED[name])

    assert (status, duplicate) == (AppleWalletCaptureStatus.IGNORED, False)
    counts = _counts(database)
    assert counts["claims"] == 0
    assert counts["reviews"] == 0
    assert counts["extractions"] == 0
    assert counts["artifacts"] == 1
    assert [record.message for record in caplog.records] == ["shortcut delivery ignored"]
    reason = caplog.records[0].__dict__["reason"]
    assert isinstance(reason, str)
    assert reason


@pytest.mark.integration
def test_foreign_currency_is_matched_against_the_account_currency(
    database: Database, tmp_path: Path
) -> None:
    _account(database, currency="USD")
    ingestion = _ingestion(database, tmp_path)

    usd, _ = _send(ingestion, _body(_wallet(amount="US$12.00")))
    sgd, _ = _send(ingestion, _body(_wallet(amount="S$12.00")))

    assert usd is AppleWalletCaptureStatus.ACCEPTED
    assert sgd is AppleWalletCaptureStatus.IGNORED
    assert _only_claim(database).authorized_currency == "USD"


@pytest.mark.integration
def test_paylah_foreign_currency_is_ignored(database: Database, tmp_path: Path) -> None:
    _paylah(database)
    payload = {
        "schema_version": "realtime-1",
        "source": "paylah",
        "name": "n",
        "amount": "USD 8.50",
        "date": "7 Mar 2026 at 9:05 PM",
    }

    status, _ = _send(_ingestion(database, tmp_path), _body(payload))

    assert status is AppleWalletCaptureStatus.IGNORED
    assert _counts(database)["reviews"] == 0


@pytest.mark.integration
def test_ignored_traffic_does_not_hide_a_real_payment_that_follows(
    database: Database, tmp_path: Path
) -> None:
    _account(database)
    ingestion = _ingestion(database, tmp_path)

    assert _send(ingestion, b"{}")[0] is AppleWalletCaptureStatus.IGNORED
    assert _send(ingestion, _body(_wallet(amount="$0.00")))[0] is AppleWalletCaptureStatus.IGNORED
    assert _send(ingestion, _body(_wallet()))[0] is AppleWalletCaptureStatus.ACCEPTED

    assert _counts(database) == {"claims": 1, "reviews": 0, "extractions": 1, "artifacts": 3}


@pytest.mark.integration
def test_exact_replays_are_silent_duplicates(database: Database, tmp_path: Path) -> None:
    _account(database)
    ingestion = _ingestion(database, tmp_path)
    good = _body(_wallet())
    bad = _body(_wallet(amount="soon"))
    ignored = _body(_wallet(amount="$0"))

    first = [_send(ingestion, body) for body in (good, bad, ignored)]
    replay = [_send(ingestion, body) for body in (good, bad, ignored)]

    assert first == [
        (AppleWalletCaptureStatus.ACCEPTED, False),
        (AppleWalletCaptureStatus.REVIEW_REQUIRED, False),
        (AppleWalletCaptureStatus.IGNORED, False),
    ]
    assert replay == [
        (AppleWalletCaptureStatus.ACCEPTED, True),
        (AppleWalletCaptureStatus.REVIEW_REQUIRED, True),
        (AppleWalletCaptureStatus.IGNORED, False),
    ]
    counts = _counts(database)
    assert counts["claims"] == 1
    assert counts["reviews"] == 1
    assert counts["extractions"] == 2


@pytest.mark.integration
def test_excluded_rejection_is_not_resurrected_by_a_replay(
    database: Database, tmp_path: Path
) -> None:
    from billzebub.review_actions import ReviewActions

    _account(database)
    ingestion = _ingestion(database, tmp_path)
    body = _body(_wallet(amount="soon"))
    _send(ingestion, body)
    with database.transaction() as session:
        review = session.scalars(select(PendingReview)).one()
        review_id, version = review.id, review.version
    ReviewActions(database).decide(
        ReviewDecision(
            review_id=review_id, expected_version=version, choice="exclude_source_artifact"
        )
    )

    _send(ingestion, body)

    with database.transaction() as session:
        pending = session.scalar(
            select(func.count()).select_from(PendingReview).where(PendingReview.status == "pending")
        )
    assert pending == 0


def _stale_failure(
    database: Database, body: bytes, tmp_path: Path, *, account_id: Any
) -> tuple[Any, Any]:
    """A failed Extraction plus pending Review, as an older parser would have left them."""
    capture = ArtifactCapture(ContentAddressedStore(tmp_path), database)
    from billzebub.artifact_capture import ArtifactArrivalInput

    artifact = capture.capture_bytes(
        body,
        ArtifactArrivalInput(
            source_type="apple_wallet_shortcut",
            media_type="application/json",
            received_at=datetime.now(UTC),
            metadata={"adapter_key": "apple_wallet_shortcut"},
        ),
    )
    from billzebub.reviews import ReviewCondition, ReviewInbox, ReviewSeverity

    with database.transaction() as session:
        extraction = Extraction(
            id=uuid7(),
            artifact_id=artifact.id,
            financial_account_id=account_id,
            adapter_key="apple_wallet_shortcut",
            parser_version="2",
            status="failed",
            claim_count=0,
            failure_code="invalid_payload_values",
            validation_report={"failure": {"code": "invalid_payload_values"}},
        )
        session.add(extraction)
        ReviewInbox.synchronize_in_session(
            session,
            ReviewCondition(
                subject_type="source_artifact",
                subject_id=artifact.id,
                condition_code="shortcut_payload_invalid",
                severity=ReviewSeverity.ATTENTION,
                allowed_decisions=("exclude_source_artifact",),
                context={"subject": "Shortcut payload rejected"},
            ),
            active=True,
        )
        return artifact.id, extraction.id


PAYLAH_AMOUNTS = [
    ("90.00", Decimal(90)),
    ("$90.00", Decimal(90)),
    ("S$1,234.50", Decimal("1234.50")),
    ("SGD 12.30", Decimal("12.30")),
    ("550.00 via PayNow on 26 Nov 2026 at 3:05 PM", Decimal("550.00")),
]


@pytest.mark.integration
@pytest.mark.parametrize(("amount", "expected"), PAYLAH_AMOUNTS)
def test_paylah_amount_shapes_ingest(
    database: Database, tmp_path: Path, amount: str, expected: Decimal
) -> None:
    _paylah(database)
    payload = {
        "schema_version": "realtime-1",
        "source": "paylah",
        "name": "PayNow",
        "amount": amount,
        "date": "7 Mar 2026 at 9:05 PM",
    }

    status, _ = _send(_ingestion(database, tmp_path), _body(payload))

    assert status is AppleWalletCaptureStatus.ACCEPTED
    assert _only_claim(database).authorized_amount == -expected


def _paylah_payload(amount: str, date: str = "7 Mar 2026 at 9:05 PM") -> dict[str, str]:
    return {
        "schema_version": "realtime-1",
        "source": "paylah",
        "name": "PayNow",
        "amount": amount,
        "date": date,
    }


def _stored_failures(database: Database, tmp_path: Path, bodies: list[bytes]) -> None:
    """Failed Extractions as the old amount parser left them, without running the new one."""
    from billzebub.artifact_capture import ArtifactArrivalInput
    from billzebub.reviews import ReviewCondition, ReviewInbox, ReviewSeverity

    capture = ArtifactCapture(ContentAddressedStore(tmp_path), database)
    for body in bodies:
        peeked = json.loads(body)
        adapter = "paylah_shortcut" if peeked.get("source") == "paylah" else "apple_wallet_shortcut"
        artifact = capture.capture_bytes(
            body,
            ArtifactArrivalInput(
                source_type=adapter,
                media_type="application/json",
                received_at=datetime.now(UTC),
                metadata={"adapter_key": adapter},
            ),
        )
        with database.transaction() as session:
            session.add(
                Extraction(
                    id=uuid7(),
                    artifact_id=artifact.id,
                    adapter_key=adapter,
                    parser_version="2",
                    status="failed",
                    claim_count=0,
                    failure_code="invalid_amount",
                    validation_report={"failure": {"code": "invalid_amount"}},
                )
            )
            ReviewInbox.synchronize_in_session(
                session,
                ReviewCondition(
                    subject_type="source_artifact",
                    subject_id=artifact.id,
                    condition_code="shortcut_payload_invalid",
                    severity=ReviewSeverity.ATTENTION,
                    allowed_decisions=("exclude_source_artifact",),
                    context={"subject": "Shortcut payload rejected"},
                ),
                active=True,
            )


def _statement_claim(database: Database, tmp_path: Path, account_id: Any, amount: Decimal) -> None:
    from datetime import date

    from billzebub.artifact_capture import ArtifactArrivalInput

    artifact = ArtifactCapture(ContentAddressedStore(tmp_path), database).capture_bytes(
        b"synthetic statement stand-in",
        ArtifactArrivalInput(
            source_type="statement_pdf",
            media_type="application/pdf",
            received_at=datetime.now(UTC),
            metadata={},
        ),
    )
    with database.transaction() as session:
        extraction = Extraction(
            id=uuid7(),
            artifact_id=artifact.id,
            financial_account_id=account_id,
            adapter_key="synthetic-card",
            parser_version="1",
            status="accepted",
            claim_count=1,
            accepted_at=datetime.now(UTC),
        )
        session.add(extraction)
        session.flush()
        session.add(
            Claim(
                id=uuid7(),
                claim_type="statement",
                financial_account_id=account_id,
                source_artifact_id=artifact.id,
                extraction_id=extraction.id,
                raw_description="SYNTHETIC",
                posted_amount=-amount,
                posted_currency="SGD",
                posting_date=date(2026, 3, 9),
                provider_transaction_date=date(2026, 3, 8),
            )
        )


def _db_fingerprint(database: Database) -> dict[str, int]:
    from billzebub.persistence.models import ArtifactArrival

    with database.transaction() as session:
        return {
            **_counts(database),
            "arrivals": session.scalar(select(func.count()).select_from(ArtifactArrival)) or 0,
            "dismissed": session.scalar(
                select(func.count())
                .select_from(Extraction)
                .where(Extraction.dismissed_at.is_not(None))
            )
            or 0,
        }


@pytest.mark.integration
def test_replay_failed_dry_run_reports_counts_and_writes_nothing(
    database: Database, tmp_path: Path
) -> None:
    _account(database)
    paylah = _paylah(database)
    _statement_claim(database, tmp_path, paylah.id, Decimal("90.00"))
    ingestion = _ingestion(database, tmp_path)
    _send(ingestion, _body(_wallet(amount="$7.00")))  # already a Claim: duplicate below
    _stored_failures(
        database,
        tmp_path,
        [
            _body(_paylah_payload("90.00", "8 Mar 2026 at 9:05 PM")),  # create, statement match
            _body(
                _paylah_payload("550.00 via PayNow on 26 Nov", "1 Mar 2026 at 9:05 PM")
            ),  # create
            _body(_paylah_payload("$0.00")),  # ignored
            _body(_paylah_payload("USD 5.00")),  # ignored (foreign)
            _body(_paylah_payload("soon")),  # still rejected
            _body(_wallet(amount="$7.00", merchant="")),  # same as existing claim: duplicate
            _body(_wallet(instrument="Unknown Card")),  # still rejected (unmapped)
        ],
    )
    before = _db_fingerprint(database)

    report = ingestion.replay_failed()

    assert _db_fingerprint(database) == before
    assert report.applied is False
    assert report.examined == 7
    assert report.would_create == 2
    assert report.would_match == 1
    assert report.duplicate == 1
    assert report.would_ignore == {"zero_amount": 1, "foreign_currency": 1}
    assert report.still_rejected == {"invalid_amount": 1, "unmapped_card": 1}
    assert report.created == 0


@pytest.mark.integration
def test_replay_failed_apply_is_idempotent_and_covers_paylah(
    database: Database, tmp_path: Path
) -> None:
    _account(database)
    _paylah(database)
    ingestion = _ingestion(database, tmp_path)
    _stored_failures(
        database,
        tmp_path,
        [
            _body(_paylah_payload("90.00")),
            _body(_paylah_payload("$0.00")),
            _body(_paylah_payload("soon")),
        ],
    )

    first = ingestion.replay_failed(apply=True)
    second = ingestion.replay_failed(apply=True)

    assert (first.created, first.ignored) == (1, 1)
    assert first.would_create == 1
    assert (second.examined, second.would_create, second.created, second.ignored) == (1, 0, 0, 0)
    assert second.still_rejected == {"invalid_amount": 1}
    counts = _counts(database)
    assert counts["claims"] == 1
    with database.transaction() as session:
        pending = session.scalars(
            select(PendingReview).where(PendingReview.status == "pending")
        ).all()
    assert len(pending) == 1


@pytest.mark.integration
def test_dismiss_rejected_excludes_only_payload_reviews(database: Database, tmp_path: Path) -> None:
    from billzebub.shortcut_rejections import dismiss_rejected

    _account(database)
    ingestion = _ingestion(database, tmp_path)
    _send(ingestion, _body(_wallet(amount="soon")))
    _send(ingestion, b"{not-json")
    _send(ingestion, _body(_wallet(instrument="Unknown Card")))  # blocking setup review

    dry = dismiss_rejected(database, apply=False)
    assert (dry.pending, dry.dismissed) == (2, 0)
    assert dismiss_rejected(database, apply=False) == dry
    done = dismiss_rejected(database, apply=True)
    again = dismiss_rejected(database, apply=True)

    assert (done.pending, done.dismissed) == (2, 2)
    assert (again.pending, again.dismissed) == (0, 0)
    with database.transaction() as session:
        pending = session.scalars(
            select(PendingReview).where(PendingReview.status == "pending")
        ).all()
        hidden = session.scalar(
            select(func.count()).select_from(Extraction).where(Extraction.dismissed_at.is_not(None))
        )
    assert [review.condition_code for review in pending] == ["apple_wallet_unmapped_card"]
    assert hidden == 2


@pytest.mark.integration
def test_reprocess_without_any_selector_is_still_refused(
    database: Database, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="requires an extraction or artifact id"):
        _ingestion(database, tmp_path).reprocess()


@pytest.mark.integration
def test_replay_of_a_claim_accepted_by_an_older_parser_version_is_a_duplicate(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _account(database)
    ingestion = _ingestion(database, tmp_path)
    body = _body(_wallet())
    monkeypatch.setattr(AppleWalletIngestion, "_PARSER_VERSION", "2")
    assert _send(ingestion, body) == (AppleWalletCaptureStatus.ACCEPTED, False)
    monkeypatch.undo()

    assert _send(ingestion, body) == (AppleWalletCaptureStatus.ACCEPTED, True)

    assert _counts(database)["claims"] == 1
    assert _counts(database)["extractions"] == 1


@pytest.mark.integration
def test_replay_of_a_rejection_made_by_an_older_parser_version_stays_one_review(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _account(database)
    ingestion = _ingestion(database, tmp_path)
    body = _body(_wallet(amount="soon"))
    monkeypatch.setattr(AppleWalletIngestion, "_PARSER_VERSION", "2")
    _send(ingestion, body)
    monkeypatch.undo()

    assert _send(ingestion, body) == (AppleWalletCaptureStatus.REVIEW_REQUIRED, True)

    assert _counts(database)["reviews"] == 1
    assert _counts(database)["extractions"] == 1


AMBIGUOUS = [
    "12.50 fee ... 550.00",
    "12.50 fee waived; paid 550.00",
    "12.50 fee \u2026 550.00",
    "Paid 550.00 via PayNow on 26 Nov 2026, fee S$1.00",
    "$550.00 (incl. $12.50 fee)",
    "550.00 SGD, balance 1,234.00",
    "USD 12.00 and 12.00",
    "-550.00 refunded, was 550.00",
]


@pytest.mark.integration
@pytest.mark.parametrize("amount", AMBIGUOUS)
def test_notification_text_with_two_distinct_amounts_is_an_attention_review(
    database: Database, tmp_path: Path, amount: str
) -> None:
    _account(database)

    status, _ = _send(_ingestion(database, tmp_path), _body(_wallet(amount=amount)))

    assert status is AppleWalletCaptureStatus.REVIEW_REQUIRED
    assert _counts(database)["claims"] == 0
    with database.transaction() as session:
        review = session.scalars(select(PendingReview)).one()
        extraction = session.scalars(select(Extraction)).one()
    assert extraction.failure_code == "ambiguous_amount"
    assert review.condition_code == "shortcut_payload_invalid"
    assert review.severity == "attention"
    assert review.context["failure_code"] == "ambiguous_amount"
    assert review.context["subject"] == "Shortcut: more than one amount"
    assert amount in review.context["body"]


@pytest.mark.integration
def test_ambiguous_amount_quotes_a_truncated_single_line_of_the_text(
    database: Database, tmp_path: Path
) -> None:
    _account(database)
    amount = "12.50 fee\n" + "x" * 200 + " 550.00"

    _send(_ingestion(database, tmp_path), _body(_wallet(amount=amount)))

    with database.transaction() as session:
        review = session.scalars(select(PendingReview)).one()
    body = review.context["body"]
    quoted = body.split('"', 1)[1].rsplit('"', 1)[0]
    assert len(quoted) == 80
    assert quoted.endswith("...")
    assert quoted.startswith("12.50 fee x")
    assert "\n" not in quoted


REPEATED = [
    "550.00 ... 550.00",
    "Paid 550.00 via PayNow, total 550.00",
    "S$1,234.50 charged; 1234.50 SGD",
    "$550.00 (550.00)",
    "550.00 via PayNow on 26 Nov 2026 at 3:05 PM, ref 1234 5678, amount 550",
]


@pytest.mark.integration
@pytest.mark.parametrize("amount", REPEATED)
def test_notification_text_repeating_the_same_amount_counts_as_one(
    database: Database, tmp_path: Path, amount: str
) -> None:
    _account(database)

    status, _ = _send(_ingestion(database, tmp_path), _body(_wallet(amount=amount)))

    assert status is AppleWalletCaptureStatus.ACCEPTED
    claim = _only_claim(database)
    assert claim.authorized_amount in {Decimal("-550.00"), Decimal("-1234.50")}
    assert _counts(database)["reviews"] == 0


SINGLE = [
    ("550.00 via PayNow on 26 Nov 2026 at 3:05 PM", Decimal("550.00")),
    ("Paid 90.00 to Alex, ref 12345678", Decimal("90.00")),
    ("90.00", Decimal("90.00")),
]


@pytest.mark.integration
@pytest.mark.parametrize(("amount", "expected"), SINGLE)
def test_notification_text_with_one_amount_and_reference_numbers_ingests(
    database: Database, tmp_path: Path, amount: str, expected: Decimal
) -> None:
    _paylah(database)
    payload = {
        "schema_version": "realtime-1",
        "source": "paylah",
        "name": "PayNow",
        "amount": amount,
        "date": "7 Mar 2026 at 9:05 PM",
    }

    status, _ = _send(_ingestion(database, tmp_path), _body(payload))

    assert status is AppleWalletCaptureStatus.ACCEPTED
    assert _only_claim(database).authorized_amount == -expected


@pytest.mark.integration
def test_replay_failed_breakdown_lists_ambiguous_amount_separately(
    database: Database, tmp_path: Path
) -> None:
    _account(database)
    _paylah(database)
    _stored_failures(
        database,
        tmp_path,
        [
            _body(_paylah_payload("12.50 fee ... 550.00")),
            _body(_paylah_payload("550.00 ... 550.00")),
            _body(_paylah_payload("soon")),
        ],
    )

    report = _ingestion(database, tmp_path).replay_failed()

    assert report.would_create == 1
    assert report.still_rejected == {"ambiguous_amount": 1, "invalid_amount": 1}
