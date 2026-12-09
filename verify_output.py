
import csv
import json
from pathlib import Path
from decimal import Decimal

OUTPUT = Path("output")


def read_csv(filename):
    with (OUTPUT / filename).open(
        newline="", encoding="utf-8"
    ) as f:
        return list(csv.DictReader(f))

# /Users/amitsoni/Documents/Interview_Prep/Autodesk Assignment/autodesk_assessment/verify_output.py
def verify():

    clean = read_csv("clean_transactions.csv")
    quarantine = read_csv("quarantined_rows.csv")
    duplicates = read_csv("duplicate_rows.csv")
    summary = read_csv("merchant_summary.csv")

    with (OUTPUT / "run_summary.json").open() as f:
        metrics = json.load(f)

    # 1. Record counts
    assert len(clean) == 36
    assert len(quarantine) == 4
    assert len(duplicates) == 2
    assert len(summary) == 8

    # 2. Transaction IDs should be unique
    ids = [row["transaction_id"] for row in clean]
    assert len(ids) == len(set(ids))

    # 3. Verify corrected transaction
    t006 = next(
        row for row in clean
        if row["transaction_id"] == "T006"
    )
    assert Decimal(t006["amount_usd"]) == Decimal("175.00")

    # 4. Verify late refund
    r005 = next(
        row for row in clean
        if row["transaction_id"] == "R005"
    )
    assert r005["loaded_at"].startswith("2026-03-02")

    # 5. Verify refund percentage
    m104 = next(
        row for row in summary
        if row["merchant_id"] == "M104"
    )
    assert Decimal(m104["refund_to_sales_pct"]) == Decimal("41.67")

    # 6. Verify run summary reconciliation
    assert metrics["valid_transaction_rows_kept"] == len(clean)
    assert metrics["rows_quarantined"] == len(quarantine)
    assert metrics["duplicate_rows_set_aside"] == len(duplicates)

    print("All independent validation checks passed!")


if __name__ == "__main__":
    verify()
