#!/usr/bin/env python3
"""Debug Team Builder semantic matching for two skill strings.

Usage:
    python scripts/semantic_match_debug.py "Machine Learning" "PyTorch"
    python scripts/semantic_match_debug.py "SQL Server" "PostgreSQL" --embedding
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import sys
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def load_matching_helpers(show_import_output: bool = False):
    stream = None if show_import_output else io.StringIO()
    with contextlib.redirect_stdout(stream):
        from app.team_builder_node import (
            _bucket_skill_similarity,
            _clean_skill_name,
            _infer_skill_category,
            _raw_pair_similarity,
            _semantic_family_similarity,
            _skill_similarity,
            get_embedding_function,
        )

    return {
        "bucket": _bucket_skill_similarity,
        "clean": _clean_skill_name,
        "infer_category": _infer_skill_category,
        "raw_pair": _raw_pair_similarity,
        "semantic_family": _semantic_family_similarity,
        "skill_similarity": _skill_similarity,
        "get_embedding_function": get_embedding_function,
    }


def cosine(left_vector, right_vector) -> float:
    dot = sum(float(a) * float(b) for a, b in zip(left_vector, right_vector))
    left_norm = math.sqrt(sum(float(a) * float(a) for a in left_vector))
    right_norm = math.sqrt(sum(float(b) * float(b) for b in right_vector))
    if not left_norm or not right_norm:
        return 0.0
    return max(-1.0, min(1.0, dot / (left_norm * right_norm)))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Show Team Builder semantic matching score for two skill strings."
    )
    parser.add_argument("left", help="Required task skill, e.g. 'Machine Learning'")
    parser.add_argument("right", help="Employee skill, e.g. 'PyTorch'")
    parser.add_argument(
        "--left-category",
        choices=["hard_skill", "tool_tech", "soft_skill", "language"],
        help="Override inferred category for the left/required skill.",
    )
    parser.add_argument(
        "--right-category",
        choices=["hard_skill", "tool_tech", "soft_skill", "language"],
        help="Override inferred category for the right/employee skill.",
    )
    parser.add_argument(
        "--embedding",
        action="store_true",
        help="Also load SentenceTransformer and show vector cosine similarity.",
    )
    parser.add_argument(
        "--show-import-output",
        action="store_true",
        help="Show backend import output such as database pool warnings.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    helpers = load_matching_helpers(args.show_import_output)

    clean_left = helpers["clean"](args.left)
    clean_right = helpers["clean"](args.right)
    left_category = args.left_category or helpers["infer_category"](clean_left)
    right_category = args.right_category or helpers["infer_category"](clean_right)
    exact = clean_left == clean_right

    fallback_similarity = helpers["skill_similarity"](clean_left, clean_right)
    semantic_family_similarity = helpers["semantic_family"](clean_left, clean_right)

    embedding_similarity = None
    similarity_lookup = {}
    if args.embedding:
        embedding_function = helpers["get_embedding_function"]()
        if embedding_function is None:
            print("Embedding function unavailable; using deterministic fallback only.")
        else:
            vectors = embedding_function([clean_left, clean_right])
            embedding_similarity = cosine(vectors[0], vectors[1])
            similarity_lookup[(clean_left, clean_right)] = embedding_similarity

    required_skill = {
        "name": clean_left,
        "display_name": args.left,
        "category": left_category,
        "importance": "important",
        "required_level": "Junior",
    }
    employee_skill = {
        "name": clean_right,
        "display_name": args.right,
        "category": right_category,
        "level": "Unknown",
        "years_experience": 0.0,
    }

    production_similarity = helpers["raw_pair"](
        required_skill,
        employee_skill,
        similarity_lookup,
    )
    bucket_score, match_type = helpers["bucket"](production_similarity, exact)

    print(
        json.dumps(
            {
                "left": args.left,
                "right": args.right,
                "normalized_left": clean_left,
                "normalized_right": clean_right,
                "left_category": left_category,
                "right_category": right_category,
                "exact_normalized_match": exact,
                "deterministic_similarity": round(fallback_similarity, 4),
                "semantic_family_similarity": round(semantic_family_similarity, 4),
                "embedding_similarity": (
                    round(embedding_similarity, 4)
                    if embedding_similarity is not None
                    else None
                ),
                "production_similarity": round(production_similarity, 4),
                "match_type": match_type,
                "bucket_score": bucket_score,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
