import unittest
from unittest.mock import patch

from app.routes.tasks import _task_assignee_ids


class AssignmentCursor:
    def __init__(self):
        self.queries = []
        self.rows = []

    def execute(self, query, params=None):
        self.queries.append(query)
        if "FROM employee_task" in query:
            self.rows = [("canonical-employee",)]
        elif "owner_employee_id" in query:
            self.rows = [("stale-owner",)]

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class TaskAssignmentConsistencyTests(unittest.TestCase):
    @patch("app.routes.tasks.is_task_assignable_employee", return_value=True)
    @patch("app.routes.tasks.get_employee_link_column", return_value="emp_id")
    @patch("app.routes.tasks.get_table_columns")
    def test_employee_task_is_canonical_when_owner_is_stale(
        self, table_columns, _employee_link, _assignable
    ):
        table_columns.side_effect = lambda _cur, table: {
            "employee_task": {"task_id", "emp_id"},
            "task": {"task_id", "owner_employee_id"},
        }[table]
        cursor = AssignmentCursor()

        result = _task_assignee_ids(cursor, 42)

        self.assertEqual(result, ["canonical-employee"])
        self.assertFalse(any("SELECT owner_employee_id" in query for query in cursor.queries))


if __name__ == "__main__":
    unittest.main()
