from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("score_impact", ROOT / "scripts" / "score_impact.py")
score_impact = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(score_impact)


def pr(
    number: int,
    author: str,
    title: str,
    additions: int,
    deletions: int,
    changed_files: int,
    created_at: str,
    merged_at: str,
    paths: list[str],
    labels: list[str] | None = None,
    commits: int = 1,
):
    return {
        "number": number,
        "title": title,
        "url": f"https://example.test/{number}",
        "author": {"login": author, "__typename": "User"},
        "createdAt": created_at,
        "mergedAt": merged_at,
        "additions": additions,
        "deletions": deletions,
        "changedFiles": changed_files,
        "labels": labels or [],
        "files": [{"path": path} for path in paths],
        "commits": {"totalCount": commits},
    }


class WeightedImpactScoreTests(unittest.TestCase):
    def test_scores_are_weighted_log_scaled_and_componentized(self):
        dataset = {
            "prs": [
                pr(
                    1,
                    "alice",
                    "fix(security): harden ingestion auth path",
                    900,
                    250,
                    18,
                    "2026-05-01T00:00:00Z",
                    "2026-05-02T00:00:00Z",
                    [
                        "plugin-server/src/ingestion/auth.ts",
                        "plugin-server/src/ingestion/auth.test.ts",
                    ],
                    ["security", "bug"],
                    commits=4,
                ),
                pr(
                    2,
                    "alice",
                    "feat(billing): add usage limits",
                    450,
                    80,
                    9,
                    "2026-05-03T00:00:00Z",
                    "2026-05-05T00:00:00Z",
                    ["products/billing/frontend/Billing.tsx", "products/billing/frontend/Billing.test.tsx"],
                    ["feature"],
                    commits=2,
                ),
                pr(
                    3,
                    "bob",
                    "feat(insights): chart option",
                    260,
                    60,
                    6,
                    "2026-05-01T00:00:00Z",
                    "2026-05-05T00:00:00Z",
                    ["frontend/src/scenes/insights/Insight.tsx"],
                    ["feature"],
                    commits=2,
                ),
                pr(
                    4,
                    "cara",
                    "docs: clarify setup",
                    30,
                    5,
                    1,
                    "2026-05-01T00:00:00Z",
                    "2026-05-20T00:00:00Z",
                    ["docs/setup.md"],
                    ["docs"],
                    commits=1,
                ),
            ]
        }

        rows, _scored_prs = score_impact.score_engineers(dataset)

        self.assertEqual(["alice", "bob", "cara"], [row["login"] for row in rows])
        self.assertEqual(rows[0]["weightedScore"], 100.0)
        self.assertGreater(rows[0]["weightedScore"] - rows[1]["weightedScore"], 5.0)
        for row in rows:
            self.assertGreaterEqual(row["weightedScore"], 0.0)
            self.assertLessEqual(row["weightedScore"], 100.0)
            self.assertEqual(
                {
                    "shipped",
                    "riskComplexity",
                    "reliability",
                    "deliveryDiscipline",
                },
                set(row["components"].keys()),
            )
            self.assertEqual(
                {
                    "shipped": 50,
                    "riskComplexity": 25,
                    "reliability": 15,
                    "deliveryDiscipline": 10,
                },
                row["weights"],
            )


if __name__ == "__main__":
    unittest.main()
