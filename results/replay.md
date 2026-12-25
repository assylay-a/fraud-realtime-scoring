# Replay through the running service

Written by `python -m realtime replay`. 134,903 payments were sent one after another, as fast as answers came. Model `2018-08-31-dfff0725`. Decided by the model: 134,903, by the fallback rules: 0.

## Decisions

| Decision | Payments | Fraud | Genuine |
| --- | --- | --- | --- |
| Approve | 134,629 | 0 | 134,629 |
| Review | 124 | 17 | 107 |
| Decline | 150 | 121 | 29 |

- **Fraud stopped or sent to review:** 138 of 138 (100.0%)
- **Genuine payments declined:** 29
- **Genuine payments sent to review:** 107

## Response time

Measured by the sender, from sending a payment to having the answer.

| Half of payments within | 95 of 100 within | 99 of 100 within | 999 of 1,000 within | Slowest |
| --- | --- | --- | --- | --- |
| 2.9 ms | 3.8 ms | 4.5 ms | 12.6 ms | 44.1 ms |

- **Target:** 20 ms for 99 of 100 payments. 99.99% met it.
- **Pace:** 233 payments per second, each followed by its issuer answer.

The sender and the service ran on the same computer, so no real network is included. The payments are synthetic, and the month plays out as it did originally: declining a payment does not stop the card's later ones.
