import os
import unittest
from datetime import date, datetime, time, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.alert_agent import _coerce_datetime, _open_alert_condition


class AlertDeadlineTests(unittest.TestCase):
    def test_date_deadline_uses_end_of_local_day(self):
        with patch.dict(os.environ, {"ALERT_TIMEZONE": "Africa/Cairo"}):
            result = _coerce_datetime(date(2026, 6, 20))

        self.assertIsNotNone(result)
        self.assertEqual(result.tzinfo, timezone.utc)
        local_result = result.astimezone(ZoneInfo("Africa/Cairo"))
        self.assertEqual(local_result.date(), date(2026, 6, 20))
        self.assertEqual(local_result.time(), time.max)

    def test_iso_date_string_uses_end_of_local_day(self):
        with patch.dict(os.environ, {"ALERT_TIMEZONE": "Africa/Cairo"}):
            result = _coerce_datetime("2026-06-20")

        local_result = result.astimezone(ZoneInfo("Africa/Cairo"))
        self.assertEqual(local_result.date(), date(2026, 6, 20))
        self.assertEqual(local_result.time(), time.max)

    def test_naive_datetime_is_interpreted_in_alert_timezone(self):
        with patch.dict(os.environ, {"ALERT_TIMEZONE": "Africa/Cairo"}):
            result = _coerce_datetime(datetime(2026, 6, 20, 10, 30))

        local_result = result.astimezone(ZoneInfo("Africa/Cairo"))
        self.assertEqual(local_result.replace(tzinfo=None), datetime(2026, 6, 20, 10, 30))


class AlertStateTests(unittest.TestCase):
    def test_null_is_resolved_is_treated_as_open(self):
        self.assertEqual(
            _open_alert_condition({"is_resolved"}),
            "COALESCE(is_resolved, FALSE) = FALSE",
        )


if __name__ == "__main__":
    unittest.main()
