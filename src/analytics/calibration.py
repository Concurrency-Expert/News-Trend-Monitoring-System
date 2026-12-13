"""Offline calibration tool to sweep similarity thresholds and n-gram ranges."""

from __future__ import annotations

import argparse
import json
from typing import Any, Sequence

import pymongo

from src.analytics.topic_clusterer import TopicClusterer
from src.database.mongo_client import get_database


def evaluate_thresholds(
    articles: Sequence[dict[str, Any]],
    thresholds: Sequence[float] = (0.25, 0.30, 0.35, 0.40, 0.50, 0.60),
    ngram_ranges: Sequence[tuple[int, int]] = ((1, 1), (1, 2)),
    min_cluster_size: int = 2,
) -> list[dict[str, Any]]:
    """Run isolated clustering evaluations across thresholds and n-gram configurations."""
    # Reset topic_id on shallow copies so calibration evaluates every provided article.
    unassigned_batch = [{**article, "topic_id": None} for article in articles]
    total = len(unassigned_batch)
    reports: list[dict[str, Any]] = []

    for ngram_range in ngram_ranges:
        ngram_max = int(ngram_range[1])
        for threshold in thresholds:
            clusterer = TopicClusterer(
                similarity_threshold=float(threshold),
                min_cluster_size=min_cluster_size,
                ngram_max=ngram_max,
            )
            res = clusterer.cluster_articles(unassigned_batch, active_topics=[])
            num_topics = len(res.new_topics)
            assigned = len(res.article_topic_assignments)
            singletons = len(res.unmatched_article_keys)
            assigned_ratio = round(assigned / total, 4) if total > 0 else 0.0
            avg_cluster_size = (
                round(assigned / num_topics, 2) if num_topics > 0 else 0.0
            )
            reports.append(
                {
                    "threshold": float(threshold),
                    "ngram_range": tuple(ngram_range),
                    "total_articles": total,
                    "num_topics": num_topics,
                    "assigned_articles": assigned,
                    "singleton_articles": singletons,
                    "assigned_ratio": assigned_ratio,
                    "avg_cluster_size": avg_cluster_size,
                    "sample_labels": [t["label"] for t in res.new_topics[:5]],
                }
            )
    return reports


def _load_articles_from_json(path: str) -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError("JSON snapshot must contain a top-level array of articles.")
    return data


def _load_articles_from_mongo(limit: int) -> list[dict[str, Any]]:
    db = get_database()
    return list(
        db["articles"]
        .find({}, {"_id": 0})
        .sort("published_at", pymongo.DESCENDING)
        .limit(max(1, limit))
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Evaluate NLP similarity thresholds and n-gram settings on scraped news."
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--json", type=str, help="Path to JSON file of article dicts.")
    source_group.add_argument(
        "--mongo",
        action="store_true",
        help="Load recent articles directly from MongoDB.",
    )
    parser.add_argument("--limit", type=int, default=200, help="Max articles from MongoDB.")
    args = parser.parse_args()

    articles = (
        _load_articles_from_json(args.json)
        if args.json
        else _load_articles_from_mongo(args.limit)
    )
    reports = evaluate_thresholds(articles)

    header = (
        f"{'n-gram':<8} | {'thr':>5} | {'topics':>6} | "
        f"{'assigned':>8} | {'single':>6} | {'ratio':>6} | {'avg_sz':>6} | sample_labels"
    )
    print(header)
    print("-" * len(header))
    for r in reports:
        labels_str = ", ".join(r["sample_labels"])
        print(
            f"{str(r['ngram_range']):<8} | {r['threshold']:>5.2f} | {r['num_topics']:>6} | "
            f"{r['assigned_articles']:>8} | {r['singleton_articles']:>6} | "
            f"{r['assigned_ratio']:>6.2%} | {r['avg_cluster_size']:>6.2f} | {labels_str}"
        )


if __name__ == "__main__":
    main()
