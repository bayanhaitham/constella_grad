import unittest
from unittest.mock import patch

from app.skill_matching import vector_skill_similarity_lookup


class FakeSkillCollection:
    def __init__(self):
        self.upsert_payload = None

    def upsert(self, **payload):
        self.upsert_payload = payload

    def query(self, **payload):
        return {
            "documents": [["ASP.NET Core", "PostgreSQL"]],
            "distances": [[0.18, 0.42]],
        }


class SkillMatchingVectorTests(unittest.TestCase):
    @patch("app.skill_matching.get_skill_collection")
    def test_vector_lookup_persists_and_converts_cosine_distance_to_similarity(self, collection_factory):
        collection = FakeSkillCollection()
        collection_factory.return_value = collection

        lookup = vector_skill_similarity_lookup(
            ["Backend Development"],
            ["ASP.NET Core", "PostgreSQL"],
        )

        self.assertAlmostEqual(lookup[("Backend Development", "ASP.NET Core")], 0.82)
        self.assertAlmostEqual(lookup[("Backend Development", "PostgreSQL")], 0.58)
        self.assertGreaterEqual(len(collection.upsert_payload["ids"]), 3)


if __name__ == "__main__":
    unittest.main()
