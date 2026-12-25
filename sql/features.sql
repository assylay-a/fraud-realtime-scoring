-- The model's 25 inputs, one row per purchase, calculated in bulk.
--
-- The model is trained on this table. The service calculates the same inputs
-- one payment at a time in realtime/totals.py, and `python -m realtime check`
-- compares the two.
--
-- Everything uses only what was known before the payment:
--  * Timestamps have minute precision, so two payments can share one. seq_ts
--    adds a millisecond per payment to keep the order the source sent them in.
--  * Windows stop 30 seconds short of the full length, so a payment exactly
--    10 minutes ago is outside "the last 10 minutes".
--
-- Copied from the fraud-data-integration project, with one change:
-- minutes_since_last and the last in-person place look at the card's whole
-- history. There they looked back to a fixed date, which a live service can't copy.
create or replace table features as
with purchases as (
    select *,
        event_ts + to_milliseconds(row_number() over
            (partition by card_id, event_ts order by source_row) - 1) as seq_ts
    from transactions
    where not is_refund
),
history as (
    select *,
        row_number() over (partition by card_id, merchant_id order by seq_ts) = 1 as is_new_merchant,
        row_number() over (partition by card_id, mcc order by seq_ts) = 1 as is_new_mcc,
        merchant_country is not null and
            row_number() over (partition by card_id, merchant_country order by seq_ts) = 1 as is_new_country,
        date_diff('minute', lag(event_ts) over (partition by card_id order by seq_ts), event_ts)
            as minutes_since_last
    from purchases
),
recent as (
    select * from history
    where event_ts >= getvariable('features_from') - interval 95 days
),
card as (
    select *,
        count(*) over m10 as card_attempts_10m,
        count(*) over h1 as card_attempts_1h,
        count(*) over h24 as card_attempts_24h,
        coalesce(sum(amount) over h24, 0)::double as card_spend_24h,
        count(*) filter (is_new_merchant) over h24 as card_new_merchants_24h,
        count(*) filter (not issuer_approved) over prior_h1 as card_declines_1h,
        count(*) filter (not issuer_approved) over prior_h24 as card_declines_24h,
        count(*) over prior_d30 as card_payments_30d,
        (avg(amount) over prior_d30)::double as card_avg_amount_30d,
        count(*) filter (channel = 'ecommerce') over prior_d30 as card_online_30d
    from recent
    window
        m10 as (partition by card_id order by seq_ts range between interval 570 seconds preceding and current row),
        h1 as (partition by card_id order by seq_ts range between interval 3570 seconds preceding and current row),
        h24 as (partition by card_id order by seq_ts range between interval 86370 seconds preceding and current row),
        prior_h1 as (partition by card_id order by seq_ts range between interval 3570 seconds preceding and current row exclude current row),
        prior_h24 as (partition by card_id order by seq_ts range between interval 86370 seconds preceding and current row exclude current row),
        prior_d30 as (partition by card_id order by seq_ts range between interval 2591970 seconds preceding and current row exclude current row)
),
in_person as (
    -- Where the card was last used in person, and how long ago.
    select txn_id,
        lag(coalesce(merchant_region, merchant_country)) over w as last_place,
        date_diff('minute', lag(event_ts) over w, event_ts) as minutes_since_in_person
    from recent where channel = 'card_present'
    window w as (partition by card_id order by seq_ts)
),
merchant_day as (
    select merchant_id, event_ts::date as day, count(*) as payments, sum(is_fraud::int) as frauds
    from recent group by 1, 2
),
merchant_history as (
    -- Fraud is confirmed late, so only frauds older than the label delay count.
    select d.merchant_id, d.day,
        coalesce(sum(h.frauds), 0) as merchant_frauds_60d,
        coalesce(sum(h.payments), 0) as merchant_payments_60d
    from merchant_day d
    left join merchant_day h on h.merchant_id = d.merchant_id
        and h.day < d.day - getvariable('label_delay')
        and h.day >= d.day - getvariable('label_delay') - 60
    group by 1, 2
)
select
    c.txn_id, c.source_row, c.event_ts, c.is_fraud,
    c.amount::double as amount,
    c.mcc,
    (c.channel = 'ecommerce') as is_online,
    (c.entry_mode = 'swipe') as is_swipe,
    coalesce(c.merchant_country <> 'US', false) as is_foreign,
    coalesce(c.merchant_region <> c.card_home_region, false) as is_out_of_state,
    coalesce(c.is_prepaid, false) as is_prepaid,
    hour(c.event_ts) as hour,
    c.card_attempts_10m, c.card_attempts_1h, c.card_attempts_24h, c.card_spend_24h,
    c.card_new_merchants_24h, c.card_declines_1h, c.card_declines_24h, c.card_payments_30d,
    case when c.card_payments_30d >= 3 and c.card_avg_amount_30d > 0
        then c.amount::double / c.card_avg_amount_30d end as amount_vs_card_average,
    c.card_online_30d / nullif(c.card_payments_30d, 0) as card_online_share_30d,
    c.minutes_since_last,
    c.is_new_merchant, c.is_new_mcc, c.is_new_country,
    coalesce(p.last_place <> coalesce(c.merchant_region, c.merchant_country)
        and p.minutes_since_in_person < 180, false) as moved_too_fast,
    h.merchant_frauds_60d, h.merchant_payments_60d
from card c
left join in_person p using (txn_id)
left join merchant_history h on h.merchant_id = c.merchant_id and h.day = c.event_ts::date
where c.event_ts >= getvariable('features_from');
