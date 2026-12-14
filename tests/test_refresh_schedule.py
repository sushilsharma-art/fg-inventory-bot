import unittest
from datetime import date, datetime, timezone

from refresh_schedule import plan_refresh


class RefreshScheduleTests(unittest.TestCase):
    def test_start_is_exactly_1100_ist(self):
        before = datetime(2026, 12, 15, 5, 29, 59, tzinfo=timezone.utc)
        start = datetime(2026, 12, 15, 5, 30, tzinfo=timezone.utc)
        self.assertFalse(plan_refresh(before, "schedule")[1])
        self.assertEqual(plan_refresh(start, "schedule")[:2], (date(2026, 12, 15), True))

    def test_late_cron_does_not_try_the_next_days_unavailable_exports(self):
        now = datetime(2026, 12, 14, 19, 52, tzinfo=timezone.utc)
        self.assertEqual(plan_refresh(now, "schedule")[:2], (date(2026, 12, 15), False))

    def test_independent_retries_only_when_not_verified_current(self):
        now = datetime(2026, 12, 15, 8, 47, tzinfo=timezone.utc)
        live = {"report_date": "2026-12-15", "status": "success", "payload_sha256": "f" * 64}
        self.assertFalse(plan_refresh(now, "schedule", live=live)[1])
        self.assertTrue(plan_refresh(now, "schedule", live={**live, "report_date": "2026-12-14"})[1])
        self.assertTrue(plan_refresh(now, "schedule", live={**live, "payload_sha256": ""})[1])
        self.assertTrue(plan_refresh(now, "push", live=live)[1])

    def test_manual_check_keeps_explicit_dates(self):
        now = datetime(2026, 12, 15, 4, 30, tzinfo=timezone.utc)
        self.assertEqual(
            plan_refresh(now, "workflow_dispatch", "2026-12-15")[:2], (date(2026, 12, 15), True)
        )
