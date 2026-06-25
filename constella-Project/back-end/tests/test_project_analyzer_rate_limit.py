import unittest

from app.project_analyzer_node import is_rate_limit_error


class ProjectAnalyzerRateLimitTests(unittest.TestCase):
    def test_detects_groq_rate_limit_error(self):
        exc = RuntimeError(
            "groq.RateLimitError: Error code: 429 - rate_limit_exceeded"
        )

        self.assertTrue(is_rate_limit_error(exc))

    def test_does_not_mark_plain_validation_error_as_rate_limit(self):
        exc = RuntimeError("Validation failed: missing tasks")

        self.assertFalse(is_rate_limit_error(exc))


if __name__ == "__main__":
    unittest.main()
