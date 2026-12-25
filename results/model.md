# Model and limits

Written by `python -m realtime prepare`. Model `2018-08-31-dfff0725`, trained on 2018-01-01 to 2018-08-31.

- **Review** from a score of 0.0048.
- **Decline** from a score of 0.2613.

| Period | Payments | Fraud caught | Declined | Sent to review |
| --- | --- | --- | --- | --- |
| Limits set here (Sep to Nov 2018) | 408,373 | 586 of 717 (81.7%) | 571 (90.0% fraud) | 449 (16.0% fraud) |
| Test (Jan to 27 Oct 2019) | 1,348,518 | 2,009 of 2,036 (98.7%) | 2,229 (82.1% fraud) | 2,167 (8.2% fraud) |

The payments are synthetic. The figures show that the method works, not how much real fraud it would stop.
