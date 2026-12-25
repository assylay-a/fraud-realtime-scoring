# Real-time fraud scoring

A small service that receives card payments one at a time and answers approve, review or decline while the customer is still waiting. It keeps running totals for every card and merchant, scores each payment with a model, and shows its reasons.

It continues my [fraud data integration project](https://github.com/assylay-a/fraud-data-integration), which prepared the data and chose the model and rules. That project scored payments in bulk. This one makes the same decisions live.

Made by Assylay Amangeldiyeva with the help of Claude, Anthropic's AI assistant.

**[Customer summary in English](docs/customer-summary.en.md) · [Краткий отчёт на русском](docs/customer-summary.ru.md)**

![The live screen, with reviewed and declined payments and their reasons](docs/screen.png)

## Main results

| Question | Result |
| --- | --- |
| Are the live inputs right? | [0 differences](results/input-check.md) from the SQL version, on 1,348,518 payments and all 25 inputs |
| How fast is an answer? | [4.5 ms or less](results/replay.md) for 99 of every 100 payments, against a target of 20 ms |
| How much fraud is caught? | [2,009 of 2,036](results/model.md) from January to October 2019, about 90% of them declined outright |
| What does it cost genuine customers? | 398 genuine payments declined in 1.35 million, all of them abroad |

The payments are synthetic. The results show that the method works, not how much real fraud it would stop.

## How it works

1. A payment arrives, and the service looks up the card's and the merchant's running totals.
2. It turns them into 25 inputs, such as "attempts on this card in the last hour".
3. The model gives a score. Two limits turn it into approve, review or decline.
4. Three rules watch beside the model, and take over if it fails.
5. The payment is stored and added to the totals.

The [design decisions](docs/design.md) explain why, and what happens when payments are repeated or late, or the service restarts. The [message format](docs/message-format.md) lists every field.

## What is where

| Work | Where |
| --- | --- |
| Running totals and stateful inputs | [`totals.py`](realtime/totals.py) |
| The same inputs in SQL | [`sql/features.sql`](sql/features.sql) |
| Comparison of the two | [`check.py`](realtime/check.py) |
| Model, limits and reasons | [`model.py`](realtime/model.py), [`config.yaml`](config.yaml) |
| Rules | [`rules.yaml`](rules.yaml) |
| Decision, fallback and recovery | [`scorer.py`](realtime/scorer.py), [`store.py`](realtime/store.py) |
| Service and live screen | [`service.py`](realtime/service.py), [`index.html`](realtime/static/index.html) |

## Run it

You need Python 3.11 or newer, about 6 GB of free disk space and a 280 MB download.

    pip install -r requirements.txt
    python -m pytest                     # made-up data, a few seconds
    python -m realtime prepare           # data, model and starting totals, a few minutes
    python -m realtime check             # live inputs against SQL, about a minute on 4 cores

Then start the service, open http://127.0.0.1:8000, and send payments from a second terminal:

    python -m realtime serve --fresh
    python -m realtime replay --rate 100  # payments per second; the first alert takes about 20 seconds

## Data

The payments are [Credit Card Transactions](https://www.kaggle.com/datasets/ealtman2019/credit-card-transactions) by Erik Altman, IBM, under Apache 2.0. No data is stored in this repository; `prepare` downloads it.

## What this is not

- It is not connected to Visa or Featurespace. Their platforms are only open to customers, so the message format and the service are my own stand-ins.
- It is not ready for production. It runs on one computer and has no login. The [design decisions](docs/design.md) list what a real system would add.
- The live feed is a replay of past payments. Declining a payment does not stop the card's later ones, as it would in real life.
