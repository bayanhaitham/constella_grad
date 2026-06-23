import unittest

from app.routes.auth import _cleanup_expired_verifications


class RecordingCursor:
    def __init__(self):
        self.queries = []

    def execute(self, query, params=None):
        self.queries.append(" ".join(str(query).split()))


class AuthSchemaTests(unittest.TestCase):
    def test_cleanup_initializes_pending_verification_table_first(self):
        cursor = RecordingCursor()

        _cleanup_expired_verifications(cursor)

        self.assertIn(
            "CREATE TABLE IF NOT EXISTS pending_verification",
            cursor.queries[0],
        )
        self.assertEqual(
            cursor.queries[-1],
            "DELETE FROM pending_verification WHERE expires_at < NOW()",
        )


if __name__ == "__main__":
    unittest.main()
