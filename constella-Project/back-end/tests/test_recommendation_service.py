import unittest

from app.recommendation_service import rank_candidates, workload_signal


class RecommendationWorkloadTests(unittest.TestCase):
    def test_actual_projected_hours_drive_availability(self):
        self.assertEqual(
            workload_signal(20, workload_hours=2, projected_workload_hours=5)[
                "availability_score"
            ],
            100,
        )
        self.assertEqual(
            workload_signal(0, workload_hours=7, projected_workload_hours=9)[
                "availability_score"
            ],
            0,
        )

    def test_skill_match_and_workload_rank_candidate(self):
        candidates = [
            {
                "employee_id": "matched",
                "name": "Matched",
                "skills": ["Python", "SQL"],
                "assigned_tasks": 2,
                "workload_hours": 2,
                "projected_workload_hours": 5,
            },
            {
                "employee_id": "unmatched",
                "name": "Unmatched",
                "skills": ["Design"],
                "assigned_tasks": 0,
                "workload_hours": 0,
                "projected_workload_hours": 3,
            },
        ]

        ranked = rank_candidates(candidates, ["Python", "SQL"], set())

        self.assertEqual(ranked[0]["employee_id"], "matched")
        self.assertEqual(ranked[0]["skill_match_score"], 100)
        self.assertEqual(ranked[0]["projected_workload_hours"], 5)


if __name__ == "__main__":
    unittest.main()
