# Live inputs compared with SQL

Written by `python -m realtime check`. Every payment from 2019-01-01 to 2019-10-27 went through the running totals one at a time, and all 25 inputs were compared with the SQL version the model was trained on.

**1,348,518 payments, 33,712,950 values compared, 0 differences.**

| Input | Payments that differ |
| --- | --- |
| `amount` | 0 |
| `mcc` | 0 |
| `is_online` | 0 |
| `is_swipe` | 0 |
| `is_foreign` | 0 |
| `is_out_of_state` | 0 |
| `is_prepaid` | 0 |
| `hour` | 0 |
| `card_attempts_10m` | 0 |
| `card_attempts_1h` | 0 |
| `card_attempts_24h` | 0 |
| `card_spend_24h` | 0 |
| `card_new_merchants_24h` | 0 |
| `card_declines_1h` | 0 |
| `card_declines_24h` | 0 |
| `card_payments_30d` | 0 |
| `amount_vs_card_average` | 0 |
| `card_online_share_30d` | 0 |
| `minutes_since_last` | 0 |
| `is_new_merchant` | 0 |
| `is_new_mcc` | 0 |
| `is_new_country` | 0 |
| `moved_too_fast` | 0 |
| `merchant_frauds_60d` | 0 |
| `merchant_payments_60d` | 0 |

Decimal values count as equal when they agree to nine digits.
