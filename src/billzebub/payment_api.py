"""Owner-only card configuration and push subscription routes."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, HttpUrl
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from uuid6 import uuid7

from billzebub.card_payments import CardPaymentWire, materialize_cycles
from billzebub.config import Settings
from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    CardPaymentConfig,
    FinancialAccount,
    FinancialAccountKind,
    PushSubscription,
)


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
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    created_at: datetime
    user_agent: str | None
    last_success_at: datetime | None
    disabled_at: datetime | None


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
            rule = CardPaymentWire.model_validate(
                current.model_dump() | payload.card_payment.model_dump(exclude_unset=True)
            )
            try:
                rule.validate_rule()
            except ValueError as error:
                raise HTTPException(422, "inconsistent payment due rule") from error
            if config is None:
                config = CardPaymentConfig(financial_account_id=account.id)
                session.add(config)
            for name, value in rule.model_dump().items():
                setattr(config, name, value)
            materialize_cycles(session, account, rule, today)


def push_router(database: Database, settings: Settings, owner: Any, mutation: Any) -> APIRouter:
    router = APIRouter()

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
            return SubscriptionWire.model_validate(subscription)

    @router.get("/api/v1/push-subscriptions", response_model=list[SubscriptionWire])
    def subscriptions(_identity: Any = owner) -> list[SubscriptionWire]:
        with database.read() as session:
            return [
                SubscriptionWire.model_validate(row)
                for row in session.scalars(
                    select(PushSubscription).order_by(
                        PushSubscription.created_at, PushSubscription.id
                    )
                )
            ]

    @router.delete("/api/v1/push-subscriptions/{subscription_id}", status_code=204)
    def unsubscribe(subscription_id: UUID, _identity: Any = mutation) -> Response:
        with database.transaction() as session:
            subscription = session.get(PushSubscription, subscription_id)
            if subscription is None:
                raise HTTPException(404, "subscription was not found")
            session.delete(subscription)
        return Response(status_code=204)

    return router
