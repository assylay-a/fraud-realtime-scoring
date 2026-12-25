"""The messages the service accepts. Described in docs/message-format.md."""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

Id = Annotated[str, StringConstraints(min_length=1, max_length=64)]


def looks_like_card_number(value: str) -> bool:
    """13 to 19 digits that pass the checksum used on real card numbers."""
    digits = re.sub(r"[ -]", "", value)
    if not re.fullmatch(r"[0-9]{13,19}", digits):
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


class Message(BaseModel):
    # A misspelled field is an error. Ignoring it would silently weaken the score.
    model_config = ConfigDict(extra="forbid", frozen=True)


class Payment(Message):
    txn_id: Id
    timestamp: AwareDatetime
    card_id: Id  # a token, never the card number
    amount: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
    currency: Literal["USD"]  # the model has only seen dollars
    channel: Literal["ecommerce", "card_present"]
    merchant_id: Id
    mcc: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}$")]
    # Optional. The model copes without them, but scores less well.
    entry_mode: Literal["chip", "swipe", "online"] | None = None
    merchant_country: Id | None = None
    merchant_region: Id | None = None
    card_home_region: Id | None = None
    is_prepaid: bool | None = None

    @field_validator("card_id")
    @classmethod
    def _no_card_numbers(cls, value: str) -> str:
        if looks_like_card_number(value):
            raise ValueError("looks like a real card number; send a token instead")
        return value

    @field_validator("timestamp")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)

    @property
    def ms(self) -> int:
        """Milliseconds since 1970."""
        return round(self.timestamp.timestamp() * 1000)

    @property
    def cents(self) -> int:
        """Whole cents, so that running totals never pick up rounding errors."""
        return int(self.amount * 100)


class Outcome(Message):
    """The card issuer's answer to a payment that was scored."""
    txn_id: Id
    issuer_approved: bool


class FraudReport(Message):
    """A payment confirmed as fraud, usually weeks later.

    It names the merchant and day because the payment may be older than this
    service's own records.
    """
    txn_id: Id
    merchant_id: Id
    payment_date: date
