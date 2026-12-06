"""Owner-only card configuration, payment-due, and push subscription routes."""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_serializer
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from uuid6 import uuid7

from billzebub.card_payments import (
    CardPaymentWire,
    due_date_for_cycle,
    due_source,
    materialize_cycles,
    next_cycles,
    next_due_wires,
    payment_status,
)
from billzebub.config import Settings
from billzebub.payment_reminders import send_test_notification
from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    CardPaymentConfig,
    Extraction,
    FinancialAccount,
    FinancialAccountKind,
    PaymentDue,
    PushSubscription,
)
from billzebub.web_push import PushSender, WebPushSender

SGT = ZoneInfo("Asia/Singapore")


def stamp_datetime(value: datetime | None) -> datetime | None:
    """Normalize API datetimes to Asia/Singapore (+08:00)."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(SGT)


class AccountPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    active: bool | None = None
    statement_account_identifier: str | None = Field(default=None, max_length=255)
    card_payment: CardPaymentWire | None = None


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=1024)
    auth: str = Field(min_length=1, max_length=1024)


class SubscriptionPayload(BaseModel):
    endpoint: HttpUrl
    keys: SubscriptionKeys
    user_agent: str | None = Field(default=None, max_length=1024)


class SubscriptionWire(BaseModel):
    id: UUID
    name: str
    created_at: datetime
    last_success_at: datetime | None
    disabled_at: datetime | None = None
    user_agent: str | None = None
    endpoint_hash: str | None = None

    @field_serializer("created_at", "last_success_at", "disabled_at")
    def serialize_subscription_times(self, value: datetime | None) -> str | None:
        stamped = stamp_datetime(value)
        return None if stamped is None else stamped.isoformat()


class FieldSourceWire(BaseModel):
    due_date: str
    statement_balance: str
    minimum_due: str


class PaymentDueWire(BaseModel):
    id: UUID
    financial_account_id: UUID
    due_date: date
    statement_balance: Decimal | None
    minimum_due: Decimal | None
    currency: str
    paid_at: datetime | None
    paid_amount: Decimal | None
    status: str
    source: FieldSourceWire

    @field_serializer("paid_at")
    def serialize_paid_at(self, value: datetime | None) -> str | None:
        stamped = stamp_datetime(value)
        return None if stamped is None else stamped.isoformat()


class PaymentDuePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    due_date: date | None = None
    statement_balance: Decimal | None = None
    minimum_due: Decimal | None = None


class MarkPaidPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paid_amount: Decimal | None = None


def device_name(user_agent: str | None) -> str:
    if not user_agent:
        return "This device"
    tokens = (
        ("iPhone", "iPhone"),
        ("iPad", "iPad"),
        ("Android", "Android"),
        ("Mac OS", "Mac"),
        ("Macintosh", "Mac"),
        ("Windows", "Windows"),
        ("CriOS", "iPhone"),
    )
    for token, label in tokens:
        if token in user_agent:
            return label
    return "This device"


def _subscription_wire(row: PushSubscription) -> SubscriptionWire:
    return SubscriptionWire(
        id=row.id,
        name=device_name(row.user_agent),
        created_at=row.created_at,
        last_success_at=row.last_success_at,
        disabled_at=row.disabled_at,
        user_agent=row.user_agent,
        endpoint_hash=hashlib.sha256(row.endpoint.encode()).hexdigest(),
    )


def _today() -> date:
    return datetime.now(ZoneInfo("Asia/Singapore")).date()


def _payment_wire(session: Session, due: PaymentDue, today: date) -> PaymentDueWire:
    extraction = session.get(Extraction, due.extraction_id) if due.extraction_id else None
    return PaymentDueWire(
        id=due.id,
        financial_account_id=due.financial_account_id,
        due_date=due.due_date,
        statement_balance=due.statement_balance,
        minimum_due=due.minimum_due,
        currency=due.currency,
        paid_at=due.paid_at,
        paid_amount=due.paid_amount,
        status=payment_status(due, today),
        source=FieldSourceWire(
            due_date=due_source(due, extraction, "due_date"),
            statement_balance=due_source(due, extraction, "statement_balance"),
            minimum_due=due_source(due, extraction, "minimum_due"),
        ),
    )


def _window(today: date, session: Session | None = None) -> tuple[date, date]:
    start_month = today.month - 3
    start_year = today.year
    while start_month <= 0:
        start_month += 12
        start_year -= 1
    start = date(start_year, start_month, 1)
    end = today + timedelta(days=120)
    if session is None:
        return start, end
    for config in session.scalars(select(CardPaymentConfig)):
        if config.due_rule_kind is None:
            continue
        try:
            rule = CardPaymentWire.model_validate(config)
            for _cycle, due in next_cycles(rule, today):
                if due > end:
                    end = due
        except ValueError:
            continue
    return start, end


def patch_account(database: Database, account_id: UUID, payload: AccountPatch, today: date) -> None:
    with database.transaction() as session:
        account = session.get(FinancialAccount, account_id, with_for_update=True)
        if account is None:
            raise HTTPException(404, "Financial Account was not found")
        for name in payload.model_fields_set - {"card_payment"}:
            value = getattr(payload, name)
            if name == "display_name":
                if value is None or not value.strip():
                    raise HTTPException(422, "display_name is required")
                value = " ".join(value.split())
            if name == "active" and value is None:
                raise HTTPException(422, "active is required")
            setattr(account, name, value)
        if "card_payment" in payload.model_fields_set:
            if account.kind != FinancialAccountKind.CREDIT_CARD or payload.card_payment is None:
                raise HTTPException(422, "card payment configuration requires a credit card")
            config = session.get(CardPaymentConfig, account.id)
            current = CardPaymentWire.model_validate(config) if config else CardPaymentWire()
            incoming = payload.card_payment
            merged = current.persisted() | incoming.model_dump(
                exclude_unset=True, exclude={"next_due"}
            )
            if (
                merged.get("due_rule_kind")
                and "reminders_enabled" not in incoming.model_fields_set
                and (config is None or current.due_rule_kind is None)
            ):
                merged["reminders_enabled"] = True
            try:
                rule = CardPaymentWire.model_validate(merged)
                rule.validate_rule()
            except ValueError as error:
                raise HTTPException(422, "inconsistent payment due rule") from error
            if config is None:
                config = CardPaymentConfig(financial_account_id=account.id)
                session.add(config)
            for name, value in rule.persisted().items():
                setattr(config, name, value)
            materialize_cycles(session, account, rule, today)


def card_payment_for(session: Session, account_id: UUID, today: date) -> CardPaymentWire | None:
    config = session.get(CardPaymentConfig, account_id)
    if config is None:
        return None
    rule = CardPaymentWire.model_validate(config)
    rule.next_due = next_due_wires(session, account_id, rule, today)
    return rule


def _get_due(session: Session, payment_due_id: UUID) -> PaymentDue:
    due = session.get(PaymentDue, payment_due_id)
    if due is None:
        raise HTTPException(404, "payment due was not found")
    return due


def reset_payment_due(session: Session, due: PaymentDue) -> None:
    due.due_date_manual = False
    due.amount_manual = False
    if due.extraction_id is not None:
        extraction = session.get(Extraction, due.extraction_id)
        if extraction is not None:
            if extraction.payment_due_date is not None:
                due.due_date = extraction.payment_due_date
            due.statement_balance = extraction.closing_balance
            due.minimum_due = extraction.minimum_due
            return
    config = session.get(CardPaymentConfig, due.financial_account_id)
    if config is not None:
        rule = CardPaymentWire.model_validate(config)
        if rule.due_rule_kind is not None:
            due.due_date = due_date_for_cycle(rule, due.cycle_key)
    due.statement_balance = None
    due.minimum_due = None


def push_router(
    database: Database,
    settings: Settings,
    owner: Any,
    mutation: Any,
    *,
    sender: PushSender | None = None,
) -> APIRouter:
    router = APIRouter()
    transport = sender or WebPushSender(settings)

    @router.get("/api/v1/push/vapid-public-key")
    def vapid_public_key(_identity: Any = owner) -> dict[str, object]:
        enabled = bool(settings.vapid_public_key and settings.vapid_private_key_file)
        return {"enabled": enabled, "public_key": settings.vapid_public_key if enabled else None}

    @router.post("/api/v1/push-subscriptions", response_model=SubscriptionWire, status_code=201)
    def subscribe(payload: SubscriptionPayload, _identity: Any = mutation) -> SubscriptionWire:
        if payload.endpoint.scheme != "https":
            raise HTTPException(422, "push endpoint must use HTTPS")
        with database.transaction() as session:
            statement = insert(PushSubscription).values(
                id=uuid7(),
                endpoint=str(payload.endpoint),
                p256dh=payload.keys.p256dh,
                auth=payload.keys.auth,
                user_agent=payload.user_agent,
            )
            subscription = session.scalars(
                statement.on_conflict_do_update(
                    index_elements=[PushSubscription.endpoint],
                    set_={
                        "p256dh": statement.excluded.p256dh,
                        "auth": statement.excluded.auth,
                        "user_agent": statement.excluded.user_agent,
                        "disabled_at": None,
                    },
                ).returning(PushSubscription)
            ).one()
            return _subscription_wire(subscription)

    @router.get("/api/v1/push-subscriptions", response_model=list[SubscriptionWire])
    def subscriptions(_identity: Any = owner) -> list[SubscriptionWire]:
        with database.read() as session:
            rows = session.scalars(
                select(PushSubscription).order_by(
                    PushSubscription.disabled_at.is_not(None),
                    PushSubscription.created_at,
                    PushSubscription.id,
                )
            )
            return [_subscription_wire(row) for row in rows]

    @router.delete("/api/v1/push-subscriptions/{subscription_id}", status_code=204)
    def unsubscribe(subscription_id: UUID, _identity: Any = mutation) -> Response:
        with database.transaction() as session:
            subscription = session.get(PushSubscription, subscription_id)
            if subscription is None:
                raise HTTPException(404, "subscription was not found")
            session.delete(subscription)
        return Response(status_code=204)

    @router.post("/api/v1/push-subscriptions/{subscription_id}/test")
    def post_test_notification(subscription_id: UUID, _identity: Any = mutation) -> dict[str, bool]:
        with database.transaction() as session:
            result = send_test_notification(session, transport, subscription_id)
        errors: dict[str, tuple[int, str]] = {
            "missing": (404, "subscription_not_found"),
            "disabled": (409, "subscription_disabled"),
            "gone": (410, "subscription_gone"),
            "unconfigured": (503, "push_not_configured"),
            "failed": (502, "push_delivery_failed"),
        }
        if result != "sent":
            status, detail = errors[result]
            raise HTTPException(status, detail)
        return {"sent": True}

    @router.get("/api/v1/payment-dues", response_model=list[PaymentDueWire])
    def list_payment_dues(
        _identity: Any = owner,
        account_id: UUID | None = None,
    ) -> list[PaymentDueWire]:
        day = _today()
        with database.read() as session:
            start, end = _window(day, session)
            query = (
                select(PaymentDue)
                .where(PaymentDue.due_date >= start, PaymentDue.due_date <= end)
                .order_by(PaymentDue.due_date, PaymentDue.id)
            )
            if account_id is not None:
                query = query.where(PaymentDue.financial_account_id == account_id)
            return [_payment_wire(session, row, day) for row in session.scalars(query)]

    @router.get("/api/v1/payment-dues/{payment_due_id}", response_model=PaymentDueWire)
    def get_payment_due(payment_due_id: UUID, _identity: Any = owner) -> PaymentDueWire:
        with database.read() as session:
            return _payment_wire(session, _get_due(session, payment_due_id), _today())

    @router.patch("/api/v1/payment-dues/{payment_due_id}", response_model=PaymentDueWire)
    def patch_payment_due(
        payment_due_id: UUID, payload: PaymentDuePatch, _identity: Any = mutation
    ) -> PaymentDueWire:
        if not payload.model_fields_set:
            raise HTTPException(422, "payment due patch is empty")
        with database.transaction() as session:
            due = _get_due(session, payment_due_id)
            if "due_date" in payload.model_fields_set:
                if payload.due_date is None:
                    raise HTTPException(422, "due_date is required")
                due.due_date = payload.due_date
                due.due_date_manual = True
            if "statement_balance" in payload.model_fields_set:
                due.statement_balance = payload.statement_balance
                due.amount_manual = True
            if "minimum_due" in payload.model_fields_set:
                due.minimum_due = payload.minimum_due
                due.amount_manual = True
            return _payment_wire(session, due, _today())

    @router.post("/api/v1/payment-dues/{payment_due_id}/reset", response_model=PaymentDueWire)
    def reset_due(payment_due_id: UUID, _identity: Any = mutation) -> PaymentDueWire:
        with database.transaction() as session:
            due = _get_due(session, payment_due_id)
            reset_payment_due(session, due)
            return _payment_wire(session, due, _today())

    @router.post("/api/v1/payment-dues/{payment_due_id}/paid", response_model=PaymentDueWire)
    def mark_paid(
        payment_due_id: UUID,
        payload: MarkPaidPayload | None = None,
        _identity: Any = mutation,
    ) -> PaymentDueWire:
        with database.transaction() as session:
            due = _get_due(session, payment_due_id)
            if due.paid_at is None:
                due.paid_at = datetime.now(SGT)
                amount = payload.paid_amount if payload is not None else None
                due.paid_amount = due.statement_balance if amount is None else amount
            return _payment_wire(session, due, _today())

    @router.post("/api/v1/payment-dues/{payment_due_id}/undo-paid", response_model=PaymentDueWire)
    def undo_paid(payment_due_id: UUID, _identity: Any = mutation) -> PaymentDueWire:
        with database.transaction() as session:
            due = _get_due(session, payment_due_id)
            due.paid_at = None
            due.paid_amount = None
            return _payment_wire(session, due, _today())

    return router
