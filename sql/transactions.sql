-- The raw files, cleaned into one table. The reasons behind each mapping are in
-- the fraud-data-integration project; the transaction IDs and tokens are the same.
create or replace table transactions as
with numbered as (
    select row_number() over () as source_row, * from raw_transactions
),
mapped as (
    select
        t.source_row,
        'A' || lpad(t.source_row::varchar, 9, '0') as txn_id,
        try_strptime(t."Year" || '-' || t."Month" || '-' || t."Day" || ' ' || t."Time", '%Y-%m-%d %H:%M') as event_ts,
        'tok_' || left(sha256(getvariable('token_salt') || k."Card Number"), 20) as card_id,
        try_cast(replace(t."Amount", '$', '') as decimal(12,2)) as amount,
        t."Amount" like '$-%' as is_refund,
        case t."Use Chip" when 'Online Transaction' then 'ecommerce'
            when 'Chip Transaction' then 'card_present' when 'Swipe Transaction' then 'card_present' end as channel,
        case t."Use Chip" when 'Online Transaction' then 'online'
            when 'Chip Transaction' then 'chip' when 'Swipe Transaction' then 'swipe' end as entry_mode,
        'm' || t."Merchant Name" as merchant_id,
        t."MCC" as mcc,
        -- The state column holds a country name for foreign merchants.
        case when length(t."Merchant State") = 2 then t."Merchant State" end as merchant_region,
        case when length(t."Merchant State") = 2 then 'US' else t."Merchant State" end as merchant_country,
        u."State" as card_home_region,
        k."Card Type" = 'Debit (Prepaid)' as is_prepaid,
        coalesce(t."Errors?", '') = '' as issuer_approved,
        case t."Is Fraud?" when 'Yes' then true when 'No' then false end as is_fraud,
        -- Rows sent twice, compared on every source column.
        row_number() over (partition by t."User", t."Card", t."Year", t."Month", t."Day", t."Time", t."Amount",
            t."Use Chip", t."Merchant Name", t."Merchant City", t."Merchant State", t."Zip", t."MCC",
            t."Errors?", t."Is Fraud?" order by t.source_row) as copy
    from numbered t
    left join raw_cards k on t."User" = k."User" and t."Card" = k."CARD INDEX"
    left join (select row_number() over () - 1 as user_index, * from raw_users) u
        on t."User" = u.user_index::varchar
)
select * exclude (copy) from mapped
where copy = 1 and card_id is not null and amount is not null and event_ts is not null;
