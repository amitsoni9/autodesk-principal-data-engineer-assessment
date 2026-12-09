# Autodesk Principal Data Engineer Assessment — Merchant Activity Report

## Overview

This project reads the three supplied CSV files, validates and canonicalizes transaction records, joins effective-dated merchant risk and the latest screening result, and writes an auditable merchant activity report.

The source CSVs are treated as read-only. The implementation uses Python 3.10+ and the standard library only; no third-party packages are required.

## Run

From the project root:

```bash
python3 src/pipeline.py --input-dir source_data --output-dir output
```

Run the automated checks:

```bash
python3 -m unittest discover -s tests -v
```

## Outputs

| File | Purpose |
|---|---|
| `output/clean_transactions.csv` | One valid, canonical version of each transaction, including risk level effective on the transaction date |
| `output/merchant_summary.csv` | Completed sales, completed refunds, pending refunds, refund-to-sales percentage, risk level and latest screening result |
| `output/quarantined_rows.csv` | Transaction rows excluded from the clean table, with a reason |
| `output/duplicate_rows.csv` | Superseded and exact duplicate transaction copies, with the selected source row |
| `output/unmatched_screening_rows.csv` | Screening rows for merchants absent from the merchant master |
| `output/findings.json` | Two concise report findings |
| `output/run_summary.json` | Input, kept, duplicate, quarantine and unmatched-row counts |

## Data decisions and assumptions

### 1. Duplicate transaction IDs and corrections

`transaction_id` is treated as the transaction business key. For each ID, the row with the greatest `loaded_at` timestamp is retained. This makes the later T006 version (USD 175) authoritative over its earlier USD 150 copy. Exact repeated copies such as T008 are collapsed to one row. All non-selected copies are retained in `duplicate_rows.csv` for audit.

If multiple different payloads share the same latest `loaded_at` for an ID, the implementation does not guess: all versions for that ID are quarantined as `AMBIGUOUS_LATEST_VERSION`. The business/data owner should identify a source sequence number or correction-priority rule.

### 2. Late-arriving refund

`transaction_date` is the business-event date; `loaded_at` is ingestion/arrival time. R005 is included because its event date is valid and it references a valid sale, even though it was loaded later (2026-03-02). This report is therefore based on the supplied event data, not a cutoff on ingestion time.

### 3. Refund validation

A refund must have an original transaction ID that resolves to a selected sale belonging to the same merchant. Amounts must be finite and positive. Refunds are represented as positive amounts and classified by `status`; completed and pending amounts are never combined.

### 4. Merchant risk level

Risk is joined as of each transaction's `transaction_date`, using the interval `valid_from <= transaction_date <= valid_to`; a blank `valid_to` means open-ended. This preserves historical correctness if a merchant's risk changes. The summary risk is the level effective on the report's latest transaction date (2026-02-05). The historical M104 row is not a duplicate; it is a prior effective-dated version.

### 5. Latest screening result

The screening row with the greatest `checked_at` timestamp is selected for each known merchant. Thus M105 is `CLEAR`, not its earlier `POSSIBLE_MATCH`. `POSSIBLE_MATCH` and `CONFIRMED_MATCH` remain distinct labels. A screening result is a review signal, not a finding of wrongdoing. S010 is retained in `unmatched_screening_rows.csv` rather than attached to an unknown merchant.

### 6. Rows set aside

The transaction input contains 42 rows: 36 valid canonical rows kept, 2 repeated/superseded copies set aside, and 4 invalid transaction rows quarantined.

| Transaction | Reason | Business clarification before use |
|---|---|---|
| X001 | Invalid amount (`unknown`) | Confirm whether the source can resend a numeric amount or whether this record should be voided |
| X002 | Missing merchant ID | Identify the authoritative merchant key; do not infer it |
| X003 | Unsupported type (`REVERSAL?`) | Confirm the business definition and accounting treatment of reversals |
| X004 | Unknown merchant (`M999`) | Confirm whether the merchant master is incomplete or the transaction has an invalid key |

S010 is an additional unmatched screening row because merchant M999 is absent from the merchant master. It is reported separately and not used in the merchant summary.

The report has no explicit reporting-period parameter in the supplied brief. It summarizes all valid supplied transactions. A production version should accept a configurable event-date window and define whether the output is a restated historical view or an as-of ingestion snapshot.

### 7. Refund-to-sales percentage

`completed_refunds_amount_usd / completed_sales_amount_usd * 100`. Pending refunds are excluded from the numerator and shown separately. A merchant with zero completed sales would have a null/undefined percentage in a production reporting contract; the supplied merchants all have completed sales.

## Findings from this sample

1. Harbor Retail (M104) has the highest completed refund-to-sales percentage: **41.67%** (USD 500 completed refunds / USD 1,200 completed sales). This includes the late-arriving R005 refund.
2. Cedar Goods (M102) has a **23.53%** refund-to-sales percentage and a `CONFIRMED_MATCH` screening result. Harbor Retail (M104) combines a **41.67%** refund-to-sales percentage, `HIGH` risk and `POSSIBLE_MATCH` screening. These are prioritization signals only, not evidence of wrongdoing.
3. Northline Market (M106) has USD 25 in pending refunds, shown separately from USD 150 in completed refunds.

## Run summary for the supplied files

- Transactions read: 42
- Valid canonical transactions kept: 36
- Duplicate/superseded transaction rows set aside: 2
- Transaction rows quarantined: 4
- Screening rows read: 10
- Unmatched screening rows set aside: 1
- Report latest transaction date: 2026-02-05

## Scaling to data arriving every 30 minutes

For a materially larger, continuously arriving dataset, I would retain the same logical contracts but change the execution and operational model:

- Land immutable source batches with ingestion timestamp, batch ID, file checksum and source metadata; never overwrite raw inputs.
- Use incremental processing with a durable watermark plus a lookback/reconciliation window for late-arriving events. Deduplicate by transaction ID and source version/sequence, not by arrival order alone if the source provides a reliable version.
- Store canonical transactions and quarantine records in a transactional lakehouse table (for example Delta Lake or Apache Iceberg), partitioned by an appropriate event-date strategy and avoiding high-cardinality partition keys.
- Make each micro-batch idempotent; record batch status and metrics so retries cannot double-count.
- Apply schema and data-quality contracts, including referential integrity for refunds, valid statuses/types, effective-dated dimension joins and explicit handling of conflicting versions.
- Recompute affected merchant aggregates when late events or corrections arrive; publish both event-time reporting and, if needed, an ingestion-time/as-of view.
- Add monitoring for freshness, volume anomalies, duplicate/correction rates, quarantine rates, late-arrival lag and reconciliation totals. Alert on threshold breaches and provide replay/backfill procedures.
- Protect screening and compliance attributes with least-privilege access, lineage and audit logs.

For the take-home scale, a local Python pipeline is intentionally simpler and easier to inspect. A distributed platform is not necessary for these files.

## AI use note

ChatGPT was used to help interpret the brief, propose implementation structure and data-handling decisions, draft documentation, and identify test cases. The generated implementation was run against the supplied fictional CSV files, and six automated checks passed in this environment.

Before submission, I will personally review the code and outputs, rerun the command and tests locally, and verify that I can explain the key decisions and findings. I will update this note if my own checks identify any differences.
