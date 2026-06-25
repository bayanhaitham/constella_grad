import unittest
from datetime import date
from unittest.mock import patch

from app.task_utils import (
    calculate_employee_workload_details,
    working_days_left,
    workload_status,
)


class WorkloadDateTests(unittest.TestCase):
    def test_past_and_today_deadlines_use_one_day(self):
        today = date(2026, 6, 22)
        self.assertEqual(working_days_left(date(2026, 6, 20), today), 1)
        self.assertEqual(working_days_left(today, today), 1)

    def test_weekends_are_excluded(self):
        friday = date(2026, 6, 19)
        monday = date(2026, 6, 22)
        self.assertEqual(working_days_left(monday, friday), 2)


class WorkloadStatusTests(unittest.TestCase):
    def test_status_boundaries(self):
        self.assertEqual(workload_status(3.99), "Available")
        self.assertEqual(workload_status(4), "Busy")
        self.assertEqual(workload_status(8), "Busy")
        self.assertEqual(workload_status(8.01), "Overloaded")


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def fetchall(self):
        return self.rows


class EmployeeWorkloadTests(unittest.TestCase):
    @patch("app.task_utils.get_table_columns")
    def test_missing_deadline_uses_remaining_task_duration(self, columns):
        columns.side_effect = lambda _cur, table: {
            "task": {
                "task_id",
                "project_id",
                "status",
                "estimated_hours",
                "duration_days",
                "progress_percent",
                "deadline",
            },
            "employee_task": {"task_id", "employee_id"},
            "project": {"project_id", "start_date", "status", "closed_at"},
        }[table]
        cursor = FakeCursor([(1, "Analysis", 16, 4, 50, None)])

        result = calculate_employee_workload_details(cursor, "EMP001")

        self.assertEqual(result["required_daily_hours"], 4.0)
        self.assertEqual(result["tasks"][0]["remaining_hours"], 8.0)
        self.assertEqual(result["tasks"][0]["working_days_left"], 2)
        query = cursor.executed[-1][0]
        self.assertIn("JOIN project p ON p.project_id = t.project_id", query)
        self.assertIn("p.start_date IS NOT NULL", query)

    @patch("app.task_utils.get_table_columns")
    def test_calculates_remaining_daily_hours_with_duration_fallback(self, columns):
        columns.side_effect = lambda _cur, table: {
            "task": {
                "task_id",
                "project_id",
                "status",
                "estimated_hours",
                "duration_days",
                "progress_percent",
                "deadline",
            },
            "employee_task": {"task_id", "employee_id"},
            "project": {"project_id", "start_date", "status", "closed_at"},
        }[table]
        cursor = FakeCursor(
            [
                (1, "API", 16, 2, 50, date(2026, 6, 23)),  # 8 hours / 2 days
                (2, "UI", None, 2, None, date(2026, 6, 24)),  # 16 hours / 3 days
            ]
        )

        result = calculate_employee_workload_details(
            cursor, "EMP001", today=date(2026, 6, 22)
        )

        self.assertEqual(result["total_daily_workload"], 9.33)
        self.assertEqual(result["status"], "Overloaded")
        self.assertEqual(result["tasks"][0]["remaining_hours"], 8)
        self.assertEqual(result["tasks"][0]["working_days_left"], 2)
        self.assertEqual(result["tasks"][1]["estimate_source"], "duration_days")
        self.assertEqual(result["tasks"][1]["daily_hours_needed"], 5.33)
        self.assertEqual(cursor.executed[-1][1], ("EMP001",))


if __name__ == "__main__":
    unittest.main()
