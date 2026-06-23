import unittest
from collections import Counter

from app.project_work_style import (
    DIMENSIONS,
    QUESTION_BANK,
    AssessmentQuestion,
    generate_project_work_style_report,
    generate_type_code,
    label_scores,
    normalize_likert_average,
    reverse_score,
    score_responses,
    validate_question_bank,
)
from app.project_work_style.exceptions import (
    QuestionBankValidationError,
    ResponseValidationError,
)


def complete_responses(value=3):
    return {question.id: value for question in QUESTION_BANK}


class QuestionBankTests(unittest.TestCase):
    def test_total_question_count_is_exactly_33(self):
        self.assertEqual(len(QUESTION_BANK), 33)
        validate_question_bank(QUESTION_BANK)

    def test_every_dimension_has_exactly_3_questions(self):
        counts = Counter(question.dimension for question in QUESTION_BANK)
        self.assertEqual(set(counts), set(DIMENSIONS))
        for dimension in DIMENSIONS:
            self.assertEqual(counts[dimension], 3)

    def test_every_dimension_has_reverse_scored_question(self):
        for dimension in DIMENSIONS:
            self.assertTrue(
                any(
                    question.reverse_scored
                    for question in QUESTION_BANK
                    if question.dimension == dimension
                )
            )

    def test_duplicate_question_ids_are_rejected(self):
        broken = list(QUESTION_BANK)
        broken[1] = AssessmentQuestion(
            id=broken[0].id,
            dimension=broken[1].dimension,
            text=broken[1].text,
            reverse_scored=broken[1].reverse_scored,
        )

        with self.assertRaises(QuestionBankValidationError):
            validate_question_bank(tuple(broken))

    def test_unsupported_dimensions_are_rejected(self):
        broken = list(QUESTION_BANK)
        broken[0] = AssessmentQuestion(
            id=broken[0].id,
            dimension="unsupported_dimension",
            text=broken[0].text,
            reverse_scored=broken[0].reverse_scored,
        )

        with self.assertRaises(QuestionBankValidationError):
            validate_question_bank(tuple(broken))


class ScoringTests(unittest.TestCase):
    def test_missing_responses_are_rejected(self):
        responses = complete_responses()
        responses.pop("q1")

        with self.assertRaises(ResponseValidationError):
            score_responses(responses, QUESTION_BANK)

    def test_invalid_likert_values_are_rejected(self):
        responses = complete_responses()
        responses["q1"] = 6

        with self.assertRaises(ResponseValidationError):
            score_responses(responses, QUESTION_BANK)

    def test_reverse_scoring_works_correctly(self):
        self.assertEqual(reverse_score(1), 5)
        self.assertEqual(reverse_score(3), 3)
        self.assertEqual(reverse_score(5), 1)

    def test_scores_normalize_to_0_100(self):
        self.assertEqual(normalize_likert_average(1), 0)
        self.assertEqual(normalize_likert_average(3), 50)
        self.assertEqual(normalize_likert_average(5), 100)

        responses = {}
        for question in QUESTION_BANK:
            responses[question.id] = 1 if question.reverse_scored else 5

        scores = score_responses(responses, QUESTION_BANK)
        self.assertTrue(all(score == 100 for score in scores.values()))

    def test_score_labels_are_correct(self):
        labels = label_scores(
            {
                "low": 39,
                "moderate_low": 40,
                "moderate_high": 69,
                "high": 70,
            }
        )

        self.assertEqual(labels["low"], "Low")
        self.assertEqual(labels["moderate_low"], "Moderate")
        self.assertEqual(labels["moderate_high"], "Moderate")
        self.assertEqual(labels["high"], "High")


class TypeAndReportTests(unittest.TestCase):
    def test_project_type_generation_is_correct(self):
        scores = {
            "collaboration": 75,
            "meeting_comfort": 65,
            "async_preference": 40,
            "structure_preference": 80,
            "ownership": 70,
            "deep_focus": 55,
            "ambiguity_tolerance": 45,
            "feedback_receptiveness": 60,
            "conflict_handling": 58,
            "autonomy_preference": 62,
            "pace_preference": 85,
        }

        self.assertEqual(generate_type_code(scores), "CSLE")

        scores.update(
            {
                "collaboration": 30,
                "meeting_comfort": 30,
                "async_preference": 80,
                "structure_preference": 75,
                "deep_focus": 90,
                "pace_preference": 45,
            }
        )
        self.assertEqual(generate_type_code(scores), "ISAD")

    def test_final_report_contains_required_fields(self):
        responses = complete_responses()
        report = generate_project_work_style_report(responses, QUESTION_BANK)

        required_fields = {
            "assessment_version",
            "status",
            "scores",
            "score_labels",
            "project_work_style_type",
            "project_work_style_name",
            "summary",
            "ideal_contributor_traits",
            "risk_factors",
            "recommended_management_style",
            "best_fit_employee_patterns",
            "note",
        }

        self.assertEqual(required_fields, set(report))
        self.assertEqual(report["assessment_version"], "v1")
        self.assertEqual(report["status"], "completed")
        self.assertEqual(set(report["scores"]), set(DIMENSIONS))
        self.assertEqual(set(report["score_labels"]), set(DIMENSIONS))
        self.assertIn("not a psychological assessment", report["note"])


if __name__ == "__main__":
    unittest.main()
