"""Compares the live inputs with the SQL ones, for every payment in the test period.

If they differed, the model would be scoring something it never learned from.
"""
from __future__ import annotations

import math
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta

from .common import RESULTS, load_yaml
from .prepare import PAYMENT_COLUMNS, connect, fraud_reports, payment, rows, starting_totals
from .totals import INPUTS


def same(live, bulk) -> bool:
    if live is None or bulk is None:
        return live is None and bulk is None
    if isinstance(live, float) or isinstance(bulk, float):
        return math.isclose(live, bulk, rel_tol=1e-9)
    return live == bulk


def compare(con, start: date, end: date, label_delay: int) -> tuple[int, Counter]:
    """Feed the payments through the live totals, one at a time and in order."""
    totals = starting_totals(con, start, label_delay)
    reports = fraud_reports(con, start, end, label_delay)
    different, n = Counter(), 0
    columns = ", ".join(f"t.{c.strip()}" for c in PAYMENT_COLUMNS.split(","))
    bulk = ", ".join(f"f.{name} as bulk_{name}" for name in INPUTS)
    for r in rows(con, f"select {columns}, t.issuer_approved, {bulk} from transactions t "
                  "join features f using (txn_id) where t.event_ts >= ? and t.event_ts < ? "
                  "order by t.event_ts, t.source_row", [start, end + timedelta(days=1)]):
        while reports and reports[0][0] <= r["event_ts"].date():
            report = reports.popleft()[1]
            day = date.fromisoformat(report["payment_date"])
            totals.fraud(report["merchant_id"], (day - date(1970, 1, 1)).days)
        expected = {name: r.pop(f"bulk_{name}") for name in INPUTS}
        approved = r.pop("issuer_approved")
        p = payment(r)
        live = totals.inputs(p)
        different.update(name for name in INPUTS if not same(live[name], expected[name]))
        totals.add(p)
        totals.outcome(p, approved)
        n += 1
    return n, different


def _month(job) -> tuple[int, Counter]:
    con = connect(read_only=True)
    con.execute("set threads = 1")
    try:
        return compare(con, *job)
    finally:
        con.close()


def months(start: date, end: date):
    while start <= end:
        following = (start.replace(day=1) + timedelta(days=32)).replace(day=1)
        yield start, min(end, following - timedelta(days=1))
        start = following


def check() -> bool:
    """Each month starts from its own starting totals, so those are tested too."""
    config = load_yaml("config.yaml")
    start, end = config["windows"]["test"]
    jobs = [(a, b, config["label_delay_days"]) for a, b in months(start, end)]
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        done = list(pool.map(_month, jobs))
    n, different = sum(d[0] for d in done), sum((d[1] for d in done), Counter())
    lines = "\n".join(f"| `{name}` | {different[name]:,} |" for name in INPUTS)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "input-check.md").write_text(f"""# Live inputs compared with SQL

Written by `python -m realtime check`. Every payment from {start} to {end} went through the running totals one at a time, and all {len(INPUTS)} inputs were compared with the SQL version the model was trained on.

**{n:,} payments, {n * len(INPUTS):,} values compared, {sum(different.values()):,} differences.**

| Input | Payments that differ |
| --- | --- |
{lines}

Decimal values count as equal when they agree to nine digits.
""", encoding="utf-8")
    print(f"{n:,} payments, {sum(different.values()):,} differences")
    return not different
