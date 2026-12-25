"""Decides on one payment at a time."""
from __future__ import annotations

import logging
import time
from datetime import date

from .messages import FraudReport, Outcome, Payment
from .model import Model
from .rules import Rules
from .store import Store
from .totals import Totals

log = logging.getLogger("realtime")
EPOCH = date(1970, 1, 1).toordinal()


class Conflict(ValueError):
    """The same ID was already used for a different message."""


class Unknown(LookupError):
    """The message is about a payment that was never scored."""


class Scorer:
    def __init__(self, totals: Totals, model: Model | None, rules: Rules, store: Store) -> None:
        self.totals, self.model, self.rules, self.store = totals, model, rules, store
        self.recovered = self._recover()

    def score(self, p: Payment) -> dict:
        started = time.perf_counter()
        if seen := self.store.find("payment", p.txn_id):
            if Payment.model_validate_json(seen[0]) != p:
                raise Conflict(f"txn_id {p.txn_id} was already used for another payment")
            return {**seen[1], "repeat": True}  # a retry must not count as another attempt

        inputs = self.totals.inputs(p)
        hits = self.rules.hits(inputs)
        result = self._by_model(inputs) or self._by_rules(hits)
        result = {"txn_id": p.txn_id, **result, "rules_hit": hits}
        self.store.add("payment", p.txn_id, p.model_dump_json(), result, inputs)
        self.totals.add(p)
        return {**result, "repeat": False, "took_ms": round((time.perf_counter() - started) * 1000, 3)}

    def _by_model(self, inputs: dict) -> dict | None:
        if self.model is None:
            return None
        try:
            score, limits = self.model.score(inputs), self.model.limits
            decision = ("decline" if score >= limits["decline"]
                        else "review" if score >= limits["review"] else "approve")
            reasons = [] if decision == "approve" else self.model.reasons(inputs)
        except Exception:  # whatever went wrong, the payment still needs an answer
            log.exception("the model failed; the rules decide")
            return None
        return {"decision": decision, "score": score, "decided_by": "model",
                "model_version": self.model.version, "reasons": reasons}

    @staticmethod
    def _by_rules(hits: list[dict]) -> dict:
        """The fallback. It never declines, because the rules are often wrong."""
        return {"decision": "review" if hits else "approve", "score": None, "decided_by": "rules",
                "model_version": None, "reasons": []}

    def outcome(self, o: Outcome) -> None:
        payment = self.store.find("payment", o.txn_id)
        if not payment:
            raise Unknown(f"txn_id {o.txn_id} was never scored")
        if self._is_new("outcome", o):
            self.totals.outcome(Payment.model_validate_json(payment[0]), o.issuer_approved)

    def fraud_report(self, f: FraudReport) -> None:
        if self._is_new("fraud", f):
            self._count_fraud(f)

    def _count_fraud(self, f: FraudReport) -> None:
        self.totals.fraud(f.merchant_id, f.payment_date.toordinal() - EPOCH)

    def _is_new(self, kind: str, message) -> bool:
        body = message.model_dump_json()
        if seen := self.store.find(kind, message.txn_id):
            if seen[0] != body:
                raise Conflict(f"a different {kind} message was already sent for txn_id {message.txn_id}")
            return False
        self.store.add(kind, message.txn_id, body)
        return True

    def _recover(self) -> int:
        """Go through the stored messages again, without scoring."""
        n, payments = 0, {}
        for kind, txn_id, body in self.store.history():
            n += 1
            if kind == "payment":
                payments[txn_id] = p = Payment.model_validate_json(body)
                self.totals.add(p)
            elif kind == "outcome":
                # Issuers answer once per payment, so it can be dropped here.
                o = Outcome.model_validate_json(body)
                self.totals.outcome(payments.pop(txn_id), o.issuer_approved)
            else:
                self._count_fraud(FraudReport.model_validate_json(body))
        return n
