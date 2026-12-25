# Design decisions

## Why running totals

Counting a card's past payments from a database for every new payment gets slower as history grows. Instead, the service keeps totals for 10 minutes, 1 hour, 24 hours and 30 days. A new payment is added, and payments that have become too old are taken off. The code is in [`totals.py`](../realtime/totals.py).

## Why the check against SQL matters

The model was trained on inputs calculated in SQL. If the live service calculated even one of them differently, the model would give wrong scores without any error. [`check.py`](../realtime/check.py) compares all 25 inputs on every payment in the test period.

It found a real mistake during development. The starting totals already held the frauds that were due to be reported on the first day, so those frauds were counted twice. That made `merchant_frauds_60d` wrong on 29,532 payments, and no error was raised.

## How a decision is made

1. The model scores the payment. At or above one limit it goes to review, and at or above a higher one it is declined.
2. Three rules look at the same payment. While the model works, their hits are only recorded. This is often called shadow mode.
3. If the model is missing or fails, the rules decide. They send payments to review and never decline.

The rules are the ones chosen in the first project.

## What can go wrong, and what happens

| Situation | What the service does |
| --- | --- |
| The same payment is sent twice | Returns the first answer and does not count it again |
| A payment arrives late | Scores it on the payments made before it, up to 24 hours late |
| The service stops | Rebuilds the totals from its stored messages at the next start |
| Storing a message fails | Returns an error and leaves the totals unchanged |
| The model fails | The rules decide |
| A sender's clock is wrong | Refuses payments more than 5 minutes in the future |
| Two payments on one card at once | Handles them one after the other |

A late payment has one known gap. "First time at this merchant" uses everything known by now, including payments made after it.

## What a real system would add

- **Several machines.** This is one process with totals in memory. A bank would split cards between machines or share the totals through a store such as Redis.
- **Login and encryption.** The service has neither, so it only listens on the computer it runs on.
- **Protection from power cuts.** Messages survive a crash of the program, but a power cut could lose the last few.
- **Shorter restarts.** Every stored message is read again, so restarts get slower as messages build up. In our test, a forced stop after a month of payments (270,034 messages) took under 7 seconds to recover from. Saving the totals regularly would fix it.
- **Model monitoring.** The first project shows what to watch.

## Room for a strategy simulator

Every payment is stored with its score and all 25 inputs, in `data/service.sqlite`. A later screen can try other limits or rules on those payments without scoring them again.
