#!/usr/bin/env python3
"""Fetch merged PostHog PR metadata with per-day GitHub GraphQL caches."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any


DEFAULT_REPO = "PostHog/posthog"
SCHEMA_VERSION = 2
MERGE_QUEUE_LOGINS = {
    "github-actions",
    "github-actions[bot]",
    "github-merge-queue[bot]",
    "posthog",
    "posthog-bot",
    "posthogbot",
    "dependabot[bot]",
    "renovate[bot]",
}


def graphql_query(include_files: bool, include_reviews: bool) -> str:
    files_block = ""
    if include_files:
        files_block = """
            files(first: 50) {
              totalCount
              nodes {
                path
              }
            }
        """

    reviews_block = ""
    if include_reviews:
        reviews_block = """
            latestOpinionatedReviews(first: 20, writersOnly: true) {
              totalCount
              nodes {
                state
                submittedAt
                author {
                  __typename
                  login
                }
              }
            }
        """

    return f"""
query($q: String!, $cursor: String) {{
  rateLimit {{
    cost
    remaining
    resetAt
  }}
  search(query: $q, type: ISSUE, first: 100, after: $cursor) {{
    issueCount
    pageInfo {{
      hasNextPage
      endCursor
    }}
    nodes {{
      ... on PullRequest {{
        number
        title
        url
        mergedAt
        createdAt
        additions
        deletions
        changedFiles
        author {{
          __typename
          login
        }}
        labels(first: 20) {{
          nodes {{
            name
          }}
        }}
        {files_block}
        commits(first: 1) {{
          totalCount
        }}
        {reviews_block}
      }}
    }}
  }}
}}
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--end-date", default=date.today().isoformat())
    parser.add_argument("--output", default="data/prs_raw.json")
    parser.add_argument("--cache-dir", default="data/cache")
    parser.add_argument("--max-minutes", type=float, default=20.0)
    parser.add_argument("--no-review-metadata", action="store_true")
    parser.add_argument("--no-files", action="store_true")
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def day_range(end_date: date, days: int) -> list[date]:
    start = end_date - timedelta(days=days - 1)
    return [start + timedelta(days=i) for i in range(days)]


def cache_path(cache_dir: Path, repo: str, day: date, include_files: bool, include_reviews: bool) -> Path:
    repo_slug = repo.replace("/", "__")
    profile = f"files{int(include_files)}_reviews{int(include_reviews)}"
    return cache_dir / f"{repo_slug}_{day.isoformat()}_{profile}_v{SCHEMA_VERSION}.json"


def is_filtered_author(author: dict[str, Any] | None) -> bool:
    if not author:
        return True
    login = str(author.get("login") or "").lower()
    typename = author.get("__typename")
    return (
        typename == "Bot"
        or login in MERGE_QUEUE_LOGINS
        or login.endswith("[bot]")
        or "merge-queue" in login
    )


def normalize_pr(pr: dict[str, Any], include_files: bool, include_reviews: bool) -> dict[str, Any] | None:
    author = pr.get("author")
    if is_filtered_author(author):
        return None

    labels = [
        node["name"]
        for node in (pr.get("labels") or {}).get("nodes") or []
        if node and node.get("name")
    ]

    files = []
    if include_files:
        for node in (pr.get("files") or {}).get("nodes") or []:
            if node and node.get("path"):
                files.append({"path": node["path"]})

    normalized: dict[str, Any] = {
        "number": pr.get("number"),
        "title": pr.get("title"),
        "url": pr.get("url"),
        "author": {
            "__typename": author.get("__typename"),
            "login": author.get("login"),
        },
        "mergedAt": pr.get("mergedAt"),
        "createdAt": pr.get("createdAt"),
        "additions": pr.get("additions") or 0,
        "deletions": pr.get("deletions") or 0,
        "changedFiles": pr.get("changedFiles") or 0,
        "labels": labels,
        "files": files,
        "filesFetched": include_files,
        "commits": {
            "totalCount": (pr.get("commits") or {}).get("totalCount") or 0,
        },
    }

    if include_reviews:
        reviews = []
        for node in (pr.get("latestOpinionatedReviews") or {}).get("nodes") or []:
            reviewer = node.get("author") or {}
            if is_filtered_author(reviewer):
                continue
            if reviewer.get("login") == author.get("login"):
                continue
            reviews.append(
                {
                    "state": node.get("state"),
                    "submittedAt": node.get("submittedAt"),
                    "author": {
                        "__typename": reviewer.get("__typename"),
                        "login": reviewer.get("login"),
                    },
                }
            )
        normalized["latestOpinionatedReviews"] = reviews
        normalized["reviewMetadataFetched"] = True
    else:
        normalized["reviewMetadataFetched"] = False

    return normalized


def is_transient_error(message: str) -> bool:
    lowered = message.lower()
    return any(
        marker in lowered
        for marker in [
            "http 502",
            "http 503",
            "http 504",
            "bad gateway",
            "gateway timeout",
            "connection reset",
            "connection refused",
            "i/o timeout",
            "tls handshake timeout",
            "temporarily unavailable",
        ]
    )


def run_graphql(query: str, search_query: str, cursor: str | None) -> dict[str, Any]:
    cmd = [
        "gh",
        "api",
        "graphql",
        "--hostname",
        "github.com",
        "-f",
        f"query={query}",
        "-F",
        f"q={search_query}",
    ]
    if cursor:
        cmd.extend(["-F", f"cursor={cursor}"])

    last_error = ""
    for attempt in range(1, 5):
        started = time.monotonic()
        result = subprocess.run(cmd, text=True, capture_output=True, check=False, timeout=90)
        elapsed = time.monotonic() - started
        if result.returncode == 0:
            payload = json.loads(result.stdout)
            if payload.get("errors"):
                message = json.dumps(payload["errors"], indent=2)
                if is_transient_error(message) and attempt < 4:
                    last_error = message
                    time.sleep(2**attempt)
                    continue
                raise RuntimeError(message)
            payload["_elapsedSeconds"] = elapsed
            return payload

        last_error = result.stderr.strip() or result.stdout.strip()
        if not is_transient_error(last_error) or attempt == 4:
            raise RuntimeError(last_error)
        time.sleep(2**attempt)

    raise RuntimeError(last_error)


def fetch_day(
    repo: str,
    day: date,
    cache_file: Path,
    deadline: float,
    include_files: bool,
    include_reviews: bool,
    force: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if cache_file.exists() and not force:
        with cache_file.open() as f:
            cached = json.load(f)
        return cached["prs"], {
            "source": "cache",
            "apiPages": cached.get("apiPages", 0),
            "issueCount": cached.get("issueCount", len(cached["prs"])),
            "rateLimit": cached.get("rateLimit"),
            "elapsedSeconds": 0.0,
        }

    search_query = f"repo:{repo} is:pr is:merged merged:{day.isoformat()}..{day.isoformat()}"
    query = graphql_query(include_files=include_files, include_reviews=include_reviews)

    prs: list[dict[str, Any]] = []
    cursor: str | None = None
    api_pages = 0
    issue_count = 0
    rate_limit: dict[str, Any] | None = None
    elapsed_total = 0.0

    while True:
        if time.monotonic() + 20 > deadline:
            raise TimeoutError("Deadline too close to start another GitHub request")

        payload = run_graphql(query, search_query, cursor)
        elapsed_total += payload["_elapsedSeconds"]
        data = payload["data"]
        rate_limit = data.get("rateLimit")
        search = data["search"]
        issue_count = search.get("issueCount") or issue_count
        api_pages += 1

        for node in search.get("nodes") or []:
            if not node:
                continue
            normalized = normalize_pr(node, include_files=include_files, include_reviews=include_reviews)
            if normalized:
                prs.append(normalized)

        page_info = search.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")

        if rate_limit and int(rate_limit.get("remaining") or 0) < 50:
            reset_at = datetime.fromisoformat(rate_limit["resetAt"].replace("Z", "+00:00"))
            sleep_for = max(0.0, (reset_at - datetime.now(UTC)).total_seconds() + 5)
            if time.monotonic() + sleep_for > deadline:
                raise TimeoutError("Rate limit reset would exceed deadline")
            time.sleep(sleep_for)

    cache_payload = {
        "schemaVersion": SCHEMA_VERSION,
        "repo": repo,
        "day": day.isoformat(),
        "fetchedAt": utc_now(),
        "includeFiles": include_files,
        "includeReviews": include_reviews,
        "apiPages": api_pages,
        "issueCount": issue_count,
        "rateLimit": rate_limit,
        "prs": prs,
    }
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = cache_file.with_suffix(cache_file.suffix + ".tmp")
    with tmp_file.open("w") as f:
        json.dump(cache_payload, f, indent=2)
    os.replace(tmp_file, cache_file)

    return prs, {
        "source": "api",
        "apiPages": api_pages,
        "issueCount": issue_count,
        "rateLimit": rate_limit,
        "elapsedSeconds": elapsed_total,
    }


def progress_bar(current: int, total: int, width: int = 24) -> str:
    filled = math.floor(width * current / max(total, 1))
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def write_output(
    output_path: Path,
    repo: str,
    days: list[date],
    prs: list[dict[str, Any]],
    day_stats: list[dict[str, Any]],
    include_files: bool,
    include_reviews: bool,
    complete: bool,
) -> None:
    prs_sorted = sorted(prs, key=lambda item: item.get("mergedAt") or "", reverse=True)
    payload = {
        "metadata": {
            "schemaVersion": SCHEMA_VERSION,
            "repo": repo,
            "windowStart": days[0].isoformat(),
            "windowEnd": days[-1].isoformat(),
            "generatedAt": utc_now(),
            "complete": complete,
            "botFiltering": {
                "authorTypename": "Bot",
                "mergeQueueLogins": sorted(MERGE_QUEUE_LOGINS),
                "alsoFilters": ["login ending with [bot]", "login containing merge-queue"],
            },
            "fieldsCollected": [
                "number",
                "title",
                "url",
                "author.__typename",
                "author.login",
                "mergedAt",
                "createdAt",
                "additions",
                "deletions",
                "changedFiles",
                "labels[].name",
                "files[].path first 50" if include_files else "files omitted",
                "commits.totalCount",
                "latestOpinionatedReviews[].state/submittedAt/author.login"
                if include_reviews
                else "review metadata omitted",
            ],
        },
        "dayStats": day_stats,
        "prs": prs_sorted,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = output_path.with_suffix(output_path.suffix + ".tmp")
    with tmp_file.open("w") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_file, output_path)


def main() -> int:
    args = parse_args()
    end_date = date.fromisoformat(args.end_date)
    days = day_range(end_date=end_date, days=args.days)
    output_path = Path(args.output)
    cache_dir = Path(args.cache_dir)
    include_files = not args.no_files
    include_reviews = not args.no_review_metadata
    deadline = time.monotonic() + args.max_minutes * 60

    all_prs: list[dict[str, Any]] = []
    day_stats: list[dict[str, Any]] = []
    api_seconds = 0.0
    complete = True

    print(
        f"Fetching {args.repo} merged PRs for {days[0]}..{days[-1]} "
        f"(files={include_files}, review_metadata={include_reviews}, max={args.max_minutes:g}m)"
    )

    for idx, day in enumerate(days, start=1):
        cache_file = cache_path(cache_dir, args.repo, day, include_files, include_reviews)
        try:
            prs, stats = fetch_day(
                repo=args.repo,
                day=day,
                cache_file=cache_file,
                deadline=deadline,
                include_files=include_files,
                include_reviews=include_reviews,
                force=args.force,
            )
        except TimeoutError as exc:
            complete = False
            print(f"\nStopped at {day}: {exc}")
            break

        all_prs.extend(prs)
        api_seconds += stats["elapsedSeconds"]
        stat = {
            "day": day.isoformat(),
            "source": stats["source"],
            "issueCountBeforeFiltering": stats["issueCount"],
            "keptPrs": len(prs),
            "apiPages": stats["apiPages"],
            "elapsedSeconds": round(stats["elapsedSeconds"], 2),
            "rateLimit": stats["rateLimit"],
        }
        day_stats.append(stat)

        remaining = None
        if stats["rateLimit"]:
            remaining = stats["rateLimit"].get("remaining")
        print(
            "\r"
            f"{progress_bar(idx, len(days))} {idx:>3}/{len(days)} {day} "
            f"{stats['source']:<5} kept={len(prs):>3} total={len(all_prs):>4} "
            f"pages={stats['apiPages']} rate_remaining={remaining}",
            end="",
            flush=True,
        )

    print()
    write_output(
        output_path=output_path,
        repo=args.repo,
        days=days,
        prs=all_prs,
        day_stats=day_stats,
        include_files=include_files,
        include_reviews=include_reviews,
        complete=complete,
    )
    print(
        f"Wrote {len(all_prs)} filtered PRs to {output_path} "
        f"({len(day_stats)} days, api_seconds={api_seconds:.1f}, complete={complete})"
    )
    return 0 if complete else 2


if __name__ == "__main__":
    raise SystemExit(main())
