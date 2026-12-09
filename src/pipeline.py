#!/usr/bin/env python3
"""Build a merchant activity report from the supplied fictional CSV files.

Uses only the Python standard library. Source CSV files are read-only.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

MONEY_QUANT = Decimal("0.01")
ALLOWED_TYPES = {"SALE", "REFUND"}
ALLOWED_STATUSES = {"COMPLETED", "PENDING"}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def parse_date(value: str) -> date:
    return date.fromisoformat(value)


def parse_timestamp(value: str) -> datetime:
    # Input timestamps are ISO-8601. Normalize UTC offsets for reliable ordering.
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def money(value: str) -> Decimal:
    amount = Decimal(value)
    if not amount.is_finite() or amount <= 0:
        raise ValueError("amount must be a finite positive number")
    return amount.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({
                key: (format(value, "f") if isinstance(value, Decimal) else value)
                for key, value in row.items()
            })


def canonicalize_transactions(rows: list[dict[str, str]]):
    """Keep latest loaded_at version per ID; audit all superseded copies."""
    grouped: dict[str, list[tuple[int, dict[str, str]]]] = defaultdict(list)
    rejected: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=2):  # CSV line number including header
        txid = row.get("transaction_id", "").strip()
        if not txid:
            rejected.append({**row, "source_row": index, "reason": "MISSING_TRANSACTION_ID"})
        else:
            grouped[txid].append((index, row))

    selected = []
    duplicates = []
    for txid, versions in grouped.items():
        try:
            ordered = sorted(versions, key=lambda item: parse_timestamp(item[1]["loaded_at"]))
        except (ValueError, KeyError) as exc:
            for line, row in versions:
                rejected.append({**row, "source_row": line, "reason": f"INVALID_LOADED_AT: {exc}"})
            continue

        latest_time = parse_timestamp(ordered[-1][1]["loaded_at"])
        latest = [(line, row) for line, row in ordered
                  if parse_timestamp(row["loaded_at"]) == latest_time]
        # A tie at the newest ingestion timestamp with different payloads is ambiguous.
        latest_payloads = {tuple(sorted(row.items())) for _, row in latest}
        if len(latest_payloads) > 1:
            for line, row in versions:
                rejected.append({**row, "source_row": line, "reason": "AMBIGUOUS_LATEST_VERSION"})
            continue

        chosen_line, chosen_row = latest[-1]
        selected.append({**chosen_row, "source_row": chosen_line})
        for line, row in versions:
            if line != chosen_line:
                duplicates.append({
                    **row, "source_row": line, "transaction_id": txid,
                    "duplicate_reason": (
                        "SUPERSEDED_BY_LATER_LOADED_AT"
                        if parse_timestamp(row["loaded_at"]) < latest_time
                        else "EXACT_DUPLICATE"
                    ),
                    "selected_source_row": chosen_line,
                })
    return selected, duplicates, rejected


def effective_risk(merchant_id: str, event_date: date,
                   risk_rows: list[dict[str, str]]) -> str:
    matches = []
    for row in risk_rows:
        if row["merchant_id"] != merchant_id:
            continue
        start = parse_date(row["valid_from"])
        end = parse_date(row["valid_to"]) if row["valid_to"] else None
        if start <= event_date and (end is None or event_date <= end):
            matches.append(row)
    if not matches:
        raise ValueError("NO_EFFECTIVE_RISK_RECORD")
    if len(matches) > 1:
        raise ValueError("OVERLAPPING_RISK_RECORDS")
    return matches[0]["risk_level"]


def build(input_dir: Path, output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    transactions = read_csv(input_dir / "transactions.csv")
    merchants = read_csv(input_dir / "merchants.csv")
    screenings = read_csv(input_dir / "screening_results.csv")

    merchant_by_id = {row["merchant_id"]: row for row in merchants
                      if not row["valid_to"]}
    selected, duplicate_rows, pre_rejected = canonicalize_transactions(transactions)
    quarantined = list(pre_rejected)
    clean = []

    for row in selected:
        reason = None
        try:
            merchant_id = row["merchant_id"].strip()
            if not merchant_id:
                raise ValueError("MISSING_MERCHANT_ID")
            if merchant_id not in merchant_by_id:
                raise ValueError("UNKNOWN_MERCHANT_ID")
            tx_type = row["type"].strip()
            if tx_type not in ALLOWED_TYPES:
                raise ValueError("UNSUPPORTED_TRANSACTION_TYPE")
            status = row["status"].strip()
            if status not in ALLOWED_STATUSES:
                raise ValueError("UNSUPPORTED_STATUS")
            amount = money(row["amount_usd"])
            event_date = parse_date(row["transaction_date"])
            loaded_at = parse_timestamp(row["loaded_at"])
            risk = effective_risk(merchant_id, event_date, merchants)

            original_id = row.get("original_transaction_id", "").strip()
            if tx_type == "REFUND":
                if not original_id:
                    raise ValueError("REFUND_MISSING_ORIGINAL_TRANSACTION_ID")
                # Parent must exist as a selected sale and belong to the same merchant.
                parent = next((candidate for candidate in selected
                               if candidate["transaction_id"] == original_id), None)
                if parent is None or parent["type"] != "SALE":
                    raise ValueError("REFUND_ORIGINAL_SALE_NOT_FOUND")
                if parent["merchant_id"] != merchant_id:
                    raise ValueError("REFUND_MERCHANT_MISMATCH")

            clean.append({
                **row,
                "amount_usd": amount,
                "transaction_date": event_date.isoformat(),
                "loaded_at": loaded_at.isoformat().replace("+00:00", "Z"),
                "risk_level_as_of_transaction": risk,
                "source_row": row["source_row"],
            })
        except InvalidOperation:
            quarantined.append({**row, "reason": "INVALID_AMOUNT"})
        except (ValueError, KeyError) as exc:
            reason = str(exc) or "INVALID_ROW"
            quarantined.append({**row, "reason": reason})

    # Current merchant risk is the risk record effective on the latest business-event date.
    report_as_of = max(parse_date(row["transaction_date"]) for row in clean)
    latest_screening = {}
    unmatched_screenings = []
    for row in screenings:
        mid = row["merchant_id"]
        if mid not in merchant_by_id:
            unmatched_screenings.append({**row, "reason": "UNKNOWN_MERCHANT_ID"})
            continue
        checked = parse_timestamp(row["checked_at"])
        if mid not in latest_screening or checked > latest_screening[mid][0]:
            latest_screening[mid] = (checked, row)

    totals = defaultdict(lambda: {
        "completed_sales_amount_usd": Decimal("0.00"),
        "completed_refunds_amount_usd": Decimal("0.00"),
        "pending_refunds_amount_usd": Decimal("0.00"),
        "completed_sales_count": 0,
        "completed_refunds_count": 0,
        "pending_refunds_count": 0,
    })
    for row in clean:
        t = totals[row["merchant_id"]]
        if row["type"] == "SALE" and row["status"] == "COMPLETED":
            t["completed_sales_amount_usd"] += row["amount_usd"]
            t["completed_sales_count"] += 1
        elif row["type"] == "REFUND" and row["status"] == "COMPLETED":
            t["completed_refunds_amount_usd"] += row["amount_usd"]
            t["completed_refunds_count"] += 1
        elif row["type"] == "REFUND" and row["status"] == "PENDING":
            t["pending_refunds_amount_usd"] += row["amount_usd"]
            t["pending_refunds_count"] += 1

    summary = []
    for mid, merchant in sorted(merchant_by_id.items()):
        risk = effective_risk(mid, report_as_of, merchants)
        screening = latest_screening.get(mid)
        t = totals[mid]
        sales = t["completed_sales_amount_usd"]
        pct = (t["completed_refunds_amount_usd"] / sales * 100) if sales else Decimal("0")
        summary.append({
            "merchant_id": mid,
            "merchant_name": merchant["merchant_name"],
            "risk_level_as_of_report_date": risk,
            "latest_screening_result": screening[1]["result"] if screening else "NO_RESULT",
            "latest_screening_checked_at": screening[1]["checked_at"] if screening else "",
            **t,
            "refund_to_sales_pct": pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "report_as_of_transaction_date": report_as_of.isoformat(),
        })

    # Findings are descriptive prioritization signals, not allegations.
    ranked = sorted(summary, key=lambda r: r["refund_to_sales_pct"], reverse=True)
    findings = [
        {
            "finding": "Highest completed refund-to-sales percentage",
            "detail": (
                f'{ranked[0]["merchant_id"]} ({ranked[0]["merchant_name"]}) has '
                f'{ranked[0]["refund_to_sales_pct"]}% completed refunds relative to completed sales.'
            ),
        },
        {
            "finding": "Higher refund percentage combined with a review signal",
            "detail": "; ".join(
                f'{r["merchant_id"]} ({r["refund_to_sales_pct"]}%, risk={r["risk_level_as_of_report_date"]}, '
                f'screening={r["latest_screening_result"]})'
                for r in summary
                if r["refund_to_sales_pct"] > 0 and (
                    r["risk_level_as_of_report_date"] == "HIGH"
                    or r["latest_screening_result"] in {"POSSIBLE_MATCH", "CONFIRMED_MATCH"}
                )
            ) or "No merchants met this descriptive condition."
        },
    ]

    clean_fields = list(clean[0].keys()) if clean else []
    write_csv(output_dir / "clean_transactions.csv", clean, clean_fields)
    summary_fields = list(summary[0].keys()) if summary else []
    write_csv(output_dir / "merchant_summary.csv", summary, summary_fields)
    quarantine_fields = list(dict.fromkeys(
        key for row in quarantined for key in row.keys()
    ))
    write_csv(output_dir / "quarantined_rows.csv", quarantined, quarantine_fields)
    duplicate_fields = list(dict.fromkeys(
        key for row in duplicate_rows for key in row.keys()
    ))
    write_csv(output_dir / "duplicate_rows.csv", duplicate_rows, duplicate_fields)
    write_csv(
        output_dir / "unmatched_screening_rows.csv",
        unmatched_screenings,
        list(unmatched_screenings[0].keys()) if unmatched_screenings else ["screening_id", "merchant_id", "result", "checked_at", "reason"],
    )
    with (output_dir / "findings.json").open("w", encoding="utf-8") as handle:
        json.dump(findings, handle, indent=2)
    run_summary = {
        "transactions_rows_read": len(transactions),
        "canonical_transaction_versions_considered": len(selected) + len(pre_rejected),
        "valid_transaction_rows_kept": len(clean),
        "duplicate_rows_set_aside": len(duplicate_rows),
        "rows_quarantined": len(quarantined),
        "quarantine_reasons": dict(sorted(
            (reason, sum(1 for row in quarantined if row.get("reason") == reason))
            for reason in {row.get("reason") for row in quarantined}
        )),
        "merchants_rows_read": len(merchants),
        "screening_rows_read": len(screenings),
        "unmatched_screening_rows_set_aside": len(unmatched_screenings),
        "report_as_of_transaction_date": report_as_of.isoformat(),
        "screening_currentness_rule": "maximum checked_at per known merchant",
        "risk_rule": "effective-dated risk record containing transaction_date",
    }
    with (output_dir / "run_summary.json").open("w", encoding="utf-8") as handle:
        json.dump(run_summary, handle, indent=2)
    return run_summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("source_data"))
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    args = parser.parse_args()
    print(json.dumps(build(args.input_dir, args.output_dir), indent=2))


if __name__ == "__main__":
    main()
