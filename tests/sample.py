"""Small made-up data, with ties, exact window edges and days without payments."""
from __future__ import annotations

import csv
import random
from datetime import date, datetime, timedelta

CONFIG = {
    "files": {"raw_transactions": "t.csv", "raw_cards": "c.csv", "raw_users": "u.csv"},
    "features_from": date(2018, 1, 1), "label_delay_days": 30,
}
HEAD = ["User", "Card", "Year", "Month", "Day", "Time", "Amount", "Use Chip", "Merchant Name",
        "Merchant City", "Merchant State", "Zip", "MCC", "Errors?", "Is Fraud?"]
COUNTRIES = [f"Country {n}" for n in range(12)]  # rare, so first visits happen all year


def write_files(folder) -> None:
    rng, rows = random.Random(3), []
    for user in range(4):
        moment = datetime(2017, 6, 1, 9)
        while moment < datetime(2018, 9, 1):
            merchant = rng.randint(-300, 300) if rng.random() < 0.2 else rng.randint(-12, 12)
            online = rng.random() < 0.3
            state = "" if online else rng.choice(["MA"] * 60 + ["NY", "CA"] * 10 + ["Italy"] * 5 + COUNTRIES)
            rows.append([user, 0, moment.year, moment.month, moment.day, moment.strftime("%H:%M"),
                         f"${rng.uniform(0, 300):.2f}",
                         "Online Transaction" if online else rng.choice(["Swipe Transaction", "Chip Transaction"]),
                         merchant, "ONLINE" if online else "X", state, "", 5000 + abs(merchant) % 40,
                         "Insufficient Balance" if rng.random() < 0.15 else "",
                         "Yes" if rng.random() < 0.1 else "No"])
            moment += timedelta(minutes=rng.choice([0, 0, 1, 5, 10, 10, 50, 60, 170, 180, 1440, 1440, 5000]))

    refund = [*rows[-1][:6], "$-20.00", *rows[-1][7:]]
    rows += [refund, rows[0]]  # a refund, and one row sent twice
    for name, head, body in (
            ("t.csv", HEAD, rows),
            ("c.csv", ["User", "CARD INDEX", "Card Type", "Card Number"],
             [[u, 0, "Debit (Prepaid)" if u == 1 else "Credit", f"400000000000{u:04d}"] for u in range(4)]),
            ("u.csv", ["Person", "State"], [["P", "MA"], ["Q", "NY"], ["R", "MA"], ["S", "CA"]])):
        with open(folder / name, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([head, *body])
