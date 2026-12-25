"""The HTTP service. Messages are described in docs/message-format.md.

One process handles one message at a time, so two payments on the same card can
never read the totals at the same moment.
"""
from __future__ import annotations

from collections import Counter, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from threadpoolctl import threadpool_limits

from .messages import FraudReport, Outcome, Payment
from .scorer import Conflict, Scorer, Unknown
from .totals import TooLate

SCREEN = Path(__file__).parent / "static" / "index.html"
MAX_AHEAD = timedelta(minutes=5)


class Live:
    """What the screen shows. Covers the time since the service started."""

    def __init__(self) -> None:
        self.decisions: Counter = Counter()
        self.latest: deque = deque(maxlen=12)
        self.alerts: deque = deque(maxlen=30)
        self.times: deque = deque(maxlen=2000)

    def add(self, p: Payment, result: dict) -> None:
        self.decisions[result["decision"]] += 1
        self.times.append(result["took_ms"])
        shown = {**result, "timestamp": p.timestamp.isoformat(), "amount": str(p.amount),
                 "card": p.card_id[-6:], "channel": p.channel,
                 "place": p.merchant_region or p.merchant_country}
        self.latest.appendleft(shown)
        if result["decision"] != "approve":
            self.alerts.appendleft(shown)

    def to_dict(self) -> dict:
        times = sorted(self.times)
        return {"decisions": dict(self.decisions), "latest": list(self.latest), "alerts": list(self.alerts),
                "times": {"median": times[len(times) // 2], "p99": times[int(len(times) * 0.99)],
                          "count": len(times)} if times else None}


def create_app(scorer: Scorer) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_):
        # For one payment, sharing the model's work between threads costs more than it saves.
        with threadpool_limits(1):
            yield
        scorer.store.close()

    app = FastAPI(title="Real-time fraud scoring demo", lifespan=lifespan)
    live = Live()

    # These functions are async without waiting for anything. That is what makes
    # the service finish one message before it starts the next.
    @app.post("/v1/payments")
    async def score(p: Payment):
        # One wrong clock must not push a card's real history out of the totals.
        if p.timestamp > datetime.now(timezone.utc) + MAX_AHEAD:
            return problem(422, "timestamp is in the future")
        result = scorer.score(p)
        if not result["repeat"]:
            live.add(p, result)
        return result

    @app.post("/v1/outcomes")
    async def outcome(o: Outcome):
        scorer.outcome(o)
        return {"ok": True}

    @app.post("/v1/fraud-reports")
    async def fraud_report(f: FraudReport):
        scorer.fraud_report(f)
        return {"ok": True}

    @app.get("/v1/health")
    async def health():
        m = scorer.model
        return {"status": "ok" if m else "rules only", "model_version": m and m.version,
                "limits": m and m.limits, "recovered_messages": scorer.recovered}

    @app.get("/v1/live")
    async def live_state():
        return {**live.to_dict(), **await health()}

    @app.get("/", include_in_schema=False)
    async def screen():
        return FileResponse(SCREEN)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError):
        # The standard answer repeats the bad value, which could be a card number.
        errors = [{"field": ".".join(str(x) for x in e["loc"][1:]), "problem": e["msg"]} for e in exc.errors()]
        return JSONResponse({"error": "the message is not valid", "details": errors}, 422)

    app.add_exception_handler(Conflict, lambda _, exc: problem(409, str(exc)))
    app.add_exception_handler(TooLate, lambda _, exc: problem(422, str(exc)))
    app.add_exception_handler(Unknown, lambda _, exc: problem(404, exc.args[0]))
    return app


def problem(status: int, text: str) -> JSONResponse:
    return JSONResponse({"error": text}, status)
