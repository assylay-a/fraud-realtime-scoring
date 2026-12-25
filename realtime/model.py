"""The model: training, limits, saving, loading and scoring one payment."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier

from .totals import INPUTS

REASONS = 3
FLAGS = {name for name in INPUTS if name.startswith("is_")} | {"moved_too_fast"}


def table(frame) -> np.ndarray:
    return frame[INPUTS].astype("float64").to_numpy()


def row(inputs: dict) -> np.ndarray:
    return np.array([np.nan if inputs[k] is None else float(inputs[k]) for k in INPUTS])


def train(frame, seed: int = 7) -> HistGradientBoostingClassifier:
    """Gradient boosted trees, with the settings of the first project."""
    model = HistGradientBoostingClassifier(
        max_iter=200, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=100,
        l2_regularization=1.0, early_stopping=False, random_state=seed)
    return model.fit(table(frame), frame["is_fraud"].astype(int))


def choose_limits(scores: np.ndarray, fraud: np.ndarray, alert_budget: float,
                  decline_precision: float) -> dict:
    """Two score limits, set on a period the model did not learn from.

    review: the lowest score that keeps review and decline within the budget.
    decline: the lowest score where enough of the payments at or above it were fraud.
    """
    order = np.argsort(-scores, kind="stable")
    ranked, hit = scores[order], fraud[order].astype(int)
    last_of_tie = np.append(ranked[1:] < ranked[:-1], True)  # equal scores stay together
    n = np.arange(1, len(ranked) + 1)
    review = ranked[last_of_tie & (n <= alert_budget * len(ranked))]
    decline = ranked[last_of_tie & (np.cumsum(hit) / n >= decline_precision)]
    if not len(review) or not len(decline):
        raise ValueError("no score limit meets the settings; change them in config.yaml")
    return {"review": float(review[-1]), "decline": float(max(decline[-1], review[-1]))}


def usual_values(frame) -> dict:
    """What each input normally looks like on genuine payments."""
    genuine = frame.loc[~frame["is_fraud"].astype(bool), INPUTS]
    usual = {}
    for name in INPUTS:
        values = genuine[name].dropna()
        if name == "mcc":
            usual[name] = str(values.mode()[0])
        else:
            middle = float(values.astype("float64").median())
            usual[name] = bool(middle) if name in FLAGS else middle
    return usual


def save(model, folder: Path, info: dict) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, folder / "model.joblib")
    digest = hashlib.sha256((folder / "model.joblib").read_bytes()).hexdigest()
    info = {"version": f"{info['trained_on'][1]}-{digest[:8]}", "sha256": digest, "inputs": INPUTS, **info}
    (folder / "model.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return info


class Model:
    def __init__(self, folder: Path) -> None:
        self.info = json.loads((folder / "model.json").read_text(encoding="utf-8"))
        data = (folder / "model.joblib").read_bytes()
        if hashlib.sha256(data).hexdigest() != self.info["sha256"]:
            raise ValueError("model.joblib is not the file that model.json describes")
        if self.info["inputs"] != INPUTS:
            raise ValueError("the model was trained on other inputs than the service calculates")
        # Only load a model file you made yourself: loading one can run code.
        self._model = joblib.load(folder / "model.joblib")
        self.version, self.limits = self.info["version"], self.info["limits"]
        self._usual = row(self.info["usual"])

    def score(self, inputs: dict) -> float:
        """0 to 1. Good for ranking payments, but not a true probability of fraud."""
        return float(self._model.predict_proba(row(inputs)[None, :])[0, 1])

    def reasons(self, inputs: dict) -> list[dict]:
        """The inputs that raised this score most.

        Each input in turn is swapped for its usual value. The more the score
        falls, the more that input mattered. Inputs that say nearly the same
        thing can hide each other, so this is a guide for the reviewer.
        """
        x = row(inputs)
        trials = np.vstack([x, np.tile(x, (len(INPUTS), 1))])
        trials[np.arange(1, len(trials)), np.arange(len(INPUTS))] = self._usual
        p = np.clip(self._model.predict_proba(trials)[:, 1], 1e-12, 1 - 1e-12)
        logit = np.log(p / (1 - p))
        effect = logit[0] - logit[1:]
        top = [i for i in np.argsort(-effect)[:REASONS] if effect[i] > 0.1]
        return [{"input": INPUTS[i], "value": inputs[INPUTS[i]], "usual": self.info["usual"][INPUTS[i]]}
                for i in top]
