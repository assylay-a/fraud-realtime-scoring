"""The rules in rules.yaml."""
from __future__ import annotations

import operator

from .totals import INPUTS

COMPARE = {"==": operator.eq, "!=": operator.ne, ">": operator.gt, ">=": operator.ge,
           "<": operator.lt, "<=": operator.le}
FACTS = {*INPUTS, "merchant_fraud_rate_60d"}


class RuleError(ValueError):
    """The rules file is wrong. The service refuses to start with it."""


class Rules:
    def __init__(self, data: dict) -> None:
        self.rules = data["rules"]
        for rule in self.rules:
            if not {"id", "description", "when"} <= rule.keys() or not rule["when"]:
                raise RuleError(f"rule {rule.get('id')}: id, description and when are required")
            for name, op, _ in rule["when"]:
                if name not in FACTS or op not in COMPARE:
                    raise RuleError(f"rule {rule['id']}: unknown input or comparison in {name} {op}")

    def hits(self, inputs: dict) -> list[dict]:
        payments = inputs["merchant_payments_60d"]
        facts = {**inputs, "merchant_fraud_rate_60d":
                 inputs["merchant_frauds_60d"] / payments if payments else None}
        return [{"id": r["id"], "description": r["description"]} for r in self.rules
                if all(facts[name] is not None and COMPARE[op](facts[name], value)
                       for name, op, value in r["when"])]
