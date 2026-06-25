import unittest
from unittest.mock import patch

from app.team_builder_node import team_builder_node


class TeamBuilderSkillPriorityTests(unittest.TestCase):
    def _semantic_embedding(self, values):
        vectors = {
            "backend development": [1.0, 0.0, 0.0, 0.0],
            "asp net core": [0.84, 0.5426, 0.0, 0.0],
            "sql server": [0.0, 0.0, 1.0, 0.0],
            "postgresql": [0.0, 0.0, 0.65, 0.7599],
        }
        return [vectors.get(str(value).lower(), [0.0, 0.0, 0.0, 1.0]) for value in values]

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

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_skills_beat_work_style_when_candidate_is_unqualified(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 2,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Backend implementation",
                            "description": "Implement backend logic independently.",
                            "skills": [
                                {
                                    "name": "Python",
                                    "required_level": "Mid-Level",
                                    "importance": "critical",
                                }
                            ],
                            "task_work_style": {
                                "deep_focus": "High",
                                "autonomy_preference": "High",
                            },
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                            "estimated_hours": 6,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "skilled",
                        "name": "Skilled Engineer",
                        "filename": "Skilled Engineer",
                        "summary": {
                            "skills": [
                                {
                                    "name": "Python",
                                    "years_experience": 3,
                                    "level": "Mid-Level",
                                }
                            ]
                        },
                        "work_style": {
                            "scores": {
                                "deep_focus": 45,
                                "autonomy_preference": 45,
                            }
                        },
                    },
                    {
                        "employee_id": "style_only",
                        "name": "Style Match",
                        "filename": "Style Match",
                        "summary": {"skills": ["Figma"]},
                        "work_style": {
                            "scores": {
                                "deep_focus": 90,
                                "autonomy_preference": 90,
                            }
                        },
                    },
                ],
            }
        )["team"]

        self.assertEqual(result["team"][0]["employee_id"], "skilled")
        assignment = result["team"][0]["assignments"][0]
        self.assertIn("skill_score", assignment)
        self.assertIn("assignment_reason", assignment)

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_work_style_breaks_tie_when_skill_scores_are_close(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 2,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Deep focus implementation",
                            "description": "Implement backend logic with limited handoff.",
                            "skills": [
                                {
                                    "name": "Python",
                                    "required_level": "Mid-Level",
                                    "importance": "critical",
                                }
                            ],
                            "task_work_style": {
                                "deep_focus": "High",
                                "autonomy_preference": "High",
                                "structure_preference": "Moderate",
                            },
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                            "estimated_hours": 6,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "low_fit",
                        "name": "Low Fit",
                        "filename": "Low Fit",
                        "summary": {
                            "skills": [
                                {
                                    "name": "Python",
                                    "years_experience": 3,
                                    "level": "Mid-Level",
                                }
                            ]
                        },
                        "work_style": {
                            "scores": {
                                "deep_focus": 20,
                                "autonomy_preference": 25,
                                "structure_preference": 25,
                            }
                        },
                    },
                    {
                        "employee_id": "high_fit",
                        "name": "High Fit",
                        "filename": "High Fit",
                        "summary": {
                            "skills": [
                                {
                                    "name": "Python",
                                    "years_experience": 3,
                                    "level": "Mid-Level",
                                }
                            ]
                        },
                        "work_style": {
                            "scores": {
                                "deep_focus": 90,
                                "autonomy_preference": 85,
                                "structure_preference": 55,
                            }
                        },
                    },
                ],
            }
        )["team"]

        self.assertEqual(result["team"][0]["employee_id"], "high_fit")

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_missing_critical_skill_blocks_assignment_when_alternative_exists(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 2,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Database migration",
                            "description": "Migrate database schema and validate SQL queries.",
                            "skills": [
                                {
                                    "name": "SQL",
                                    "required_level": "Mid-Level",
                                    "importance": "critical",
                                },
                                {
                                    "name": "Git",
                                    "required_level": "Junior",
                                    "importance": "optional",
                                },
                            ],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                            "estimated_hours": 6,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "missing_sql",
                        "name": "Missing SQL",
                        "filename": "Missing SQL",
                        "summary": {"skills": ["Git"]},
                    },
                    {
                        "employee_id": "has_sql",
                        "name": "Has SQL",
                        "filename": "Has SQL",
                        "summary": {
                            "skills": [
                                {
                                    "name": "SQL",
                                    "years_experience": 3,
                                    "level": "Mid-Level",
                                }
                            ]
                        },
                    },
                ],
            }
        )["team"]

        self.assertEqual(result["team"][0]["employee_id"], "has_sql")

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_all_weak_candidates_leave_task_unassigned_with_reason(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Critical SQL migration",
                            "skills": [
                                {
                                    "name": "SQL",
                                    "required_level": "Mid-Level",
                                    "importance": "critical",
                                }
                            ],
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
        self.assertEqual(result["unassigned_tasks"], ["Critical SQL migration"])
        self.assertIn("Critical SQL migration", result["unassigned_task_reasons"])

    @patch("app.team_builder_node.vector_skill_similarity_lookup", side_effect=RuntimeError("vector unavailable"))
    @patch("app.team_builder_node.get_embedding_function")
    def test_scores_each_required_skill_independently_with_semantic_details(self, embedding, _vector_lookup):
        embedding.return_value = self._semantic_embedding

        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Backend data API",
                            "skills": [
                                {
                                    "name": "Backend Development",
                                    "required_level": "Mid-Level",
                                    "importance": "critical",
                                },
                                {
                                    "name": "SQL Server",
                                    "required_level": "Junior",
                                    "importance": "important",
                                },
                            ],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                            "estimated_hours": 6,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "backend_dev",
                        "name": "Backend Developer",
                        "filename": "Backend Developer",
                        "summary": {
                            "core_tools_and_tech": [
                                {
                                    "name": "ASP.NET Core",
                                    "years_experience": 2,
                                    "skill_level": "Mid-Level",
                                },
                                {
                                    "name": "PostgreSQL",
                                    "years_experience": 1,
                                    "skill_level": "Junior",
                                },
                            ]
                        },
                    }
                ],
            }
        )["team"]

        assignment = result["team"][0]["assignments"][0]
        details = assignment["skill_match_details"]
        self.assertEqual(len(details), 2)
        self.assertEqual(details[0]["match_type"], "strong_semantic")
        self.assertEqual(details[0]["score"], 0.8)
        self.assertEqual(details[1]["match_type"], "related")
        self.assertEqual(details[1]["score"], 0.5)
        self.assertGreater(assignment["skill_score"], 0.6)
        self.assertLess(assignment["skill_score"], 0.8)

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_java_does_not_match_javascript(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Java service",
                            "skills": [
                                {
                                    "name": "Java",
                                    "required_level": "Junior",
                                    "importance": "critical",
                                }
                            ],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "frontend",
                        "name": "Frontend Engineer",
                        "filename": "Frontend Engineer",
                        "summary": {"core_tools_and_tech": ["JavaScript"]},
                    }
                ],
            }
        )["team"]

        self.assertEqual(result["team"], [])
        self.assertEqual(result["unassigned_tasks"], ["Java service"])

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_support_source_skill_does_not_block_core_data_science_assignment(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Dataset Search",
                            "description": "Search for a dataset from Kaggle.",
                            "skills": ["Data Science", "Kaggle"],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "data_scientist",
                        "name": "Data Scientist",
                        "filename": "Data Scientist",
                        "summary": {"skills": ["Data Science"]},
                    }
                ],
            }
        )["team"]

        self.assertEqual(result["team"][0]["employee_id"], "data_scientist")
        assignment = result["team"][0]["assignments"][0]
        self.assertIn("data science", assignment["skills_match"])
        self.assertIn("kaggle", assignment["missing_skills"])

    @patch(
        "app.team_builder_node.vector_skill_similarity_lookup",
        return_value={
            ("numpy", "python"): 0.56,
            ("pandas", "python"): 0.51,
            ("python", "python"): 1.0,
        },
    )
    @patch("app.team_builder_node.get_embedding_function", return_value=lambda values: [[1.0] for _ in values])
    def test_semantic_tool_overlap_assigns_data_preprocessing_task(self, _embedding, _vector_lookup):
        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Data Preprocessing",
                            "description": "Prepare the dataset using preprocessing techniques.",
                            "skills": ["NumPy", "Pandas", "Python"],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "python_data",
                        "name": "Python Data",
                        "filename": "Python Data",
                        "summary": {"skills": ["Python"]},
                    }
                ],
            }
        )["team"]

        self.assertEqual(result["team"][0]["employee_id"], "python_data")
        assignment = result["team"][0]["assignments"][0]
        self.assertGreaterEqual(assignment["skill_score"], 0.6)

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_specific_analyzer_skill_aliases_match_broader_employee_skills(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 3,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Search for dataset",
                            "skills": ["Data sourcing", "Kaggle"],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                            "estimated_hours": 2,
                        },
                        {
                            "name": "Choose pre-trained model",
                            "skills": ["Deep learning", "Model selection"],
                            "start_days_from_kickoff": 1,
                            "duration_days": 1,
                            "estimated_hours": 2,
                        },
                        {
                            "name": "Create project presentation",
                            "skills": ["Technical writing", "Presentation design"],
                            "start_days_from_kickoff": 2,
                            "duration_days": 1,
                            "estimated_hours": 2,
                        },
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "data",
                        "name": "Data Scientist",
                        "filename": "Data Scientist",
                        "summary": {"skills": ["Data Science", "Data Analysis"]},
                    },
                    {
                        "employee_id": "ml",
                        "name": "ML Engineer",
                        "filename": "ML Engineer",
                        "summary": {"skills": ["Deep Learning", "Machine Learning"]},
                    },
                    {
                        "employee_id": "docs",
                        "name": "Documentation Lead",
                        "filename": "Documentation Lead",
                        "summary": {"skills": ["Documentation", "Communication", "Presentation"]},
                    },
                ],
            }
        )["team"]

        self.assertEqual(result["unassigned_tasks"], [])
        assigned = {
            assignment["task_name"]
            for member in result["team"]
            for assignment in member["assignments"]
        }
        self.assertEqual(
            assigned,
            {
                "Search for dataset",
                "Choose pre-trained model",
                "Create project presentation",
            },
        )

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_non_overlapping_tasks_do_not_accumulate_daily_workload(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Model implementation",
                            "skills": ["Python"],
                            "start_days_from_kickoff": 0,
                            "duration_days": 4,
                            "estimated_hours": 24,
                        },
                        {
                            "name": "Model refinement",
                            "skills": ["Python"],
                            "start_days_from_kickoff": 4,
                            "duration_days": 2,
                            "estimated_hours": 8,
                        },
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "ml",
                        "name": "ML Engineer",
                        "filename": "ML Engineer",
                        "summary": {"skills": ["Python"]},
                    }
                ],
            }
        )["team"]

        self.assertEqual(result["unassigned_tasks"], [])
        self.assertEqual(len(result["team"][0]["assignments"]), 2)

    @patch("app.team_builder_node.get_embedding_function", return_value=None)
    def test_dotnet_does_not_match_neural_network_architecture(self, _embedding):
        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Neural architecture",
                            "skills": ["Neural network architecture"],
                            "start_days_from_kickoff": 0,
                            "duration_days": 1,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "dotnet",
                        "name": ".NET Engineer",
                        "filename": ".NET Engineer",
                        "summary": {"skills": [".NET"]},
                    }
                ],
            }
        )["team"]

        self.assertEqual(result["team"], [])
        self.assertEqual(result["unassigned_tasks"], ["Neural architecture"])

    @patch(
        "app.team_builder_node.vector_skill_similarity_lookup",
        return_value={
            ("machine learning", "deep learning"): 0.86,
            ("machine learning", "computer vision"): 0.74,
            ("python", "python"): 1.0,
            ("pytorch", "pytorch"): 1.0,
        },
    )
    @patch("app.team_builder_node.get_embedding_function", return_value=lambda values: [[1.0] for _ in values])
    def test_vector_capability_match_assigns_even_when_level_is_unknown(self, _embedding, _vector_lookup):
        result = team_builder_node(
            {
                "num_employees": 1,
                "project_analysis": {
                    "tasks": [
                        {
                            "name": "Implement custom model",
                            "description": "Implement a custom machine learning model.",
                            "skills": [
                                {
                                    "name": "Machine Learning",
                                    "required_level": "Mid-Level",
                                    "importance": "critical",
                                },
                                {
                                    "name": "Python",
                                    "required_level": "Junior",
                                    "importance": "important",
                                },
                                {
                                    "name": "PyTorch",
                                    "required_level": "Junior",
                                    "importance": "important",
                                },
                            ],
                            "start_days_from_kickoff": 0,
                            "duration_days": 2,
                            "estimated_hours": 10,
                        }
                    ]
                },
                "employee_skills": [
                    {
                        "employee_id": "ml_emp",
                        "name": "ML Employee",
                        "filename": "ML Employee",
                        "summary": {
                            "core_hard_skills": ["Deep Learning", "Computer Vision"],
                            "core_tools_and_tech": [
                                "Python",
                                "PyTorch",
                                "TensorFlow",
                                "Keras",
                            ],
                        },
                    }
                ],
            }
        )["team"]

        self.assertEqual(result["team"][0]["employee_id"], "ml_emp")
        assignment = result["team"][0]["assignments"][0]
        self.assertEqual(assignment["missing_skills"], [])
        self.assertGreaterEqual(assignment["skill_score"], 0.9)
        self.assertEqual(
            assignment["skill_match_details"][0]["match_type"],
            "strong_semantic",
        )


if __name__ == "__main__":
    unittest.main()
