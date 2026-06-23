import unittest
from unittest.mock import patch

from app.team_builder_node import team_builder_node


class TeamBuilderSkillPriorityTests(unittest.TestCase):
    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_exact_skill_coverage_beats_fewer_existing_assignments(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 2,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Framework setup",
                            "skills": ["PyTorch"],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                        },
                        {
                            "name": "Model Implementation",
                            "skills": ["Python", "Keras", "TensorFlow"],
                            "start_days_from_kickoff": 2,
                            "duration_days": 2,
                        },
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "mostafa",
                        "name": "Mostafa",
                        "filename": "Mostafa",
                        "summary": {"tools": ["Python", "Keras", "PyTorch"]},
                    },
                    {
                        "employee_id": "hany",
                        "name": "Hany",
                        "filename": "Hany",
                        "summary": {"tools": ["Python"]},
                    },
                ],
            }
        )["team"]

        assignments_by_employee = {
            member["employee_id"]: [item["task_name"] for item in member["assignments"]]
            for member in result["team"]
        }
        self.assertIn("Model Implementation", assignments_by_employee["mostafa"])
        self.assertNotIn("Model Implementation", assignments_by_employee.get("hany", []))

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_rebuild_spreads_assignments_across_requested_team_size(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 3,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Task A",
                            "skills": [],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                        },
                        {
                            "name": "Task B",
                            "skills": [],
                            "start_days_from_kickoff": 1,
                            "duration_days": 1,
                        },
                        {
                            "name": "Task C",
                            "skills": [],
                            "start_days_from_kickoff": 2,
                            "duration_days": 1,
                        },
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "emp1",
                        "name": "Employee 1",
                        "filename": "Employee 1",
                        "summary": {"skills": ["Python"]},
                    },
                    {
                        "employee_id": "emp2",
                        "name": "Employee 2",
                        "filename": "Employee 2",
                        "summary": {"skills": ["Python"]},
                    },
                    {
                        "employee_id": "emp3",
                        "name": "Employee 3",
                        "filename": "Employee 3",
                        "summary": {"skills": ["Python"]},
                    },
                ],
            }
        )["team"]

        self.assertEqual(len(result["team"]), 3)
        self.assertEqual(
            sorted(len(member["assignments"]) for member in result["team"]),
            [1, 1, 1],
        )

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_required_skill_tasks_are_not_forced_to_unqualified_employee(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Data pipeline",
                            "skills": ["SQL"],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "designer",
                        "name": "Designer",
                        "filename": "Designer",
                        "summary": {"skills": ["Figma"]},
                    }
                ],
            }
        )["team"]

        self.assertEqual(result["team"], [])
        self.assertEqual(result["unassigned_tasks"], ["Data pipeline"])

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_senior_requirement_prefers_senior_experience(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 2,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Architecture review",
                            "skills": [
                                {
                                    "name": "Architecture",
                                    "required_level": "Senior",
                                }
                            ],
                            "start_days_from_kickoff": 0,
                            "duration_days": 2,
                            "estimated_hours": 8,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "junior",
                        "name": "Junior Engineer",
                        "filename": "Junior Engineer",
                        "summary": {
                            "skills": [
                                {
                                    "name": "Architecture",
                                    "years_experience": 1,
                                    "level": "Junior",
                                }
                            ]
                        },
                    },
                    {
                        "employee_id": "senior",
                        "name": "Senior Engineer",
                        "filename": "Senior Engineer",
                        "summary": {
                            "skills": [
                                {
                                    "name": "Architecture",
                                    "years_experience": 6,
                                    "level": "Senior",
                                }
                            ]
                        },
                    },
                ],
            }
        )["team"]

        self.assertEqual(result["team"][0]["employee_id"], "senior")

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_overloaded_employee_is_skipped_even_with_exact_skill(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 2,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Analytics query",
                            "skills": ["SQL"],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                            "estimated_hours": 2,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "overloaded",
                        "name": "Overloaded Analyst",
                        "filename": "Overloaded Analyst",
                        "summary": {"skills": ["SQL"]},
                        "required_daily_hours": 8.5,
                    },
                    {
                        "employee_id": "available",
                        "name": "Available Analyst",
                        "filename": "Available Analyst",
                        "summary": {"skills": ["SQL"]},
                        "required_daily_hours": 1,
                    },
                ],
            }
        )["team"]

        self.assertEqual(result["team"][0]["employee_id"], "available")


if __name__ == "__main__":
    unittest.main()
