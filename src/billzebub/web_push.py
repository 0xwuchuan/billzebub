"""Web Push transport; sensitive subscription data never enters logs."""

from __future__ import annotations

import json
import logging
from typing import Protocol

from pywebpush import WebPushException, webpush  # type: ignore[import-untyped]

from billzebub.config import Settings
from billzebub.persistence.models import PushSubscription

logger = logging.getLogger(__name__)


class PushDeliveryError(Exception):
    def __init__(self, status_code: int | None = None) -> None:
        super().__init__("web push delivery failed")
        self.status_code = status_code


class PushSender(Protocol):
    @property
    def enabled(self) -> bool: ...

    def send(self, subscription: PushSubscription, payload: dict[str, str]) -> None: ...


class WebPushSender:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.enabled = bool(settings.vapid_public_key and settings.vapid_private_key_file)
        if not self.enabled:
            logger.info("web push disabled: BILLZEBUB_VAPID_* not configured")

    def send(self, subscription: PushSubscription, payload: dict[str, str]) -> None:
        if not self.enabled or self.settings.vapid_private_key_file is None:
            return
        try:
            # py-vapid reads the PEM file at send time, never at settings construction.
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=json.dumps(payload),
                vapid_private_key=str(self.settings.vapid_private_key_file),
                vapid_claims={"sub": self.settings.vapid_contact},
                timeout=15,
            )
        except WebPushException as error:
            response = error.response
            raise PushDeliveryError(
                response.status_code if response is not None else None
            ) from None
        except Exception:
            # Library exceptions can contain keys or endpoint URLs.
            raise PushDeliveryError() from None
