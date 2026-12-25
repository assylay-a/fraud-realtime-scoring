# Message format

This is our own design. It is **not** Featurespace's or Visa's format, which only their customers can see.

The service accepts three messages. Each can be sent again safely: a repeat changes nothing.

## 1. A payment to score: `POST /v1/payments`

```json
{
  "txn_id": "A000123",
  "timestamp": "2019-09-14T18:05:00Z",
  "card_id": "tok_5f2c9e",
  "amount": "450.00",
  "currency": "USD",
  "channel": "card_present",
  "merchant_id": "m881",
  "mcc": "5812",
  "entry_mode": "chip",
  "merchant_country": "Italy",
  "merchant_region": null,
  "card_home_region": "NY",
  "is_prepaid": false
}
```

| Field | Needed | Notes |
| --- | --- | --- |
| `txn_id` | Yes | Unique. The same ID with other contents is refused |
| `timestamp` | Yes | Must include a time zone |
| `card_id` | Yes | A token. Anything that looks like a real card number is refused and not repeated in the error |
| `amount` | Yes | Dollars and cents, zero or more. Refunds are not scored |
| `currency` | Yes | Only `USD`, because the model has seen nothing else |
| `channel` | Yes | `ecommerce` or `card_present` |
| `merchant_id`, `mcc` | Yes | `mcc` is the four-digit merchant category |
| `entry_mode` | No | `chip`, `swipe` or `online` |
| `merchant_country` | No | `US`, or the country name as the source spells it. Without it, foreign payments can't be recognised |
| `merchant_region`, `card_home_region` | No | US states |
| `is_prepaid` | No | |

The answer:

```json
{
  "txn_id": "A000123",
  "decision": "decline",
  "score": 0.31,
  "decided_by": "model",
  "model_version": "2018-08-31-dfff0725",
  "reasons": [{"input": "is_foreign", "value": true, "usual": false}],
  "rules_hit": [{"id": "foreign_amount", "description": "Payment of 400 or more outside the US"}],
  "repeat": false,
  "took_ms": 1.7
}
```

- `score` runs from 0 to 1 and ranks payments. It is not the probability of fraud.
- `decided_by` is `rules` when the model could not be used. The score is then empty.
- `reasons` is filled for review and decline only.

## 2. The issuer's answer: `POST /v1/outcomes`

```json
{"txn_id": "A000123", "issuer_approved": false}
```

Declines on a card are one of the signs the model uses, so the service needs to hear about them.

## 3. A confirmed fraud: `POST /v1/fraud-reports`

```json
{"txn_id": "A000123", "merchant_id": "m881", "payment_date": "2019-09-14"}
```

It counts towards the merchant's history from 31 days after the payment, even if it is reported sooner. The model learned from fraud confirmed that late, and must see the same thing live.

## When something is wrong

| Code | Meaning |
| --- | --- |
| 422 | A field is missing, misspelled or invalid, the time is in the future, or the payment is more than 24 hours behind the card's newest one |
| 409 | The ID was already used for something else |
| 404 | An outcome for a payment that was never scored |

An unknown field is an error. Ignoring it would hide a spelling mistake that weakens every score.
