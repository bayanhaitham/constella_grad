import unittest
from decimal import Decimal
from unittest.mock import patch

from app.project_report import (
    _format_lesson_metric_percentages,
    _generate_ai_narrative,
    _learning_recommendations,
    _polish_lessons,
    _polish_report_text,
    _serialize,
    _stakeholder_takeaways,
    _task_breakdown,
    _timeline_metrics,
    _work_style_analysis,
    _workload_distribution,
)


class ProjectReportMetricTests(unittest.TestCase):
    def test_task_breakdown_counts_statuses_and_late_tasks(self):
        project = {"completed_at": "2026-06-10T00:00:00+00:00"}
        tasks = [
            {
                "status": "Completed",
                "progress": 100,
                "planned_end": "2026-06-09",
                "completed_at": "2026-06-09T00:00:00+00:00",
            },
            {
                "status": "Completed",
                "progress": 100,
                "planned_end": "2026-06-08",
                "completed_at": "2026-06-10T00:00:00+00:00",
            },
            {"status": "Blocked", "progress": 25, "planned_end": "2026-06-12"},
            {"status": "Review", "progress": 50, "planned_end": "2026-06-12"},
        ]

        result = _task_breakdown(project, tasks)

        self.assertEqual(result["total_tasks"], 4)
        self.assertEqual(result["completed_tasks"], 2)
        self.assertEqual(result["late_tasks"], 1)
        self.assertEqual(result["blocked_tasks"], 1)
        self.assertEqual(result["review_tasks"], 1)
        self.assertEqual(result["completion_rate"], 0.5)

    def test_timeline_delay_uses_project_deadline_and_completion(self):
        project = {
            "start_date": "2026-06-01",
            "deadline": "2026-06-10",
            "completed_at": "2026-06-13T00:00:00+00:00",
        }

        result = _timeline_metrics(project, [])

        self.assertEqual(result["delay_days"], 3)
        self.assertEqual(result["timeline_deviation_days"], 3)

    def test_workload_distribution_flags_imbalance(self):
        team = [
            {"employee_id": "a", "employee_name": "A", "assigned_tasks": 4, "total_estimated_hours": 30},
            {"employee_id": "b", "employee_name": "B", "assigned_tasks": 1, "total_estimated_hours": 5},
        ]

        result = _workload_distribution(team)

        self.assertEqual(result["average_estimated_hours"], 17.5)
        self.assertLess(result["load_balance_score"], 1.0)
        self.assertEqual(result["overloaded_employees"][0]["employee_id"], "a")
        self.assertEqual(result["underused_employees"][0]["employee_id"], "b")
        self.assertIn("A handled 30 hours", result["load_balance_explanation"])
        self.assertIn("B handled 5 hours", result["load_balance_explanation"])

    def test_workload_distribution_explains_balanced_team_positively(self):
        team = [
            {"employee_id": "a", "employee_name": "A", "assigned_tasks": 2, "total_estimated_hours": 10},
            {"employee_id": "b", "employee_name": "B", "assigned_tasks": 2, "total_estimated_hours": 10},
        ]

        result = _workload_distribution(team)

        self.assertGreater(result["load_balance_score"], 0.85)
        self.assertEqual(
            result["load_balance_explanation"],
            "Workload was well distributed across the team.",
        )

    def test_learning_recommendations_use_missing_skills_and_blockers(self):
        team = [
            {
                "employee_id": "e1",
                "employee_name": "Employee 1",
                "average_skill_match": 0.74,
                "missing_skills_encountered": [{"skill": "Docker", "count": 2}],
            }
        ]
        skill_analysis = {"most_common_missing_skills": [{"skill": "CI/CD", "count": 3}]}
        task_breakdown = {"blocked_tasks": 1}

        result = _learning_recommendations(team, skill_analysis, task_breakdown)

        focus_skills = [item["focus_skill"] for item in result]
        self.assertIn("Docker", focus_skills)
        self.assertIn("CI/CD", focus_skills)
        self.assertIn("Blocker resolution", focus_skills)
        docker = next(item for item in result if item["focus_skill"] == "Docker")
        self.assertEqual(docker["current_skill_match"], 0.74)
        self.assertIn(
            "Employee 1 should complete a learning path for Docker",
            docker["recommended_action"],
        )
        cicd = next(item for item in result if item["focus_skill"] == "CI/CD")
        self.assertIn("1 out of 1 team members lacked proficiency in CI/CD", cicd["recommended_action"])

    def test_polish_lessons_replaces_same_day_with_positive_no_delay_note(self):
        result = _polish_lessons(
            ["The project was completed on the same day it started."],
            {"start_date": "2026-06-01", "completed_at": "2026-06-01T12:00:00+00:00"},
            {"delay_days": 0, "actual_start": "2026-06-01", "actual_end": "2026-06-01T12:00:00+00:00"},
            {"total_tasks": 2, "completed_tasks": 2},
        )

        self.assertIn("The project was delivered ahead of schedule with no delays.", result)
        self.assertNotIn("The project was completed on the same day it started.", result)
        self.assertNotIn("The project was completed within a single working day.", result)

    def test_polish_lessons_replaces_same_day_for_short_project_with_delay(self):
        result = _polish_lessons(
            ["The project was completed on the same day it started."],
            {"start_date": "2026-06-01", "completed_at": "2026-06-01T12:00:00+00:00"},
            {"delay_days": 1, "actual_start": "2026-06-01", "actual_end": "2026-06-01T12:00:00+00:00"},
            {"total_tasks": 2, "completed_tasks": 1},
        )

        self.assertIn("The project was completed within a single working day.", result)
        self.assertNotIn("The project was completed on the same day it started.", result)

    def test_format_lesson_metric_percentages(self):
        self.assertEqual(
            _format_lesson_metric_percentages(
                "The average skill match score was 0.9028, indicating a good match."
            ),
            "The average skill match score was 90%, indicating a good match.",
        )
        self.assertEqual(
            _format_lesson_metric_percentages(
                "The project had a completion rate of 1.0, with all tasks completed."
            ),
            "The project had a completion rate of 100%, with all tasks completed.",
        )
        self.assertEqual(
            _format_lesson_metric_percentages(
                "The average estimated hours per task was 6.0 hours."
            ),
            "The average estimated hours per task was 6.0 hours.",
        )

    def test_polish_report_text_formats_percentages_and_plain_decimals(self):
        self.assertEqual(
            _polish_report_text("The load balance score was 0.6667."),
            "The load balance score was 67%.",
        )
        self.assertEqual(
            _polish_report_text("The average estimated hours was 6.0 hours."),
            "The average estimated hours was 6 hours.",
        )

    def test_stakeholder_takeaways_are_business_readable(self):
        result = _stakeholder_takeaways(
            {"delay_days": 0},
            {"total_tasks": 6, "completed_tasks": 6, "completion_rate": 1.0},
            {"average_skill_match_score": 0.9028},
            {"load_balance_explanation": "A handled 20 hours while B handled 10 hours, creating a 50% workload gap."},
            {"total_alerts": 2, "unresolved_alerts": 0},
            {"team_compatibility_score": 0.88, "assessment_coverage": 1.0},
        )

        self.assertIn("Delivery: 6 of 6 tasks were completed (100%).", result)
        self.assertIn("Schedule: The project closed with no recorded delay.", result)
        self.assertIn("Team fit: The average skill match was 90%, based on saved team-builder matches.", result)
        self.assertIn(
            "Team compatibility: 88% collaboration fit, based on work-style assessments covering 100% of the team.",
            result,
        )

    def test_work_style_analysis_calculates_team_compatibility(self):
        team = [
            {"employee_id": "e1", "employee_name": "Employee 1"},
            {"employee_id": "e2", "employee_name": "Employee 2"},
        ]
        reports = {
            "e1": {
                "scores": {"collaboration": 80, "ownership": 70},
                "score_labels": {"collaboration": "High", "ownership": "High"},
                "project_work_style_type": "ABCD",
                "project_work_style_name": "Structured Collaborator",
                "report": {"summary": "Works well with structure."},
            },
            "e2": {
                "scores": {"collaboration": 70, "ownership": 60},
                "score_labels": {"collaboration": "High", "ownership": "Moderate"},
                "project_work_style_type": "ABCE",
                "project_work_style_name": "Balanced Collaborator",
                "report": {"summary": "Works well with feedback."},
            },
        }

        with patch("app.project_report.load_work_style_reports", return_value=reports):
            result = _work_style_analysis(None, team)

        self.assertTrue(result["used_in_team_builder"])
        self.assertEqual(result["assessment_coverage"], 1.0)
        self.assertEqual(result["team_compatibility_score"], 0.9)
        self.assertEqual(result["profiled_members"], 2)
        self.assertEqual(result["profiles"][0]["work_style_name"], "Structured Collaborator")
        self.assertEqual(result["interpretation"], "High compatibility")
        self.assertIn("collaborate smoothly", result["business_summary"])
        self.assertEqual(result["team_builder_signal_label"], "Used as a team-building signal")

    def test_serialize_converts_nested_decimal_values(self):
        result = _serialize(
            {
                "budget": Decimal("1200.00"),
                "tasks": [{"estimated_hours": Decimal("7.50")}],
            }
        )

        self.assertEqual(result["budget"], 1200)
        self.assertEqual(result["tasks"][0]["estimated_hours"], 7.5)

    def test_ai_narrative_uses_llm_json_response(self):
        class FakeResponse:
            content = """
            {
              "executive_summary": "AI-written summary from facts.",
              "lessons_learned": ["Keep project risks visible."],
              "learning_recommendations": [
                {
                  "employee_id": null,
                  "employee_name": "Team",
                  "focus_skill": "Docker",
                  "reason": "Docker was missing.",
                  "recommended_action": "Run a Docker workshop."
                }
              ]
            }
            """

        class FakeLlm:
            def invoke(self, _prompt):
                return FakeResponse()

        with patch("app.project_report._get_report_llm", return_value=FakeLlm()):
            result = _generate_ai_narrative(
                {"metrics": {"completion_rate": 1.0}},
                "fallback summary",
                ["fallback lesson"],
                [],
            )

        self.assertEqual(result["ai_status"], "generated")
        self.assertEqual(result["ai_model"], "llama-3.3-70b-versatile")
        self.assertEqual(result["ai_summary"], "AI-written summary from facts.")
        self.assertEqual(result["lessons_learned"], ["Keep project risks visible."])
        self.assertEqual(result["learning_recommendations"][0]["focus_skill"], "Docker")

    def test_ai_narrative_falls_back_when_llm_fails(self):
        class FailingLlm:
            def invoke(self, _prompt):
                raise RuntimeError("provider unavailable")

        with patch("app.project_report._get_report_llm", return_value=FailingLlm()):
            result = _generate_ai_narrative(
                {"metrics": {"completion_rate": 1.0}},
                "fallback summary",
                ["fallback lesson"],
                [{"focus_skill": "SQL"}],
            )

        self.assertEqual(result["ai_status"], "fallback")
        self.assertEqual(result["ai_summary"], "fallback summary")
        self.assertEqual(result["lessons_learned"], ["fallback lesson"])
        self.assertEqual(result["learning_recommendations"], [{"focus_skill": "SQL"}])
        self.assertIn("provider unavailable", result["ai_error"])


if __name__ == "__main__":
    unittest.main()
