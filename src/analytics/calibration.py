"""Offline calibration tool to sweep similarity thresholds and n-gram ranges."""

from __future__ import annotations

import argparse
import json
import time
from typing import Any, Sequence

import numpy as np
import pymongo

from config.settings import settings
from src.analytics.text_preprocessor import IndonesianTextPreprocessor
from src.analytics.topic_clusterer import TopicClusterer, _extract_article_key
from src.database.mongo_client import get_database


def _compute_cluster_quality_metrics(
    clusterer: TopicClusterer,
    unassigned_batch: Sequence[dict[str, Any]],
    assignments: dict[str, str],
    new_topics: Sequence[dict[str, Any]],
) -> tuple[float, float]:
    """Compute mean intra-cluster cosine cohesion and max inter-topic centroid similarity."""
    if not new_topics:
        return 0.0, 0.0

    by_key = {_extract_article_key(a): a for a in unassigned_batch}
    members_by_topic: dict[str, list[dict[str, Any]]] = {}
    for key, tid in assignments.items():
        if key in by_key:
            members_by_topic.setdefault(tid, []).append(by_key[key])

    cohesions: list[float] = []
    for topic in new_topics:
        members = members_by_topic.get(topic["topic_id"], [])
        if len(members) < 2:
            continue
        t_texts: list[str] = []
        b_texts: list[str] = []
        for art in members:
            t_txt, b_txt, _, _ = clusterer.preprocessor.preprocess_article_parts(
                art.get("title"), art.get("clean_text")
            )
            t_texts.append(t_txt)
            b_texts.append(b_txt)
        mat = clusterer.vectorizer.transform_weighted_batch_sparse(
            t_texts, b_texts, title_weight=clusterer.title_weight
        )
        sim = (mat @ mat.T).toarray()
        m = len(members)
        cohesions.append(float((sim.sum() - m) / (m * (m - 1))))

    avg_cohesion = round(float(np.mean(cohesions)), 4) if cohesions else 0.0

    max_inter_sim = 0.0
    if len(new_topics) >= 2:
        c_mat = np.vstack(
            [np.asarray(t["centroid_vector"], dtype=np.float64) for t in new_topics]
        )
        csim = c_mat @ c_mat.T
        np.fill_diagonal(csim, -1.0)
        max_inter_sim = round(float(np.max(csim)), 4)

    return avg_cohesion, max_inter_sim


def evaluate_thresholds(
    articles: Sequence[dict[str, Any]],
    thresholds: Sequence[float] = (0.25, 0.30, 0.32, 0.35, 0.40, 0.50, 0.60),
    ngram_ranges: Sequence[tuple[int, int]] = ((1, 1), (1, 2)),
    min_cluster_size: int = 2,
) -> list[dict[str, Any]]:
    """Run isolated clustering evaluations across thresholds and n-gram configurations."""
    # Reset topic_id on shallow copies and share one stem-cached preprocessor across grid.
    unassigned_batch = [{**article, "topic_id": None} for article in articles]
    shared_preprocessor = IndonesianTextPreprocessor(use_stemming=settings.NLP_USE_STEMMING)
    total = len(unassigned_batch)
    reports: list[dict[str, Any]] = []

    for ngram_range in ngram_ranges:
        ngram_max = int(ngram_range[1])
        for threshold in thresholds:
            clusterer = TopicClusterer(
                similarity_threshold=float(threshold),
                min_cluster_size=min_cluster_size,
                ngram_max=ngram_max,
                preprocessor=shared_preprocessor,
            )
            res = clusterer.cluster_articles(unassigned_batch, active_topics=[])
            num_topics = len(res.new_topics)
            assigned = len(res.article_topic_assignments)
            singletons = len(res.unmatched_article_keys)
            assigned_ratio = round(assigned / total, 4) if total > 0 else 0.0
            avg_cluster_size = (
                round(assigned / num_topics, 2) if num_topics > 0 else 0.0
            )
            avg_cohesion, max_inter_sim = _compute_cluster_quality_metrics(
                clusterer,
                unassigned_batch,
                res.article_topic_assignments,
                res.new_topics,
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
                    "avg_cohesion": avg_cohesion,
                    "max_inter_sim": max_inter_sim,
                    "vocab_size": len(clusterer.vectorizer.terms),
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
    t0 = time.perf_counter()
    reports = evaluate_thresholds(articles)
    elapsed = time.perf_counter() - t0

    header = (
        f"{'n-gram':<8} | {'thr':>5} | {'voc':>5} | {'topics':>6} | "
        f"{'assigned':>8} | {'single':>6} | {'ratio':>6} | {'avg_sz':>6} | "
        f"{'coh':>5} | {'inter':>5} | sample_labels"
    )
    print(header)
    print("-" * len(header))
    for r in reports:
        labels_str = ", ".join(r["sample_labels"])
        print(
            f"{str(r['ngram_range']):<8} | {r['threshold']:>5.2f} | {r['vocab_size']:>5} | "
            f"{r['num_topics']:>6} | {r['assigned_articles']:>8} | {r['singleton_articles']:>6} | "
            f"{r['assigned_ratio']:>6.2%} | {r['avg_cluster_size']:>6.2f} | "
            f"{r['avg_cohesion']:>5.3f} | {r['max_inter_sim']:>5.3f} | {labels_str}"
        )
    print(f"\nCompleted {len(reports)} grid evaluations on {len(articles)} articles in {elapsed:.2f}s.")


if __name__ == "__main__":
    main()
