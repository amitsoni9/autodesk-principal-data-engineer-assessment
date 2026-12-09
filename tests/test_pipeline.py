import csv
import json
import tempfile
import unittest
from pathlib import Path

from src.pipeline import build


ROOT = Path(__file__).resolve().parents[1]


class PipelineAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.output = Path(self.temp_dir.name) / "output"
        self.summary = build(ROOT / "source_data", self.output)

    def tearDown(self):
        self.temp_dir.cleanup()

    def rows(self, filename):
        with (self.output / filename).open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def test_run_counts_and_quarantine(self):
        self.assertEqual(self.summary["transactions_rows_read"], 42)
        self.assertEqual(self.summary["valid_transaction_rows_kept"], 36)
        self.assertEqual(self.summary["duplicate_rows_set_aside"], 2)
        self.assertEqual(self.summary["rows_quarantined"], 4)
        self.assertEqual(
            set(self.summary["quarantine_reasons"]),
            {"INVALID_AMOUNT", "MISSING_MERCHANT_ID",
             "UNKNOWN_MERCHANT_ID", "UNSUPPORTED_TRANSACTION_TYPE"},
        )

    def test_corrected_transaction_version_wins(self):
        rows = self.rows("clean_transactions.csv")
        t006 = [row for row in rows if row["transaction_id"] == "T006"]
        self.assertEqual(len(t006), 1)
        self.assertEqual(t006[0]["amount_usd"], "175.00")

    def test_late_refund_is_included_and_pending_is_separate(self):
        rows = self.rows("clean_transactions.csv")
        r005 = [row for row in rows if row["transaction_id"] == "R005"]
        self.assertEqual(len(r005), 1)
        self.assertEqual(r005[0]["loaded_at"], "2026-03-02T00:00:00Z")
        summary = {row["merchant_id"]: row for row in self.rows("merchant_summary.csv")}
        self.assertEqual(summary["M104"]["completed_refunds_amount_usd"], "500.00")
        self.assertEqual(summary["M106"]["pending_refunds_amount_usd"], "25.00")
        self.assertEqual(summary["M106"]["completed_refunds_amount_usd"], "150.00")

    def test_latest_screening_result_is_used(self):
        summary = {row["merchant_id"]: row for row in self.rows("merchant_summary.csv")}
        self.assertEqual(summary["M105"]["latest_screening_result"], "CLEAR")
        self.assertEqual(summary["M102"]["latest_screening_result"], "CONFIRMED_MATCH")
        self.assertEqual(summary["M104"]["latest_screening_result"], "POSSIBLE_MATCH")

    def test_quarantine_and_unmatched_screening_are_auditable(self):
        quarantine = self.rows("quarantined_rows.csv")
        self.assertEqual({row["transaction_id"] for row in quarantine},
                         {"X001", "X002", "X003", "X004"})
        unmatched = self.rows("unmatched_screening_rows.csv")
        self.assertEqual([row["screening_id"] for row in unmatched], ["S010"])

    def test_risk_and_refund_rate(self):
        summary = {row["merchant_id"]: row for row in self.rows("merchant_summary.csv")}
        self.assertEqual(summary["M104"]["risk_level_as_of_report_date"], "HIGH")
        self.assertEqual(summary["M104"]["refund_to_sales_pct"], "41.67")


if __name__ == "__main__":
    unittest.main()
