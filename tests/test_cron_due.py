"""Report schedules: UTC time + weekdays in the schedule's timezone."""

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pytz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'nutify' / 'core' / 'scheduler'))
import cron_due  # noqa: E402  (stdlib-only module, imported directly)

PHX = pytz.timezone('America/Phoenix')  # UTC-7, no DST


def utc(y, m, d, h, mi):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


class CronDueTests(unittest.TestCase):
    def test_weekdays_are_respected(self):
        # 08:00 Phoenix = 15:00 UTC, Monday-Friday.
        expr = '0 15 * * 1,2,3,4,5'
        self.assertTrue(cron_due.is_due(utc(2026, 12, 21, 15, 0), expr, PHX))   # Monday
        self.assertFalse(cron_due.is_due(utc(2026, 12, 20, 15, 0), expr, PHX))  # Sunday
        self.assertFalse(cron_due.is_due(utc(2026, 12, 26, 15, 0), expr, PHX))  # Saturday

    def test_evening_time_that_is_tomorrow_in_utc(self):
        # 18:00 Phoenix Monday = 01:00 UTC Tuesday; must run Monday evening.
        expr = '0 1 * * 1'
        self.assertTrue(cron_due.is_due(utc(2026, 12, 22, 1, 0), expr, PHX))    # Tue 01:00 UTC = Mon 18:00 PHX
        self.assertFalse(cron_due.is_due(utc(2026, 12, 21, 1, 0), expr, PHX))   # Mon 01:00 UTC = Sun 18:00 PHX

    def test_only_the_matching_minute(self):
        expr = '30 15 * * *'
        self.assertTrue(cron_due.is_due(utc(2026, 12, 21, 15, 30), expr, PHX))
        self.assertFalse(cron_due.is_due(utc(2026, 12, 21, 15, 31), expr, PHX))
        self.assertFalse(cron_due.is_due(utc(2026, 12, 21, 16, 30), expr, PHX))

    def test_sunday_as_7_and_ranges(self):
        self.assertTrue(cron_due.is_due(utc(2026, 12, 20, 15, 0), '0 15 * * 7', PHX))
        self.assertTrue(cron_due.is_due(utc(2026, 12, 23, 15, 0), '0 15 * * 1-5', PHX))

    def test_bad_expression_never_fires(self):
        self.assertFalse(cron_due.is_due(utc(2026, 12, 21, 15, 0), 'garbage', PHX))

    def test_register_runs_once_per_minute(self):
        runs = []

        class FakeJob:
            def __init__(self):
                self.fn = None

            def do(self, fn):
                self.fn = fn
                return self

            def tag(self, _):
                return self

        class FakeEvery:
            def __init__(self, job):
                self.job = job
                self.seconds = job

        class FakeSchedule:
            def __init__(self):
                self.job = FakeJob()

            def every(self, _n):
                return FakeEvery(self.job)

        fake = FakeSchedule()
        now = datetime.now(timezone.utc)
        expr = f'{now.minute} {now.hour} * * *'
        cron_due.register(fake, 'report_1', expr, lambda: runs.append(1))
        fake.job.fn()
        fake.job.fn()
        self.assertEqual(len(runs), 1)


if __name__ == '__main__':
    unittest.main()
