"""Sends a month of past payments to the running service and measures the answers."""
from __future__ import annotations

import json
import time
from collections import Counter

import httpx

from .common import RESULTS
from .prepare import REPLAY

TARGET_MS = 20


def replay(url: str, rate: float | None, limit: int | None, save: bool) -> None:
    """With `rate`, payments leave on a fixed timetable, and waiting behind a slow
    payment counts as response time. Without it, each waits for the last answer."""
    counts, by, times, n = Counter(), Counter(), [], 0
    with httpx.Client(base_url=url, timeout=10) as client, open(REPLAY, encoding="utf-8") as f:
        health = client.get("/v1/health").raise_for_status().json()
        began = time.perf_counter()
        for line in f:
            m = json.loads(line)
            if m["kind"] == "fraud":
                client.post("/v1/fraud-reports", json=m["body"]).raise_for_status()
                continue
            if limit is not None and n >= limit:
                break
            due = time.perf_counter()
            if rate:
                due = began + n / rate
                time.sleep(max(0.0, due - time.perf_counter()))
            answer = client.post("/v1/payments", json=m["body"]).raise_for_status().json()
            times.append((time.perf_counter() - due) * 1000)
            if answer["repeat"]:
                raise SystemExit("These payments were already sent. Restart the service with: serve --fresh")
            client.post("/v1/outcomes", json={"txn_id": m["body"]["txn_id"],
                                              "issuer_approved": m["issuer_approved"]}).raise_for_status()
            counts[answer["decision"], m["is_fraud"]] += 1
            by[answer["decided_by"]] += 1
            n += 1
        took = time.perf_counter() - began
    if not n:
        raise SystemExit("Nothing was sent.")
    text = summary(counts, by, sorted(times), took, rate, health)
    print(text)
    if save:
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / "replay.md").write_text(text, encoding="utf-8")


def summary(counts: Counter, by: Counter, times: list[float], took: float, rate, health: dict) -> str:
    n = len(times)
    at = lambda q: times[min(n - 1, int(n * q))]
    frauds = sum(v for (_, fraud), v in counts.items() if fraud)
    of = lambda part, whole: f" ({part / whole:.1%})" if whole else ""
    rows = "\n".join(
        f"| {d.capitalize()} | {counts[d, True] + counts[d, False]:,} | {counts[d, True]:,} | {counts[d, False]:,} |"
        for d in ("approve", "review", "decline"))
    caught = counts["review", True] + counts["decline", True]
    within = sum(t <= TARGET_MS for t in times)
    pace = f"at a fixed {rate:g} payments per second" if rate else "one after another, as fast as answers came"
    return f"""# Replay through the running service

Written by `python -m realtime replay`. {n:,} payments were sent {pace}. Model `{health['model_version']}`. Decided by the model: {by['model']:,}, by the fallback rules: {by['rules']:,}.

## Decisions

| Decision | Payments | Fraud | Genuine |
| --- | --- | --- | --- |
{rows}

- **Fraud stopped or sent to review:** {caught:,} of {frauds:,}{of(caught, frauds)}
- **Genuine payments declined:** {counts['decline', False]:,}
- **Genuine payments sent to review:** {counts['review', False]:,}

## Response time

Measured by the sender, from sending a payment to having the answer.

| Half of payments within | 95 of 100 within | 99 of 100 within | 999 of 1,000 within | Slowest |
| --- | --- | --- | --- | --- |
| {at(.5):.1f} ms | {at(.95):.1f} ms | {at(.99):.1f} ms | {at(.999):.1f} ms | {times[-1]:.1f} ms |

- **Target:** {TARGET_MS} ms for 99 of 100 payments. {within / n:.2%} met it.
- **Pace:** {n / took:,.0f} payments per second, each followed by its issuer answer.

The sender and the service ran on the same computer, so no real network is included. The payments are synthetic, and the month plays out as it did originally: declining a payment does not stop the card's later ones.
"""
