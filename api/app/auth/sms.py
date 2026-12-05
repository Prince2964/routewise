"""SMS behind an interface. India requires DLT-registered templates, so senders expose one
method per template (`send_otp`, `send_delivery_code`, `send_tracking_link`) rather than free
text. Until the DLT templates (and WhatsApp's) are approved, customers' tracking links (#18) go
through the console sender too.

- ConsoleSmsSender: logs the message (dev, staging until MSG91; refused in prod by settings as
  the main sender). Demo orgs (`orgs.is_demo`, invented numbers) always use it, in every
  environment, so their codes never reach a real phone (app.state.demo_sms_sender).
- FakeSmsSender: records messages (tests)
- MSG91 comes later, behind the same interface.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.config import Settings
from app.log import get_logger
from app.phone import mask_phone

log = get_logger("app.sms")

TrackingText = Literal["started", "next"]


class SmsSender(Protocol):
    async def send_otp(self, phone: str, code: str, ttl_s: int) -> None: ...

    async def send_delivery_code(
        self, phone: str, code: str, *, org_name: str, order_ref: str
    ) -> None:
        """To the customer (#16): "{code} is the delivery code for your order {order_ref} from
        {org_name}. Share it with the driver only when you receive the order." """
        ...

    async def send_tracking_link(
        self, phone: str, url: str, *, org_name: str, order_ref: str, kind: TrackingText
    ) -> None:
        """To the customer (#18). "started": "Your order {order_ref} from {org_name} is on its
        way. Track it: {url}". "next": "Your order {order_ref} from {org_name} is next. Track
        it: {url}" """
        ...


class ConsoleSmsSender:
    async def send_otp(self, phone: str, code: str, ttl_s: int) -> None:
        # Dev only: the code is logged so it can be typed into the app.
        log.info("otp sms (console sender, not sent)", phone=mask_phone(phone), code=code)

    async def send_delivery_code(
        self, phone: str, code: str, *, org_name: str, order_ref: str
    ) -> None:
        # Dev only (and demo orgs): the one place a delivery code is ever logged.
        log.info(
            "delivery code sms (console sender, not sent)", phone=mask_phone(phone), code=code,
            order_ref=order_ref,
        )  # fmt: skip

    async def send_tracking_link(
        self, phone: str, url: str, *, org_name: str, order_ref: str, kind: TrackingText
    ) -> None:
        # The link opens the customer's tracking page: logged only by this sender.
        log.info(
            "tracking link sms (console sender, not sent)", phone=mask_phone(phone), url=url,
            order_ref=order_ref, kind=kind,
        )  # fmt: skip


@dataclass
class FakeSmsSender:
    sent: list[tuple[str, str]] = field(default_factory=list)  # (phone, code)
    delivery_codes: list[tuple[str, str, str]] = field(default_factory=list)  # (phone, code, ref)
    fail_delivery_codes: bool = False
    tracking_links: list[tuple[str, str, str, str]] = field(
        default_factory=list
    )  # phone, url, ref, kind
    fail_tracking_links: bool = False

    async def send_otp(self, phone: str, code: str, ttl_s: int) -> None:
        self.sent.append((phone, code))

    async def send_delivery_code(
        self, phone: str, code: str, *, org_name: str, order_ref: str
    ) -> None:
        if self.fail_delivery_codes:
            raise RuntimeError("fake SMS gateway is down")
        self.delivery_codes.append((phone, code, order_ref))

    async def send_tracking_link(
        self, phone: str, url: str, *, org_name: str, order_ref: str, kind: TrackingText
    ) -> None:
        if self.fail_tracking_links:
            raise RuntimeError("fake SMS gateway is down")
        self.tracking_links.append((phone, url, order_ref, kind))

    def delivery_code(self, order_ref: str) -> str | None:
        """The latest code texted for this order."""
        return next((c for _, c, r in reversed(self.delivery_codes) if r == order_ref), None)

    def last_code(self, phone: str) -> str | None:
        return next((c for p, c in reversed(self.sent) if p == phone), None)


def create_sms_sender(settings: Settings) -> SmsSender:
    if settings.sms_sender == "console":
        return ConsoleSmsSender()
    raise ValueError(f"unknown sms_sender {settings.sms_sender!r}")
