"""SMS behind an interface. India requires DLT-registered templates, so senders expose one
method per template (`send_otp`) rather than free text.

- ConsoleSmsSender: logs the message (dev, staging until MSG91; refused in prod by settings as
  the main sender). Demo orgs (`orgs.is_demo`, invented numbers) always use it, in every
  environment, so their codes never reach a real phone (app.state.demo_sms_sender).
- FakeSmsSender: records messages (tests)
- MSG91 comes later, behind the same interface.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from app.config import Settings
from app.log import get_logger
from app.phone import mask_phone

log = get_logger("app.sms")


class SmsSender(Protocol):
    async def send_otp(self, phone: str, code: str, ttl_s: int) -> None: ...


class ConsoleSmsSender:
    async def send_otp(self, phone: str, code: str, ttl_s: int) -> None:
        # Dev only: the code is logged so it can be typed into the app.
        log.info("otp sms (console sender, not sent)", phone=mask_phone(phone), code=code)


@dataclass
class FakeSmsSender:
    sent: list[tuple[str, str]] = field(default_factory=list)  # (phone, code)

    async def send_otp(self, phone: str, code: str, ttl_s: int) -> None:
        self.sent.append((phone, code))

    def last_code(self, phone: str) -> str | None:
        return next((c for p, c in reversed(self.sent) if p == phone), None)


def create_sms_sender(settings: Settings) -> SmsSender:
    if settings.sms_sender == "console":
        return ConsoleSmsSender()
    raise ValueError(f"unknown sms_sender {settings.sms_sender!r}")
