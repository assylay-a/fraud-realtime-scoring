"""Everything done before the service starts: data, model, limits, starting totals."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import urllib.request
import zipfile
from collections import deque
from datetime import date, datetime, timedelta

import duckdb

from . import model
from .common import DATA, RESULTS, ROOT, load_yaml
from .messages import Payment
from .totals import DAY, KEEP, Card, Event, Merchant, Totals

DATABASE = DATA / "work.duckdb"
START = DATA / "start.json.gz"
REPLAY = DATA / "replay.jsonl"
PAYMENT_COLUMNS = ("txn_id, event_ts, card_id, amount, channel, merchant_id, mcc, entry_mode, "
                   "merchant_country, merchant_region, card_home_region, is_prepaid")


def connect(read_only: bool = False) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(DATABASE), read_only=read_only)
    # The cards are synthetic. For real ones the salt must be secret, because
    # with this default anyone could rebuild tokens from a list of card numbers.
    con.execute("set variable token_salt = ?", [os.environ.get("TOKEN_SALT", "demo-only")])
    return con


def download(config: dict) -> None:
    folder = DATA / "raw"
    if all((folder / f).exists() for f in config["files"].values()):
        return
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / "download.zip"
    print("Downloading about 280 MB")
    urllib.request.urlretrieve(config["download"], archive)
    with zipfile.ZipFile(archive) as z:
        for name in config["files"].values():
            z.extract(name, folder)
    archive.unlink()


def build_tables(con, config: dict, folder=DATA / "raw") -> None:
    for name, file in config["files"].items():
        con.execute(f"create or replace table {name} as select * from "
                    "read_csv(?, all_varchar = true, header = true)", [str(folder / file)])
    con.execute((ROOT / "sql/transactions.sql").read_text(encoding="utf-8"))
    con.execute("drop table raw_transactions")
    con.execute(f"set variable features_from = timestamp '{config['features_from']}'")
    con.execute(f"set variable label_delay = {int(config['label_delay_days'])}")
    con.execute((ROOT / "sql/features.sql").read_text(encoding="utf-8"))


def window(con, dates):
    start, end = dates
    return con.execute("select * from features where event_ts >= ?::date and event_ts < ?::date + 1 "
                       "order by event_ts, source_row", [str(start), str(end)]).df()


def payment(row: dict) -> Payment:
    """One row as a message. The source has no time zone, so UTC is assumed."""
    row = dict(row)
    return Payment(timestamp=row.pop("event_ts").isoformat() + "+00:00", currency="USD", **row)


def rows(con, sql: str, values: list):
    """Query results as dictionaries, without holding them all in memory."""
    result = con.execute(sql, values)
    names = [d[0] for d in result.description]
    while batch := result.fetchmany(20_000):
        for r in batch:
            yield dict(zip(names, r))


def ms(value: datetime) -> int:
    return (value - datetime(1970, 1, 1)) // timedelta(milliseconds=1)


def starting_totals(con, start: date, label_delay: int) -> Totals:
    """The totals a service would hold at midnight on `start`.

    Frauds not yet confirmed by then are left out. They arrive later as reports,
    the first of them on `start` itself.
    """
    totals = Totals(label_delay)
    keep_from = datetime.combine(start, datetime.min.time()) - timedelta(milliseconds=KEEP)
    cards = con.execute("""
        select card_id, list(distinct merchant_id), list(distinct mcc),
            list(distinct merchant_country) filter (merchant_country is not null),
            max(event_ts) filter (event_ts <= ?)
        from transactions where not is_refund and event_ts < ? group by 1""", [keep_from, start])
    for card_id, merchants, mccs, countries, last in cards.fetchall():
        card = totals.cards[card_id] = Card()
        card.merchants, card.mccs, card.countries = set(merchants), set(mccs), set(countries or ())
        card.last_forgotten = last and ms(last)
    events = con.execute("""
        select t.card_id, t.event_ts, t.txn_id, (t.amount * 100)::bigint, t.channel = 'ecommerce',
            case when t.channel = 'card_present' then coalesce(t.merchant_region, t.merchant_country) end,
            f.is_new_merchant, not t.issuer_approved
        from transactions t join features f using (txn_id)
        where t.event_ts > ? and t.event_ts < ? order by t.event_ts, t.source_row""", [keep_from, start])
    for card_id, ts, *rest in events.fetchall():
        totals.cards[card_id].add(Event(ms(ts), *rest))
    days = con.execute("""
        select merchant_id, event_ts::date as day, count(*),
            count(*) filter (is_fraud and event_ts::date < ?::date - ?)
        from transactions where not is_refund and event_ts < ? and event_ts >= ?::date - ? group by 1, 2""",
        [start, label_delay + 1, start, start, label_delay + 62])
    for merchant_id, day, payments, frauds in days.fetchall():
        totals.merchants.setdefault(merchant_id, Merchant()).add(
            ms(datetime.combine(day, datetime.min.time())) // DAY, payments, frauds)
    return totals


def fraud_reports(con, start: date, end: date, label_delay: int) -> deque[tuple[date, dict]]:
    """Reports with the day they arrive, oldest first: the first day the model may count them."""
    found: deque[tuple[date, dict]] = deque()
    wait = timedelta(days=label_delay + 1)
    for txn_id, merchant_id, day in con.execute(
            "select txn_id, merchant_id, event_ts::date from transactions where is_fraud and not is_refund "
            "and event_ts::date between ? and ? order by event_ts, source_row", [start - wait, end - wait]).fetchall():
        found.append((day + wait,
                      {"txn_id": txn_id, "merchant_id": merchant_id, "payment_date": day.isoformat()}))
    return found


def write_replay(con, start: date, end: date, label_delay: int) -> int:
    """The month as a list of messages. is_fraud is for measuring; it is never sent."""
    reports, n = fraud_reports(con, start, end, label_delay), 0
    with open(REPLAY, "w", encoding="utf-8") as f:
        for r in rows(con, f"select {PAYMENT_COLUMNS}, issuer_approved, is_fraud from transactions "
                      "where not is_refund and event_ts >= ? and event_ts < ? order by event_ts, source_row",
                      [start, end + timedelta(days=1)]):
            while reports and reports[0][0] <= r["event_ts"].date():
                f.write(json.dumps({"kind": "fraud", "body": reports.popleft()[1]}) + "\n")
            truth = {k: r.pop(k) for k in ("issuer_approved", "is_fraud")}
            f.write(json.dumps({"kind": "payment", "body": payment(r).model_dump(mode="json"), **truth}) + "\n")
            n += 1
    return n


def measure(scores, frame, limits: dict) -> dict:
    fraud = frame["is_fraud"].to_numpy(dtype=bool)
    decline, alert = scores >= limits["decline"], scores >= limits["review"]
    return {"payments": len(frame), "frauds": int(fraud.sum()),
            "declined": int(decline.sum()), "declined_fraud": int((decline & fraud).sum()),
            "reviewed": int((alert & ~decline).sum()), "reviewed_fraud": int((alert & ~decline & fraud).sum())}


def fit(con, config: dict) -> dict:
    windows = config["windows"]
    frame = window(con, windows["train"])
    m = model.train(frame)
    tune, test = window(con, windows["tune"]), window(con, windows["test"])
    scored = {name: m.predict_proba(model.table(f))[:, 1] for name, f in (("tune", tune), ("test", test))}
    limits = model.choose_limits(scored["tune"], tune["is_fraud"].to_numpy(dtype=bool), **config["limits"])
    return model.save(m, DATA, {
        "trained_on": [str(d) for d in windows["train"]], "limits_set_on": [str(d) for d in windows["tune"]],
        "limits": limits, "usual": model.usual_values(frame),
        "tune": measure(scored["tune"], tune, limits), "test": measure(scored["test"], test, limits)})


def report(info: dict) -> None:
    def line(name, key):
        m = info[key]
        right = lambda n, d: f"{n / d:.1%}" if d else "-"
        caught = m["declined_fraud"] + m["reviewed_fraud"]
        return (f"| {name} | {m['payments']:,} | {caught:,} of {m['frauds']:,} ({right(caught, m['frauds'])}) "
                f"| {m['declined']:,} ({right(m['declined_fraud'], m['declined'])} fraud) "
                f"| {m['reviewed']:,} ({right(m['reviewed_fraud'], m['reviewed'])} fraud) |")

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "model.md").write_text(f"""# Model and limits

Written by `python -m realtime prepare`. Model `{info['version']}`, trained on {' to '.join(info['trained_on'])}.

- **Review** from a score of {info['limits']['review']:.4f}.
- **Decline** from a score of {info['limits']['decline']:.4f}.

| Period | Payments | Fraud caught | Declined | Sent to review |
| --- | --- | --- | --- | --- |
{line('Limits set here (Sep to Nov 2018)', 'tune')}
{line('Test (Jan to 27 Oct 2019)', 'test')}

The payments are synthetic. The figures show that the method works, not how much real fraud it would stop.
""", encoding="utf-8")


def prepare() -> None:
    config = load_yaml("config.yaml")
    DATA.mkdir(exist_ok=True)
    download(config)
    con = connect()
    print("Cleaning the data and calculating the inputs in SQL")
    build_tables(con, config)
    print("Training the model and setting the limits")
    report(fit(con, config))
    print("Working out the starting totals")
    start, end = config["replay"]
    data = json.dumps(starting_totals(con, start, config["label_delay_days"]).to_dict()).encode()
    START.write_bytes(gzip.compress(data, compresslevel=5, mtime=0))
    n = write_replay(con, start, end, config["label_delay_days"])
    con.close()
    print(f"Ready: {n:,} payments to replay")


def load_start() -> tuple[Totals, str]:
    data = START.read_bytes()
    return Totals.from_dict(json.loads(gzip.decompress(data))), hashlib.sha256(data).hexdigest()[:16]
