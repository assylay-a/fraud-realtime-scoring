import random
from datetime import date, datetime, timedelta, timezone

import duckdb
import pytest

from realtime import check, prepare
from realtime.messages import Payment
from realtime.totals import INPUTS, TooLate, Totals

from sample import CONFIG, write_files

START = datetime(2024, 3, 1, 12, tzinfo=timezone.utc)


def pay(minutes=0.0, txn="t1", **changes) -> Payment:
    base = {"txn_id": txn, "timestamp": START + timedelta(minutes=minutes), "card_id": "card", "amount": "10.00",
            "currency": "USD", "channel": "card_present", "merchant_id": "shop", "mcc": "5411",
            "merchant_country": "US", "merchant_region": "MA", "card_home_region": "MA"}
    return Payment(**{**base, **changes})


def feed(payments) -> Totals:
    totals = Totals(30)
    for p in payments:
        totals.add(p)
    return totals


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    folder = tmp_path_factory.mktemp("raw")
    write_files(folder)
    con = duckdb.connect()
    con.execute("set variable token_salt = 'test'")
    prepare.build_tables(con, CONFIG, folder)
    yield con
    con.close()


@pytest.mark.parametrize("start", [date(2018, 4, 5), date(2018, 6, 1)])
def test_live_inputs_equal_sql_inputs(con, start):
    n, different = check.compare(con, start, date(2018, 8, 31), 30)
    assert n > 300
    assert not different


def test_the_sample_exercises_every_input(con):
    for name in INPUTS:
        assert con.execute(f"select count(distinct {name}) from features").fetchone()[0] > 1, name


def test_the_check_notices_a_wrong_total(con, monkeypatch):
    monkeypatch.setattr(check, "fraud_reports", lambda *_: ())
    _, different = check.compare(con, date(2018, 4, 5), date(2018, 8, 31), 30)
    assert set(different) == {"merchant_frauds_60d"}


def test_starting_totals_survive_saving(con):
    totals = prepare.starting_totals(con, date(2018, 6, 1), 30)
    again = Totals.from_dict(totals.to_dict())
    card = next(iter(totals.cards))
    for minutes in (0, 60 * 24 * 95):
        p = pay(card_id=card, merchant_id="m1", timestamp=datetime(2018, 6, 1, tzinfo=timezone.utc)
                + timedelta(minutes=minutes))
        assert totals.inputs(p) == again.inputs(p)


def test_window_edges():
    totals = feed([pay(0)])
    assert totals.inputs(pay(9.99))["card_attempts_10m"] == 2
    assert totals.inputs(pay(10))["card_attempts_10m"] == 1  # exactly 10 minutes ago is outside


def test_scoring_does_not_count_the_payment():
    totals = feed([pay(0)])
    assert totals.inputs(pay(1, "t2")) == totals.inputs(pay(1, "t2"))


def test_a_decline_counts_after_the_issuer_answers():
    first = pay(0)
    totals = feed([first])
    assert totals.inputs(pay(1))["card_declines_1h"] == 0
    totals.outcome(first, issuer_approved=False)
    assert totals.inputs(pay(1))["card_declines_1h"] == 1
    assert totals.inputs(pay(61))["card_declines_1h"] == 0


def test_a_late_payment_sees_only_what_came_before_it():
    totals = feed([pay(0, "a"), pay(30, "c", amount="99.00")])
    late = totals.inputs(pay(20, "b"))
    assert late["card_attempts_24h"] == 2
    assert late["card_spend_24h"] == 20
    assert late["minutes_since_last"] == 20


def test_late_arrivals_leave_the_same_totals():
    rng = random.Random(5)
    # One merchant: "first time" inputs depend on arrival order by design.
    payments = [pay(0, "first")]
    payments += [pay(rng.randint(0, 1200), f"t{i}", amount=str(rng.randint(1, 90))) for i in range(60)]
    shuffled = feed(payments)
    ordered = feed(sorted(payments, key=lambda p: p.ms))
    for minutes in (1201, 1500, 3000):
        a, b = (t.inputs(pay(minutes)) for t in (shuffled, ordered))
        assert a == b


def test_a_payment_more_than_a_day_late_is_refused():
    totals = feed([pay(0)])
    with pytest.raises(TooLate):
        totals.inputs(pay(-24 * 60 - 1))


def test_fraud_counts_only_after_the_delay():
    totals = feed([pay(0)])
    totals.fraud("shop", pay(0).ms // 86_400_000)
    day = 24 * 60
    seen = [totals.inputs(pay(n * day))["merchant_frauds_60d"] for n in (0, 30, 31, 90, 91)]
    assert seen == [0, 0, 1, 1, 0]
