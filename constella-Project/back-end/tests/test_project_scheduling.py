import unittest
from datetime import date

from app.routes.projects import _compute_task_deadline, _compute_task_start


class ProjectSchedulingTests(unittest.TestCase):
    def test_weekend_kickoff_moves_task_start_to_monday(self):
        self.assertEqual(
            _compute_task_start(date(2026, 6, 20), 0),
            date(2026, 6, 22),
        )

    def test_two_day_task_gets_two_working_days(self):
        self.assertEqual(
            _compute_task_deadline(date(2026, 6, 20), 0, 2),
            date(2026, 6, 23),
        )

    def test_deadline_skips_weekend(self):
        self.assertEqual(
            _compute_task_deadline(date(2026, 6, 19), 0, 2),
            date(2026, 6, 22),
        )


if __name__ == "__main__":
    unittest.main()
