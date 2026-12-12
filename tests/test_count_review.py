import contextlib
import io
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from test_build_public_data import builder


class CountReviewTests(unittest.TestCase):
    def setUp(self):
        self.today = datetime(2026, 12, 11, 5, tzinfo=timezone.utc)
        self.raw = [{"canonical_event_uid": "evt-1", "来源": "https://example.org/a", "原始日期": "2026/12/10"}]
        self.table = [{"canonical_event_uid": "evt-1", "source": "https://example.org/a", "original_date": "2026-12-10"}]
        self.old = [{"event_id": str(i), "date_sort": "2026-10-12"} for i in range(12)]
        self.overview = {"total_records": 1, "latest_date": "2026-12-10"}

    def review(self, approve="", extra_warning=False):
        _, report = builder.quality_gate_records([{"quality_flags": []}], 1, len(self.old))
        if extra_warning:
            report["checks"][2]["status"] = "warning"
        with contextlib.redirect_stdout(io.StringIO()):
            builder.review_count_change(report, self.raw, self.table, self.old, self.overview, self.today, approve)
        return report

    def test_default_holds_previous_and_only_exact_review_changes_baseline(self):
        pending = self.review()
        self.assertFalse(pending["gate_passed"])
        digest = pending["count_review"]["sha256"]
        self.assertFalse(self.review("a" * 64)["gate_passed"])
        accepted = self.review(digest)
        self.assertTrue(accepted["gate_passed"])
        self.assertEqual(accepted["checks"][1]["status"], "reviewed")
        self.assertFalse(self.review(digest, extra_warning=True)["gate_passed"])
        self.table[0]["description_cn"] = "changed"
        self.assertFalse(self.review(digest)["gate_passed"])

    def test_empty_duplicate_mismatch_and_stale_do_not_offer_review(self):
        self.table[0]["canonical_event_uid"] = 1
        self.assertNotIn("count_review", self.review())
        self.table[0]["canonical_event_uid"] = "evt-1"
        self.raw[0]["canonical_event_uid"] = "other"
        self.assertNotIn("count_review", self.review())
        self.raw[0]["canonical_event_uid"] = "evt-1"
        self.overview["total_records"] = 3
        self.assertNotIn("count_review", self.review())
        self.overview["total_records"] = 1
        self.today = datetime(2026, 12, 15, tzinfo=timezone.utc)
        self.assertNotIn("count_review", self.review())
        self.raw.clear()
        self.assertNotIn("count_review", self.review())

    def test_identical_counts_cannot_hide_duplicates_or_swapped_urls(self):
        self.table[0]["source"] = "https://example.org/unrelated"
        self.assertNotIn("count_review", self.review())
        self.table[0]["source"] = "https://example.org/a"
        self.raw *= 2
        self.table *= 2
        self.overview["total_records"] = 2
        _, report = builder.quality_gate_records([{}, {}], 2, len(self.old))
        self.assertFalse(builder.review_count_change(report, self.raw, self.table, self.old,
                                                     self.overview, self.today))
        self.assertNotIn("count_review", report)

    def test_schedule_and_backdated_replay_cannot_authorize(self):
        for event, flags in (("schedule", []), ("workflow_dispatch", ["--from-existing"]),
                             ("workflow_dispatch", ["--build-at", "2026-12-11T00:00:00Z"])):
            with patch.dict(os.environ, {"GITHUB_EVENT_NAME": event}), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    builder.main(["--reviewed-count-sha256", "a" * 64, *flags])
