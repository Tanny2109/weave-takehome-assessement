from __future__ import annotations

import json
from pathlib import Path
from typing import Any


COMPONENT_LABELS = {
    "shipped": "Shipped PR impact",
    "riskComplexity": "Risk / complexity",
    "reliability": "Reliability",
    "deliveryDiscipline": "Delivery discipline",
}

COMPONENT_ORDER = ["shipped", "riskComplexity", "reliability", "deliveryDiscipline"]
DEFAULT_WEIGHTS = {
    "shipped": 50,
    "riskComplexity": 25,
    "reliability": 15,
    "deliveryDiscipline": 10,
}


def load_dashboard_data(path: str | Path = "data/impact_scores.json") -> dict[str, Any]:
    with Path(path).open() as f:
        return json.load(f)


def get_engineer(data: dict[str, Any], login: str) -> dict[str, Any]:
    for engineer in data.get("engineers") or []:
        if engineer.get("login") == login:
            return engineer
    raise KeyError(f"Unknown engineer: {login}")


def leaderboard_rows(data: dict[str, Any], limit: int | None = None) -> list[dict[str, Any]]:
    engineers = data.get("engineers") or []
    if limit is not None:
        engineers = engineers[:limit]

    rows = []
    for index, engineer in enumerate(engineers, start=1):
        components = engineer.get("components") or {}
        rows.append(
            {
                "Rank": index,
                "Engineer": engineer.get("login"),
                "Score": engineer.get("weightedScore"),
                "PRs": engineer.get("prsAuthored"),
                "Shipped": (components.get("shipped") or {}).get("score", 0),
                "Risk / complexity": (components.get("riskComplexity") or {}).get("score", 0),
                "Reliability": (components.get("reliability") or {}).get("score", 0),
                "Delivery": (components.get("deliveryDiscipline") or {}).get("score", 0),
            }
        )
    return rows


def component_breakdown(engineer: dict[str, Any]) -> list[dict[str, Any]]:
    components = engineer.get("components") or {}
    weights = engineer.get("weights") or DEFAULT_WEIGHTS
    return [
        {
            "Component": COMPONENT_LABELS[key],
            "Score": (components.get(key) or {}).get("score", 0),
            "Weight": weights.get(key, 0),
            "Weighted points": (components.get(key) or {}).get("weightedPoints", 0),
            "Raw contribution": (components.get(key) or {}).get("raw", 0),
        }
        for key in COMPONENT_ORDER
    ]


def top_pr_rows(engineer: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for pr in engineer.get("topPRs") or []:
        rows.append(
            {
                "PR": f"#{pr.get('number')}",
                "Title": pr.get("title"),
                "Area": pr.get("area"),
                "Raw score": pr.get("rawScore"),
                "URL": pr.get("url"),
            }
        )
    return rows


def area_rows(engineer: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"Area": area, "Raw impact": value}
        for area, value in sorted((engineer.get("areas") or {}).items(), key=lambda item: item[1], reverse=True)
    ]


def build_summary(data: dict[str, Any]) -> dict[str, Any]:
    source = (data.get("metadata") or {}).get("sourceMetadata") or {}
    window_start = source.get("windowStart", "unknown")
    window_end = source.get("windowEnd", "unknown")
    return {
        "repo": source.get("repo", "unknown"),
        "window": f"{window_start} to {window_end}",
        "complete": source.get("complete"),
        "engineers": len(data.get("engineers") or []),
        "scoredPRs": len(data.get("scoredPRs") or []),
    }
