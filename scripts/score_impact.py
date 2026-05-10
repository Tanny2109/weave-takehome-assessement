#!/usr/bin/env python3
"""Score engineering impact from the minimal PR metadata dataset."""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any


WEIGHTS = {
    "shipped": 50,
    "riskComplexity": 25,
    "reliability": 15,
    "deliveryDiscipline": 10,
}
COMPONENT_CONTRAST_EXPONENT = 1.15


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="data/prs_raw.json")
    parser.add_argument("--output", default="data/impact_scores.json")
    parser.add_argument("--top", type=int, default=20)
    return parser.parse_args()


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def lower_join(values: list[str]) -> str:
    return " ".join(values).lower()


def file_paths(pr: dict[str, Any]) -> list[str]:
    return [item["path"] for item in pr.get("files") or [] if item.get("path")]


def primary_area(paths: list[str]) -> str:
    joined = "\n".join(paths)
    if "products/" in joined:
        return "product"
    if "frontend/" in joined or any(path.endswith((".tsx", ".jsx", ".css", ".scss")) for path in paths):
        return "frontend"
    if "plugin-server/" in joined or "ingestion" in joined or "kafka" in joined:
        return "ingestion"
    if "hogql" in joined or "queries/" in joined or "query" in joined:
        return "querying"
    if "migrations/" in joined:
        return "migrations"
    if ".github/" in joined or "docker" in joined.lower() or "helm/" in joined:
        return "infra"
    if all(("test" in path.lower() or "spec" in path.lower()) for path in paths) and paths:
        return "tests"
    if all((path.endswith(".md") or "/docs/" in path) for path in paths) and paths:
        return "docs"
    return "backend"


def surface_weight(pr: dict[str, Any], paths: list[str]) -> float:
    title = (pr.get("title") or "").lower()
    labels = lower_join(pr.get("labels") or [])
    joined = "\n".join(paths).lower()
    text = f"{title} {labels} {joined}"

    weight = 1.0
    if any(token in text for token in ["security", "auth", "permission", "privacy"]):
        weight = max(weight, 1.75)
    if any(token in text for token in ["billing", "revenue", "license"]):
        weight = max(weight, 1.55)
    if any(token in text for token in ["migration", "schema", "clickhouse", "postgres"]):
        weight = max(weight, 1.5)
    if any(token in text for token in ["ingestion", "kafka", "plugin-server", "capture", "events"]):
        weight = max(weight, 1.45)
    if any(token in text for token in ["hogql", "query", "insight", "analytics"]):
        weight = max(weight, 1.35)
    if any(token in text for token in ["perf", "performance", "latency", "speed", "optimi"]):
        weight = max(weight, 1.35)
    if any(token in text for token in ["bug", "fix", "regression", "incident"]):
        weight = max(weight, 1.25)
    if paths and all((path.endswith(".md") or "/docs/" in path) for path in paths):
        weight *= 0.45
    if paths and all(("test" in path.lower() or "spec" in path.lower()) for path in paths):
        weight *= 0.65
    return weight


def delivery_multiplier(pr: dict[str, Any]) -> float:
    created = parse_dt(pr.get("createdAt"))
    merged = parse_dt(pr.get("mergedAt"))
    if not created or not merged:
        return 1.0
    hours = max(0.1, (merged - created).total_seconds() / 3600)
    if hours <= 24:
        return 1.08
    if hours <= 72:
        return 1.04
    if hours <= 168:
        return 1.0
    if hours <= 336:
        return 0.95
    return 0.88


def quality_multiplier(pr: dict[str, Any], paths: list[str]) -> float:
    touched_tests = any("test" in path.lower() or "spec" in path.lower() for path in paths)
    total_changes = (pr.get("additions") or 0) + (pr.get("deletions") or 0)
    changed_files = pr.get("changedFiles") or 0
    multiplier = 1.0
    if touched_tests:
        multiplier += 0.06
    if total_changes > 1500 and not touched_tests:
        multiplier -= 0.08
    if changed_files > 35 and not touched_tests:
        multiplier -= 0.06
    return max(0.8, multiplier)


def review_counts(pr: dict[str, Any]) -> dict[str, int]:
    counts = {"APPROVED": 0, "CHANGES_REQUESTED": 0}
    author = (pr.get("author") or {}).get("login")
    for review in pr.get("latestOpinionatedReviews") or []:
        reviewer = (review.get("author") or {}).get("login")
        if not reviewer or reviewer == author:
            continue
        state = review.get("state")
        if state in counts:
            counts[state] += 1
    return counts


def delivery_factor(pr: dict[str, Any]) -> float:
    created = parse_dt(pr.get("createdAt"))
    merged = parse_dt(pr.get("mergedAt"))
    if not created or not merged:
        return 0.8

    hours = max(0.1, (merged - created).total_seconds() / 3600)
    if hours <= 24:
        return 1.1
    if hours <= 72:
        return 1.0
    if hours <= 168:
        return 0.86
    if hours <= 336:
        return 0.68
    return 0.48


def size_discipline_factor(pr: dict[str, Any]) -> float:
    total_changes = (pr.get("additions") or 0) + (pr.get("deletions") or 0)
    changed_files = pr.get("changedFiles") or 0
    factor = 1.0

    if 2 <= changed_files <= 20 and 25 <= total_changes <= 1200:
        factor += 0.08
    if changed_files > 35:
        factor -= 0.12
    if total_changes > 2500:
        factor -= 0.12
    if changed_files == 1 and total_changes < 30:
        factor -= 0.08

    return max(0.55, factor)


def pr_component_values(pr: dict[str, Any]) -> tuple[dict[str, float], dict[str, Any]]:
    paths = file_paths(pr)
    total_changes = (pr.get("additions") or 0) + (pr.get("deletions") or 0)
    changed_files = pr.get("changedFiles") or 0
    commit_count = (pr.get("commits") or {}).get("totalCount") or 0
    surface = surface_weight(pr, paths)
    reviews = review_counts(pr)
    touched_tests = any("test" in path.lower() or "spec" in path.lower() for path in paths)

    # Shipped work is intentionally mostly PR-shaped, not line-shaped. File breadth
    # adds a little signal, but huge diffs are primarily reflected in risk.
    shipped = min(7.0, surface * (1.0 + 0.12 * math.log1p(changed_files)))

    risk_complexity = min(
        14.0,
        surface
        * (
            0.75 * math.log1p(changed_files)
            + 0.33 * math.log1p(total_changes)
            + 0.18 * math.log1p(commit_count)
        ),
    )

    reliability_factor = 0.86
    if touched_tests:
        reliability_factor += 0.18
    reliability_factor += min(0.18, 0.06 * reviews["APPROVED"])
    reliability_factor += min(0.12, 0.08 * reviews["CHANGES_REQUESTED"])
    if total_changes > 1500 and not touched_tests:
        reliability_factor -= 0.16
    if changed_files > 35 and not touched_tests:
        reliability_factor -= 0.10
    reliability = shipped * max(0.5, min(1.28, reliability_factor))

    delivery = shipped * delivery_factor(pr) * size_discipline_factor(pr)

    values = {
        "shipped": shipped,
        "riskComplexity": risk_complexity,
        "reliability": reliability,
        "deliveryDiscipline": delivery,
    }
    factors = {
        "area": primary_area(paths),
        "surfaceWeight": round(surface, 3),
        "totalChanges": total_changes,
        "changedFiles": changed_files,
        "commitCount": commit_count,
        "touchedTests": touched_tests,
        "reviewCounts": reviews,
        "deliveryFactor": round(delivery_factor(pr), 3),
        "sizeDisciplineFactor": round(size_discipline_factor(pr), 3),
    }
    return values, factors


def pr_score(pr: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    values, factors = pr_component_values(pr)
    weighted_raw = sum(values[key] * WEIGHTS[key] / 100 for key in WEIGHTS)
    factors["componentsRaw"] = {key: round(value, 3) for key, value in values.items()}
    return weighted_raw, factors


def log_scale(value: float, max_value: float, exponent: float = 1.0) -> float:
    if value <= 0 or max_value <= 0:
        return 0.0
    normalized = math.log1p(value) / math.log1p(max_value)
    normalized = max(0.0, min(1.0, normalized))
    return 100.0 * (normalized**exponent)


def score_engineers(dataset: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    engineers: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "login": None,
            "rawComponents": defaultdict(float),
            "prsAuthored": 0,
            "areas": defaultdict(float),
            "topPRs": [],
        }
    )
    scored_prs: list[dict[str, Any]] = []

    for pr in dataset.get("prs") or []:
        author = (pr.get("author") or {}).get("login")
        if not author:
            continue

        component_values, factors = pr_component_values(pr)
        raw_weighted_pr_score = sum(component_values[key] * WEIGHTS[key] / 100 for key in WEIGHTS)
        eng = engineers[author]
        eng["login"] = author
        eng["prsAuthored"] += 1
        for key, value in component_values.items():
            eng["rawComponents"][key] += value
        eng["areas"][factors["area"]] += raw_weighted_pr_score
        eng["topPRs"].append(
            {
                "number": pr.get("number"),
                "title": pr.get("title"),
                "url": pr.get("url"),
                "rawScore": round(raw_weighted_pr_score, 2),
                "area": factors["area"],
                "componentsRaw": {key: round(value, 3) for key, value in component_values.items()},
            }
        )

        scored_prs.append(
            {
                "number": pr.get("number"),
                "title": pr.get("title"),
                "author": author,
                "url": pr.get("url"),
                "rawScore": round(raw_weighted_pr_score, 2),
                "componentsRaw": {key: round(value, 3) for key, value in component_values.items()},
                "factors": factors,
            }
        )

    component_max = {
        key: max((eng["rawComponents"][key] for eng in engineers.values()), default=0.0)
        for key in WEIGHTS
    }

    rows = []
    for login, eng in engineers.items():
        component_scores = {
            key: log_scale(eng["rawComponents"][key], component_max[key], COMPONENT_CONTRAST_EXPONENT)
            for key in WEIGHTS
        }
        weighted_pre_scale = sum(component_scores[key] * WEIGHTS[key] / 100 for key in WEIGHTS)
        rows.append(
            {
                "login": login,
                "weightedPreScale": weighted_pre_scale,
                "rawComponents": {
                    key: round(eng["rawComponents"][key], 3)
                    for key in WEIGHTS
                },
                "components": {
                    key: {
                        "score": round(component_scores[key], 2),
                        "weightedPoints": round(component_scores[key] * WEIGHTS[key] / 100, 2),
                        "raw": round(eng["rawComponents"][key], 3),
                    }
                    for key in WEIGHTS
                },
                "weights": WEIGHTS.copy(),
                "prsAuthored": eng["prsAuthored"],
                "areas": {key: round(value, 2) for key, value in sorted(eng["areas"].items())},
                "topPRs": sorted(eng["topPRs"], key=lambda item: item["rawScore"], reverse=True)[:5],
            }
        )

    max_pre_scale = max((row["weightedPreScale"] for row in rows), default=0.0)
    for row in rows:
        weighted_score = 0.0
        if max_pre_scale > 0:
            weighted_score = 100.0 * row["weightedPreScale"] / max_pre_scale
        row["weightedScore"] = round(weighted_score, 2)
        row["impact"] = row["weightedScore"]
        row["weightedPreScale"] = round(row["weightedPreScale"], 3)

    rows.sort(key=lambda item: item["weightedScore"], reverse=True)
    return rows, sorted(scored_prs, key=lambda item: item["rawScore"], reverse=True)


def main() -> int:
    args = parse_args()
    with Path(args.input).open() as f:
        dataset = json.load(f)

    rows, scored_prs = score_engineers(dataset)
    payload = {
        "metadata": {
            "input": args.input,
            "sourceMetadata": dataset.get("metadata"),
            "scoreScale": "0-100, weighted sum of log-scaled component scores; highest engineer anchored to 100",
            "weights": WEIGHTS,
            "scoringNotes": [
                "Final weightedScore is normalized to 100 for the highest engineer and keeps decimal precision.",
                "Weights: shipped PRs 50%, risk/complexity 25%, reliability 15%, delivery discipline 10%.",
                "Shipped work is PR-shaped and criticality-weighted; it is not a LOC or commit-count ranking.",
                "Risk/complexity uses log-scaled changed files, total changed lines, commits, and critical surface.",
                "Reliability uses tests touched, latest opinionated review metadata, and penalties for large untested PRs.",
                "Delivery discipline uses time-to-merge plus size discipline. No review bodies or comment bodies are used.",
            ],
        },
        "engineers": rows,
        "topEngineers": rows[: args.top],
        "scoredPRs": scored_prs,
    }

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w") as f:
        json.dump(payload, f, indent=2)

    print(f"Wrote {len(rows)} engineer scores to {output_path}")
    for idx, row in enumerate(rows[:5], start=1):
        print(
            f"{idx}. {row['login']}: weightedScore={row['weightedScore']} "
            f"shipped={row['components']['shipped']['score']} "
            f"risk={row['components']['riskComplexity']['score']} "
            f"reliability={row['components']['reliability']['score']} "
            f"delivery={row['components']['deliveryDiscipline']['score']} "
            f"prs={row['prsAuthored']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
