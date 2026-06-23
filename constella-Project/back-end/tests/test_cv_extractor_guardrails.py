import os
import unittest

os.environ.setdefault("GROQ_API_KEY", "test-key")

from app.extractor_with_langgraph import (
    _heuristic_extract_from_text,
    _load_cv_text_from_bytes,
    _normalize_and_balance_payload,
    _reflect_and_validate_skills,
)


class CvExtractorGuardrailTests(unittest.TestCase):
    def test_drops_unsupported_generic_but_keeps_evidenced_soft_skill(self):
        cv_text = "Created brand assets in Photoshop. Led a team of three designers."
        payload = {
            "skills": [
                {
                    "name": "Data Analysis",
                    "category": "hard_skill",
                    "years_experience": 0,
                    "skill_level": "Unknown",
                    "evidence": "Created brand assets",
                },
                {
                    "name": "Leadership",
                    "category": "soft_skill",
                    "years_experience": 0,
                    "skill_level": "Senior",
                    "evidence": "Led a team of three designers",
                },
            ]
        }

        result = _normalize_and_balance_payload(payload, cv_text)
        names = {item["name"] for item in result["skills"]}

        self.assertNotIn("Data Analysis", names)
        self.assertIn("Leadership", names)

    def test_programming_languages_are_tool_tech_category_and_hard_skills_are_capped(self):
        cv_text = "Python Java React " + " ".join(f"Skill{i}" for i in range(12))
        payload = {
            "skills": [
                {
                    "name": "Python",
                    "category": "tool_tech",
                    "years_experience": 0,
                    "skill_level": "Unknown",
                    "evidence": "Python",
                },
                *[
                    {
                        "name": f"Skill{i}",
                        "category": "hard_skill",
                        "years_experience": i,
                        "skill_level": "Mid-Level",
                        "evidence": f"Skill{i}",
                    }
                    for i in range(12)
                ],
            ]
        }

        result = _normalize_and_balance_payload(payload, cv_text)
        hard_skills = [item for item in result["skills"] if item["category"] == "hard_skill"]
        python = next(item for item in result["skills"] if item["name"] == "Python")

        self.assertEqual(python["category"], "tool_tech")
        self.assertLessEqual(len(hard_skills), 10)

    def test_experience_and_level_follow_duration_evidence(self):
        cv_text = "5 years working with React on production applications."
        payload = {
            "skills": [
                {
                    "name": "React",
                    "category": "tool_tech",
                    "years_experience": 5,
                    "skill_level": "Junior",
                    "evidence": "5 years working with React",
                }
            ]
        }

        result = _normalize_and_balance_payload(payload, cv_text)
        react = result["skills"][0]

        self.assertEqual(react["years_experience"], 5)
        self.assertEqual(react["skill_level"], "Senior")

    def test_invalid_pdf_header_gets_clear_error(self):
        with self.assertRaisesRegex(RuntimeError, "valid PDF header"):
            _load_cv_text_from_bytes(b"-----not a real pdf-----", "cv.pdf")

    def test_rate_limit_fallback_does_not_extract_single_letter_noise(self):
        summary = _heuristic_extract_from_text(
            "Built dashboards with React and Python. Presented to clients in English."
        )
        tool_names = {item["name"] for item in summary["core_tools_and_tech"]}

        self.assertIn("Python", tool_names)
        self.assertIn("React", tool_names)
        self.assertNotIn("C", tool_names)
        self.assertNotIn("R", tool_names)

    def test_reflection_merges_llm_and_evidence_candidates(self):
        cv_text = (
            "Software Engineer. Skills: Go, Node.js, PostgreSQL, Docker. "
            "Implemented microservices and REST APIs."
        )
        initial = {
            "skills": [
                {
                    "name": "Go",
                    "category": "tool_tech",
                    "years_experience": 0,
                    "skill_level": "Unknown",
                    "evidence": "Go",
                }
            ]
        }

        reflected = _reflect_and_validate_skills(initial, cv_text)
        names = {item["name"] for item in reflected["skills"]}

        self.assertIn("Go", names)
        self.assertIn("Node.js", names)
        self.assertIn("PostgreSQL", names)
        self.assertIn("Docker", names)
        self.assertIn("Microservices", names)


if __name__ == "__main__":
    unittest.main()
