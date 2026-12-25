import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from realtime import model as model_module
from realtime.common import load_yaml
from realtime.messages import Payment
from realtime.model import Model, choose_limits
from realtime.rules import RuleError, Rules
from realtime.scorer import Scorer
from realtime.service import create_app
from realtime.store import Store
from realtime.totals import INPUTS, Totals

RULES = load_yaml("rules.yaml")
PAYMENT = {"txn_id": "t1", "timestamp": "2024-03-01T12:00:00+00:00", "card_id": "tok_1", "amount": "25.00",
           "currency": "USD", "channel": "card_present", "merchant_id": "shop", "mcc": "5411",
           "merchant_country": "US", "merchant_region": "MA"}


class FakeModel:
    """Scores by amount alone, so each test can choose the decision."""
    version, limits = "fake", {"review": 0.5, "decline": 0.9}

    def score(self, inputs):
        return min(inputs["amount"] / 1000, 1.0)

    def reasons(self, inputs):
        return [{"input": "amount", "value": inputs["amount"], "usual": 30.0}]


class BrokenModel(FakeModel):
    def score(self, inputs):
        raise RuntimeError("broken")


def start(path=":memory:", model=FakeModel(), start_id="s"):
    scorer = Scorer(Totals(30), model, Rules(RULES), Store(path, start_id))
    client = TestClient(create_app(scorer))
    client.scorer = scorer
    return client


def send(client, **changes):
    return client.post("/v1/payments", json={**PAYMENT, **changes})


@pytest.mark.parametrize("amount, decision", [("499.99", "approve"), ("500", "review"), ("900", "decline")])
def test_limits(amount, decision):
    answer = send(start(), amount=amount).json()
    assert answer["decision"] == decision
    assert bool(answer["reasons"]) == (decision != "approve")


def test_a_repeat_gets_the_first_answer_and_is_not_counted():
    client = start()
    first, second = send(client).json(), send(client, amount="25.0").json()
    assert (first["repeat"], second["repeat"]) == (False, True)
    assert second["score"] == first["score"]
    assert client.scorer.totals.cards["tok_1"].windows["24h"].count == 1


def test_an_id_cannot_be_used_for_two_payments():
    client = start()
    send(client)
    assert send(client, amount="26").status_code == 409


@pytest.mark.parametrize("model", [None, BrokenModel()])
def test_the_rules_take_over_when_the_model_fails(model):
    client = start(model=model)
    home = send(client).json()
    abroad = send(client, txn_id="t2", merchant_country="Italy", merchant_region=None, amount="450").json()
    assert (home["decision"], abroad["decision"]) == ("approve", "review")
    assert abroad["decided_by"] == "rules"
    assert [r["id"] for r in abroad["rules_hit"]] == ["foreign_amount"]


def test_rules_only_watch_while_the_model_works():
    answer = send(start(), merchant_country="Italy", merchant_region=None, amount="450").json()
    assert answer["decision"] == "approve"
    assert answer["rules_hit"]


def test_a_restart_keeps_the_totals_and_the_answers(tmp_path):
    path = tmp_path / "s.sqlite"
    client = start(path)
    for i, minute in enumerate((0, 5, 3)):  # the last one is late
        send(client, txn_id=f"t{i}", timestamp=f"2024-03-01T12:0{minute}:00Z")
    client.post("/v1/outcomes", json={"txn_id": "t1", "issuer_approved": False})
    client.post("/v1/fraud-reports", json={"txn_id": "old", "merchant_id": "shop", "payment_date": "2024-01-20"})
    before = client.scorer.totals.inputs(_payment(txn_id="p", timestamp="2024-03-01T12:06:00Z"))
    client.scorer.store.close()

    again = start(path)
    assert again.scorer.recovered == 5
    after = again.scorer.totals.inputs(_payment(txn_id="p", timestamp="2024-03-01T12:06:00Z"))
    assert after == before
    assert (after["card_declines_1h"], after["merchant_frauds_60d"]) == (1, 1)
    assert send(again, txn_id="t0").json()["repeat"]


def _payment(**changes):
    return Payment(**{**PAYMENT, **changes})


def test_stored_payments_are_not_mixed_with_other_starting_totals(tmp_path):
    Store(tmp_path / "s.sqlite", "one").close()
    with pytest.raises(ValueError, match="--fresh"):
        Store(tmp_path / "s.sqlite", "two")


def test_if_storing_fails_nothing_is_counted(monkeypatch):
    client = start()
    monkeypatch.setattr(client.scorer.store, "add", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        send(client)
    assert not client.scorer.totals.cards


@pytest.mark.parametrize("changes", [
    {"card_id": "4111 1111 1111 1111"}, {"timestamp": "2024-03-01T12:00:00"}, {"amount": "-5"},
    {"amount": "NaN"}, {"currency": "EUR"}, {"mcc": "54"}, {"merchnat_region": "MA"}, {"channel": None}])
def test_bad_payments_are_refused(changes):
    answer = send(start(), **changes)
    assert answer.status_code == 422
    assert "4111" not in answer.text


def test_a_clock_far_ahead_is_refused():
    ahead = datetime.now(timezone.utc) + timedelta(hours=1)
    assert send(start(), timestamp=ahead.isoformat()).status_code == 422


def test_a_payment_a_day_late_is_refused():
    client = start()
    send(client)
    assert send(client, txn_id="t2", timestamp="2024-02-28T12:00:00Z").status_code == 422


def test_outcomes_and_reports():
    client = start()
    outcome = {"txn_id": "t1", "issuer_approved": False}
    assert client.post("/v1/outcomes", json=outcome).status_code == 404
    send(client)
    for _ in range(2):  # sent twice, counted once
        assert client.post("/v1/outcomes", json=outcome).status_code == 200
    assert client.scorer.totals.cards["tok_1"].windows["24h"].declines == 1
    assert client.post("/v1/outcomes", json={**outcome, "issuer_approved": True}).status_code == 409


def test_the_screen_and_its_data():
    client = start()
    send(client)
    send(client, txn_id="t2", amount="950")
    live = client.get("/v1/live").json()
    assert live["decisions"] == {"approve": 1, "decline": 1}
    assert [a["txn_id"] for a in live["alerts"]] == ["t2"]
    page = client.get("/").text
    assert all(f"{name}:" in page for name in INPUTS)  # every input has a readable label


def test_the_inputs_are_stored_for_later_analysis():
    client = start()
    send(client)
    stored = client.scorer.store._db.execute("select inputs from messages").fetchone()[0]
    assert set(json.loads(stored)) == set(INPUTS)


def test_wrong_rules_are_refused():
    with pytest.raises(RuleError):
        Rules({"rules": [{"id": "x", "description": "x", "when": [["amuont", ">", 1]]}]})


def test_limits_respect_the_budget_and_keep_ties_together():
    scores = np.array([.9, .8, .8, .3, .2, .1, .1, .1, .1, .1])
    fraud = np.array([1, 1, 0, 1, 0, 0, 0, 0, 0, 0])
    assert choose_limits(scores, fraud, 0.4, 0.9) == {"review": .3, "decline": .9}
    assert choose_limits(scores, fraud, 0.2, 0.9)["review"] == .9  # .8 is a tie of two and does not fit


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    folder, rng = tmp_path_factory.mktemp("model"), np.random.default_rng(1)
    frame = pd.DataFrame({name: rng.integers(0, 2, 4000).astype(float) for name in INPUTS})
    frame["mcc"], frame["amount"] = "5411", rng.uniform(1, 100, 4000)
    for name in model_module.FLAGS:
        frame[name] = rng.random(4000) < 0.2
    frame["is_fraud"] = frame["is_foreign"] & (frame["amount"] > 50)
    model_module.save(model_module.train(frame), folder, {
        "trained_on": ["2018-01-01", "2018-08-31"], "limits": {"review": .1, "decline": .5},
        "usual": model_module.usual_values(frame)})
    return folder, frame


def test_a_saved_model_scores_like_the_original(trained):
    folder, frame = trained
    bulk = model_module.train(frame).predict_proba(model_module.table(frame.head(20)))[:, 1]
    live = [Model(folder).score(r) for r in frame.head(20)[INPUTS].to_dict("records")]
    assert np.allclose(bulk, live)


def test_reasons_name_what_raised_the_score(trained):
    folder, frame = trained
    inputs = frame[frame["is_fraud"]].iloc[0][INPUTS].to_dict()
    assert Model(folder).reasons(inputs)[0]["input"] == "is_foreign"


def test_a_changed_model_file_is_refused(trained, tmp_path):
    folder, _ = trained
    (tmp_path / "model.json").write_bytes((folder / "model.json").read_bytes())
    (tmp_path / "model.joblib").write_bytes(b"something else")
    with pytest.raises(ValueError, match="not the file"):
        Model(tmp_path)
