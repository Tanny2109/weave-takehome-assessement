from __future__ import annotations

import unittest

from dashboard_data import (
    area_rows,
    build_summary,
    component_breakdown,
    get_engineer,
    leaderboard_rows,
    top_pr_rows,
)


SAMPLE_DATA = {
    "metadata": {
        "sourceMetadata": {
            "repo": "PostHog/posthog",
            "windowStart": "2026-02-10",
            "windowEnd": "2026-05-10",
            "complete": True,
        },
        "weights": {
            "shipped": 50,
            "riskComplexity": 25,
            "reliability": 15,
            "deliveryDiscipline": 10,
        },
    },
    "engineers": [
        {
            "login": "alice",
            "weightedScore": 100.0,
            "prsAuthored": 12,
            "components": {
                "shipped": {"score": 100, "weightedPoints": 50},
                "riskComplexity": {"score": 90, "weightedPoints": 22.5},
                "reliability": {"score": 80, "weightedPoints": 12},
                "deliveryDiscipline": {"score": 70, "weightedPoints": 7},
            },
            "areas": {"frontend": 12.5, "backend": 9.0},
            "topPRs": [
                {
                    "number": 123,
                    "title": "feat: launch dashboard",
                    "url": "https://github.com/PostHog/posthog/pull/123",
                    "area": "frontend",
                    "rawScore": 4.2,
                }
            ],
        },
        {
            "login": "bob",
            "weightedScore": 91.2,
            "prsAuthored": 8,
            "components": {
                "shipped": {"score": 92, "weightedPoints": 46},
                "riskComplexity": {"score": 84, "weightedPoints": 21},
                "reliability": {"score": 70, "weightedPoints": 10.5},
                "deliveryDiscipline": {"score": 68, "weightedPoints": 6.8},
            },
            "areas": {"querying": 11.0},
            "topPRs": [],
        },
    ],
    "scoredPRs": [{"number": 123}, {"number": 456}],
}


class DashboardDataTests(unittest.TestCase):
    def test_leaderboard_rows_include_components_and_rank(self):
        rows = leaderboard_rows(SAMPLE_DATA, limit=2)

        self.assertEqual(1, rows[0]["Rank"])
        self.assertEqual("alice", rows[0]["Engineer"])
        self.assertEqual(100.0, rows[0]["Score"])
        self.assertEqual(90, rows[0]["Risk / complexity"])

    def test_component_breakdown_uses_readable_labels_and_weights(self):
        engineer = get_engineer(SAMPLE_DATA, "alice")
        rows = component_breakdown(engineer)

        self.assertEqual("Shipped PR impact", rows[0]["Component"])
        self.assertEqual(50, rows[0]["Weight"])
        self.assertEqual(100, sum(row["Weight"] for row in rows))

    def test_top_pr_rows_keep_clickable_urls(self):
        engineer = get_engineer(SAMPLE_DATA, "alice")
        rows = top_pr_rows(engineer)

        self.assertEqual("#123", rows[0]["PR"])
        self.assertEqual("https://github.com/PostHog/posthog/pull/123", rows[0]["URL"])

    def test_area_rows_sorted_by_impact(self):
        engineer = get_engineer(SAMPLE_DATA, "alice")
        rows = area_rows(engineer)

        self.assertEqual(["frontend", "backend"], [row["Area"] for row in rows])

    def test_summary_reads_source_metadata(self):
        summary = build_summary(SAMPLE_DATA)

        self.assertEqual("PostHog/posthog", summary["repo"])
        self.assertEqual("2026-02-10 to 2026-05-10", summary["window"])
        self.assertEqual(2, summary["engineers"])
        self.assertEqual(2, summary["scoredPRs"])


if __name__ == "__main__":
    unittest.main()
