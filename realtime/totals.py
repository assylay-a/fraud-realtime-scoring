"""Running totals per card and per merchant, and the model inputs read from them.

A total such as "payments on this card in the last 24 hours" is kept up to date
instead of being counted again for every payment: a new payment is added, and
payments that have become too old are taken off. The work per payment stays
small however long a card's history is.

sql/features.sql defines the same inputs in bulk, and check.py compares the two.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass

MINUTE = 60_000  # all times here are in milliseconds
HOUR = 60 * MINUTE
DAY = 24 * HOUR
WINDOWS = {"10m": 10 * MINUTE, "1h": HOUR, "24h": DAY, "30d": 30 * DAY}

MAX_LATE = DAY  # a payment further behind its card's newest one is refused
KEEP = 30 * DAY + MAX_LATE  # so a late payment still finds a full 30 days
MOVED_WITHIN_MINUTES = 180
MIN_PAYMENTS_FOR_AVERAGE = 3

# The model's inputs, in the order it was trained on.
INPUTS = [
    "amount", "mcc", "is_online", "is_swipe", "is_foreign", "is_out_of_state", "is_prepaid", "hour",
    "card_attempts_10m", "card_attempts_1h", "card_attempts_24h", "card_spend_24h",
    "card_new_merchants_24h", "card_declines_1h", "card_declines_24h", "card_payments_30d",
    "amount_vs_card_average", "card_online_share_30d", "minutes_since_last",
    "is_new_merchant", "is_new_mcc", "is_new_country", "moved_too_fast",
    "merchant_frauds_60d", "merchant_payments_60d",
]


class TooLate(ValueError):
    """The payment is too far behind the card's newest one to be scored."""


@dataclass(slots=True)
class Event:
    """What is remembered about one payment."""
    ms: int
    txn_id: str
    cents: int
    online: bool
    place: str | None  # state or country, for in-person payments
    new_merchant: bool
    declined: bool = False


class Window:
    """Totals over the newest part of a card's payments."""
    __slots__ = ("start", "count", "cents", "online", "new_merchants", "declines")

    def __init__(self) -> None:
        self.start = 0  # position of the oldest payment still inside
        self.count = self.cents = self.online = self.new_merchants = self.declines = 0

    def add(self, e: Event) -> None:
        self.count += 1
        self.cents += e.cents
        self.online += e.online
        self.new_merchants += e.new_merchant
        self.declines += e.declined

    def drop_oldest(self, e: Event) -> None:
        self.start += 1
        self.count -= 1
        self.cents -= e.cents
        self.online -= e.online
        self.new_merchants -= e.new_merchant
        self.declines -= e.declined


class Card:
    def __init__(self) -> None:
        self.events: list[Event] = []  # oldest first
        self.windows = {name: Window() for name in WINDOWS}
        self.clock = 0  # the time the windows are correct for
        self.last_forgotten: int | None = None  # newest payment no longer in `events`
        self.merchants: set[str] = set()
        self.mccs: set[str] = set()
        self.countries: set[str] = set()

    def at(self, now: int) -> dict[str, Window]:
        """The windows as they stood at `now`, without the payment being scored."""
        if now >= self.clock:
            self._move_to(now)
            return self.windows
        if now < self.clock - MAX_LATE:
            raise TooLate("the payment is more than 24 hours behind the card's newest payment")
        # A late payment: count again, leaving out payments that came after it.
        past = {name: Window() for name in WINDOWS}
        for e in self.events:
            for name, length in WINDOWS.items():
                if now - length < e.ms <= now:
                    past[name].add(e)
        return past

    def _move_to(self, now: int) -> None:
        self.clock = now
        for name, length in WINDOWS.items():
            w = self.windows[name]
            while w.start < len(self.events) and self.events[w.start].ms <= now - length:
                w.drop_oldest(self.events[w.start])

    def add(self, e: Event) -> None:
        in_order = not self.events or e.ms >= self.events[-1].ms
        if in_order and e.ms >= self.clock:
            self._move_to(e.ms)
            self.events.append(e)
            for w in self.windows.values():
                w.add(e)
        else:
            bisect.insort(self.events, e, key=lambda x: x.ms)
            self._recount()
        self._forget_old()

    def _recount(self) -> None:
        for name, length in WINDOWS.items():
            w = self.windows[name] = Window()
            w.start = bisect.bisect_right(self.events, self.clock - length, key=lambda x: x.ms)
            for e in self.events[w.start:]:
                w.add(e)

    def _forget_old(self) -> None:
        n = bisect.bisect_right(self.events, self.clock - KEEP, key=lambda x: x.ms)
        if n:
            self.last_forgotten = self.events[n - 1].ms
            del self.events[:n]
            for w in self.windows.values():
                w.start -= n

    def decline(self, ms: int, txn_id: str) -> None:
        """The issuer said no to a payment that is already in the totals."""
        i = bisect.bisect_left(self.events, ms, key=lambda x: x.ms)
        while i < len(self.events) and self.events[i].ms == ms:
            if self.events[i].txn_id == txn_id and not self.events[i].declined:
                self.events[i].declined = True
                for w in self.windows.values():
                    w.declines += i >= w.start
                return
            i += 1

    def previous(self, now: int) -> tuple[int | None, str | None]:
        """When the card was last used, and its last in-person place if recent."""
        i = bisect.bisect_right(self.events, now, key=lambda x: x.ms)
        last = self.events[i - 1].ms if i else self.last_forgotten
        for e in reversed(self.events[:i]):
            if now // MINUTE - e.ms // MINUTE >= MOVED_WITHIN_MINUTES:
                break
            if not e.online:
                return last, e.place
        return last, None


class Merchant:
    """Payments and confirmed frauds per day."""

    def __init__(self) -> None:
        self.days: dict[int, list[int]] = {}  # day number: [payments, frauds]
        self._cached: tuple[int, int, int] | None = None

    def add(self, day: int, payments: int = 0, frauds: int = 0) -> None:
        counts = self.days.setdefault(day, [0, 0])
        counts[0] += payments
        counts[1] += frauds
        if self._cached and day < self._cached[0]:
            self._cached = None

    def history(self, day: int, delay: int) -> tuple[int, int]:
        """Frauds and payments in the 60 days that end `delay` days before `day`."""
        if not self._cached or self._cached[0] != day:
            first, end = day - delay - 60, day - delay
            inside = [c for d, c in self.days.items() if first <= d < end]
            self._cached = (day, sum(c[1] for c in inside), sum(c[0] for c in inside))
            for d in [d for d in self.days if d < first - 1]:  # one spare day for late payments
                del self.days[d]
        return self._cached[1], self._cached[2]


class Totals:
    def __init__(self, label_delay_days: int) -> None:
        self.label_delay_days = label_delay_days
        self.cards: dict[str, Card] = {}
        self.merchants: dict[str, Merchant] = {}

    def inputs(self, p) -> dict:
        """The 25 model inputs for a payment that has not been added yet.

        A late payment is compared with the payments made before it. Only the
        three "first time" inputs use everything known by now.
        """
        now = p.ms
        card = self.cards.get(p.card_id) or Card()
        w = card.at(now)
        month = w["30d"]
        last, last_place = card.previous(now)
        merchant = self.merchants.get(p.merchant_id) or Merchant()
        frauds, payments = merchant.history(now // DAY, self.label_delay_days)
        amount = p.cents / 100
        place = p.merchant_region or p.merchant_country
        in_person = p.channel == "card_present"

        ratio = None
        if month.count >= MIN_PAYMENTS_FOR_AVERAGE and month.cents > 0:
            ratio = p.cents * month.count / month.cents
        return {
            "amount": amount,
            "mcc": p.mcc,
            "is_online": not in_person,
            "is_swipe": None if p.entry_mode is None else p.entry_mode == "swipe",
            "is_foreign": p.merchant_country is not None and p.merchant_country != "US",
            "is_out_of_state": None not in (p.merchant_region, p.card_home_region)
            and p.merchant_region != p.card_home_region,
            "is_prepaid": bool(p.is_prepaid),
            "hour": now // HOUR % 24,
            "card_attempts_10m": w["10m"].count + 1,
            "card_attempts_1h": w["1h"].count + 1,
            "card_attempts_24h": w["24h"].count + 1,
            "card_spend_24h": (w["24h"].cents + p.cents) / 100,
            "card_new_merchants_24h": w["24h"].new_merchants + (p.merchant_id not in card.merchants),
            "card_declines_1h": w["1h"].declines,
            "card_declines_24h": w["24h"].declines,
            "card_payments_30d": month.count,
            "amount_vs_card_average": ratio,
            "card_online_share_30d": month.online / month.count if month.count else None,
            "minutes_since_last": None if last is None else now // MINUTE - last // MINUTE,
            "is_new_merchant": p.merchant_id not in card.merchants,
            "is_new_mcc": p.mcc not in card.mccs,
            "is_new_country": p.merchant_country is not None and p.merchant_country not in card.countries,
            "moved_too_fast": in_person and None not in (place, last_place) and place != last_place,
            "merchant_frauds_60d": frauds,
            "merchant_payments_60d": payments,
        }

    def add(self, p) -> None:
        """Count a payment that has been scored."""
        card = self.cards.setdefault(p.card_id, Card())
        online = p.channel == "ecommerce"
        card.add(Event(p.ms, p.txn_id, p.cents, online,
                       None if online else p.merchant_region or p.merchant_country,
                       p.merchant_id not in card.merchants))
        card.merchants.add(p.merchant_id)
        card.mccs.add(p.mcc)
        if p.merchant_country is not None:
            card.countries.add(p.merchant_country)
        self.merchants.setdefault(p.merchant_id, Merchant()).add(p.ms // DAY, payments=1)

    def outcome(self, p, issuer_approved: bool) -> None:
        if not issuer_approved:
            self.cards[p.card_id].decline(p.ms, p.txn_id)

    def fraud(self, merchant_id: str, day: int) -> None:
        """Count a confirmed fraud. It affects scores only once it is old enough,
        because the model learned from fraud confirmed that late."""
        self.merchants.setdefault(merchant_id, Merchant()).add(day, frauds=1)

    # Saving and loading the totals a service starts from.

    def to_dict(self) -> dict:
        return {
            "label_delay_days": self.label_delay_days,
            "cards": {
                k: {"events": [[e.ms, e.txn_id, e.cents, e.online, e.place, e.new_merchant, e.declined]
                               for e in c.events],
                    "last_forgotten": c.last_forgotten, "merchants": sorted(c.merchants),
                    "mccs": sorted(c.mccs), "countries": sorted(c.countries)}
                for k, c in self.cards.items()},
            "merchants": {k: [[d, *c] for d, c in m.days.items()] for k, m in self.merchants.items()},
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Totals":
        totals = cls(data["label_delay_days"])
        for key, c in data["cards"].items():
            card = totals.cards[key] = Card()
            card.events = [Event(*e) for e in c["events"]]
            card.last_forgotten = c["last_forgotten"]
            card.merchants, card.mccs = set(c["merchants"]), set(c["mccs"])
            card.countries = set(c["countries"])
            if card.events:
                card.clock = card.events[-1].ms
                card._recount()
        for key, days in data["merchants"].items():
            totals.merchants.setdefault(key, Merchant()).days = {d: [p, f] for d, p, f in days}
        return totals
