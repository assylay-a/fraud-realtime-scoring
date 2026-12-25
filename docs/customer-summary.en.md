# Live fraud decisions: summary for the fraud team

**The service answers each card payment in a few milliseconds and catches almost all of the fraud in our test. The main thing to decide is how to treat customers who travel.**

The customer is simulated and the payments are synthetic, so read the figures as proof of the method.

## What we tested

We sent every payment from September 2019, 134,903 in total, through the service one at a time.

| | Payments | Of these, fraud |
| --- | --- | --- |
| Approved | 134,629 | 0 |
| Sent to review | 124 | 17 |
| Declined | 150 | 121 |

- **Fraud:** all 138 frauds were declined or sent to review. Over the longer test, January to October 2019, it was 2,009 of 2,036.
- **Speed:** 99 of every 100 answers took 4.5 ms or less. This excludes the network between you and the service.

## What it costs genuine customers

The service declined 29 genuine payments in September. Over the longer test it declined 398, and every one was made outside the US. That is about 1 in 20 genuine payments abroad.

## What we recommend

1. **Start by sending all alerts to review.** Turn on automatic declines once your team agrees with the decisions.
2. **Give travellers a way through.** Asking the cardholder to confirm in the app is gentler than declining.
3. **Check the limits every month.** We set the decline limit so that 90% of declines were fraud. In the later test it was 82%.

## What we need from you

- What does it cost you to decline a genuine customer, compared with missing a fraud?
- How many payments can your team review in a day? We assumed 0.25% of all payments, declines included.
- How quickly do you confirm fraud? We assumed 30 days. Faster reports would help the service recognise risky merchants sooner.
