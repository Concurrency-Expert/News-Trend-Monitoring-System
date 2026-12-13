"""Incremental TF-IDF vectorization and cosine topic clustering for news articles."""

from __future__ import annotations

import copy
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

import numpy as np
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.preprocessing import normalize

from config.settings import settings
from src.analytics.text_preprocessor import IndonesianTextPreprocessor

_TOKEN_PATTERN = r"(?u)\b[a-zA-Z]{2,}\b"
_TOKEN_EXTRACT_RE = re.compile(r"\b[a-zA-Z]{2,}\b")


def _parse_utc_datetime(value: Any, fallback: datetime) -> datetime:
    """Normalize datetime or ISO-8601 string into timezone-aware UTC datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            return fallback
    return fallback


def _extract_article_key(article: dict[str, Any]) -> str:
    """Return unique article key preferring `url_hash` with `_id` fallback."""
    url_hash = article.get("url_hash")
    if isinstance(url_hash, str) and url_hash.strip():
        return url_hash.strip()
    raw_id = article.get("_id")
    if raw_id is not None and str(raw_id).strip():
        return str(raw_id).strip()
    raise ValueError("Article must define a non-empty 'url_hash' or '_id'.")


def _l2_normalize_vector(vec: np.ndarray) -> np.ndarray:
    """Return L2-normalized float64 1D vector, leaving zero vectors unchanged."""
    arr = np.asarray(vec, dtype=np.float64).ravel()
    norm = float(np.linalg.norm(arr))
    if norm <= 0.0 or not np.isfinite(norm):
        return np.zeros_like(arr, dtype=np.float64)
    return arr / norm


@dataclass
class ClusteringResult:
    """Output bundle produced by a single batch run of TopicClusterer."""

    article_topic_assignments: dict[str, str]
    updated_topics: list[dict[str, Any]]
    new_topics: list[dict[str, Any]]
    unmatched_article_keys: list[str]
    vocabulary_state: dict[str, Any]


class IncrementalTfidfVectorizer:
    """Append-only TF-IDF vectorizer preserving feature indices across batches."""

    def __init__(
        self,
        max_features: int = 5000,
        sublinear_tf: bool = True,
        ngram_range: tuple[int, int] = (1, 1),
        max_seen_keys: int = 50_000,
    ) -> None:
        if max_features < 1:
            raise ValueError("max_features must be >= 1")
        if len(ngram_range) != 2 or ngram_range[0] < 1 or ngram_range[1] < ngram_range[0]:
            raise ValueError("ngram_range must be a valid (min_n, max_n) tuple with 1 <= min_n <= max_n")
        if max_seen_keys < 1:
            raise ValueError("max_seen_keys must be >= 1")
        self.max_features = max_features
        self.sublinear_tf = sublinear_tf
        self.ngram_range = (int(ngram_range[0]), int(ngram_range[1]))
        self.max_seen_keys = int(max_seen_keys)
        self.terms: list[str] = []
        self.term_to_idx: dict[str, int] = {}
        self.doc_freqs: list[int] = []
        self.total_docs: int = 0
        self.seen_doc_keys: list[str] = []
        self._seen_doc_key_set: set[str] = set()

    def export_state(self) -> dict[str, Any]:
        """Serialize vocabulary and document-frequency statistics."""
        return {
            "terms": list(self.terms),
            "doc_freqs": list(self.doc_freqs),
            "total_docs": int(self.total_docs),
            "max_features": int(self.max_features),
            "sublinear_tf": bool(self.sublinear_tf),
            "ngram_range": [int(self.ngram_range[0]), int(self.ngram_range[1])],
            "seen_doc_keys": list(self.seen_doc_keys),
            "max_seen_keys": int(self.max_seen_keys),
        }

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> IncrementalTfidfVectorizer:
        """Restore vectorizer from a previously exported state dictionary."""
        terms = list(state.get("terms", []))
        doc_freqs = [int(df) for df in state.get("doc_freqs", [])]
        if len(terms) != len(doc_freqs):
            raise ValueError("Invalid vocabulary state: terms and doc_freqs lengths differ.")

        raw_ngram = state.get("ngram_range", (1, 1))
        ngram_tuple = (int(raw_ngram[0]), int(raw_ngram[1])) if len(raw_ngram) == 2 else (1, 1)
        max_seen_keys = int(state.get("max_seen_keys", 50_000))

        instance = cls(
            max_features=int(state.get("max_features", 5000)),
            sublinear_tf=bool(state.get("sublinear_tf", True)),
            ngram_range=ngram_tuple,
            max_seen_keys=max_seen_keys,
        )
        instance.terms = terms
        instance.term_to_idx = {term: idx for idx, term in enumerate(terms)}
        instance.doc_freqs = doc_freqs
        instance.total_docs = int(state.get("total_docs", 0))
        instance._register_seen_keys([str(k) for k in state.get("seen_doc_keys", []) if str(k).strip()])
        return instance

    def _register_seen_keys(self, keys: Sequence[str]) -> None:
        """Track seen document keys in FIFO order bounded by `max_seen_keys`."""
        for key in keys:
            if key not in self._seen_doc_key_set:
                self._seen_doc_key_set.add(key)
                self.seen_doc_keys.append(key)

        excess = len(self.seen_doc_keys) - self.max_seen_keys
        if excess > 0:
            for evicted in self.seen_doc_keys[:excess]:
                self._seen_doc_key_set.discard(evicted)
            self.seen_doc_keys = self.seen_doc_keys[excess:]

    def _extract_doc_terms(self, doc: str) -> list[str]:
        """Extract unigrams and optional n-grams matching `CountVectorizer` tokenization."""
        tokens = _TOKEN_EXTRACT_RE.findall(doc)
        if self.ngram_range == (1, 1):
            return tokens

        extracted: list[str] = []
        min_n, max_n = self.ngram_range
        num_tokens = len(tokens)
        for n in range(min_n, max_n + 1):
            if n > num_tokens:
                break
            if n == 1:
                extracted.extend(tokens)
            else:
                extracted.extend(" ".join(tokens[i : i + n]) for i in range(num_tokens - n + 1))
        return extracted

    def is_saturated(self, threshold_ratio: float = 0.95) -> bool:
        """Return True when vocabulary size reaches `threshold_ratio * max_features`."""
        if not 0.0 < threshold_ratio <= 1.0:
            raise ValueError("threshold_ratio must be in (0.0, 1.0]")
        return len(self.terms) >= max(1, int(self.max_features * threshold_ratio))

    def _expand_vocabulary(self, doc_token_sets: list[set[str]]) -> None:
        """Append new batch terms deterministically up to `max_features`."""
        remaining = self.max_features - len(self.terms)
        if remaining <= 0:
            return

        batch_df: Counter[str] = Counter()
        for token_set in doc_token_sets:
            for tok in token_set:
                if tok not in self.term_to_idx:
                    batch_df[tok] += 1

        if not batch_df:
            return

        if len(batch_df) <= remaining:
            new_terms = sorted(batch_df.keys())
        else:
            # Keep the most common batch terms when hitting max_features capacity.
            new_terms = sorted(batch_df.keys(), key=lambda t: (-batch_df[t], t))[:remaining]

        for term in new_terms:
            idx = len(self.terms)
            self.terms.append(term)
            self.term_to_idx[term] = idx
            self.doc_freqs.append(0)

    def transform_batch(self, processed_docs: Sequence[str]) -> np.ndarray:
        """Transform documents using existing vocabulary and IDF statistics without mutating state."""
        docs = [doc if isinstance(doc, str) else "" for doc in processed_docs]
        if not docs:
            return np.empty((0, len(self.terms)), dtype=np.float64)
        if not self.terms:
            return np.zeros((len(docs), 0), dtype=np.float64)

        cv = CountVectorizer(
            lowercase=False,
            token_pattern=_TOKEN_PATTERN,
            ngram_range=self.ngram_range,
            vocabulary=self.term_to_idx,
            dtype=np.float64,
        )
        tf_matrix = cv.transform(docs).toarray()

        if self.sublinear_tf:
            nonzero_mask = tf_matrix > 0.0
            tf_matrix[nonzero_mask] = 1.0 + np.log(tf_matrix[nonzero_mask])

        df_array = np.asarray(self.doc_freqs, dtype=np.float64)
        idf = np.log((1.0 + self.total_docs) / (1.0 + df_array)) + 1.0
        tfidf_matrix = tf_matrix * idf

        return normalize(tfidf_matrix, norm="l2", axis=1, copy=False)

    def fit_transform_batch(
        self,
        processed_docs: Sequence[str],
        doc_keys: Optional[Sequence[str]] = None,
    ) -> np.ndarray:
        """Update global DF/IDF statistics for unseen docs and return L2 TF-IDF vectors."""
        docs = [doc if isinstance(doc, str) else "" for doc in processed_docs]
        if not docs:
            return np.empty((0, len(self.terms)), dtype=np.float64)

        if doc_keys is not None:
            if len(doc_keys) != len(docs):
                raise ValueError("doc_keys length must match processed_docs length.")
            new_indices: list[int] = []
            batch_seen: set[str] = set()
            for idx, key in enumerate(doc_keys):
                if key not in self._seen_doc_key_set and key not in batch_seen:
                    batch_seen.add(key)
                    new_indices.append(idx)
            unseen_docs = [docs[i] for i in new_indices]
            unseen_keys = [doc_keys[i] for i in new_indices]
        else:
            unseen_docs = docs
            unseen_keys = []

        if unseen_docs:
            doc_token_sets = [set(self._extract_doc_terms(doc)) for doc in unseen_docs]
            self._expand_vocabulary(doc_token_sets)

            self.total_docs += len(unseen_docs)
            for token_set in doc_token_sets:
                for tok in token_set:
                    idx = self.term_to_idx.get(tok)
                    if idx is not None:
                        self.doc_freqs[idx] += 1

            if unseen_keys:
                self._register_seen_keys(unseen_keys)

        return self.transform_batch(docs)

    def rebuild(
        self,
        processed_docs: Sequence[str],
        doc_keys: Optional[Sequence[str]] = None,
    ) -> np.ndarray:
        """Reset vocabulary/IDF statistics and fit cleanly from a fresh active corpus."""
        self.terms = []
        self.term_to_idx = {}
        self.doc_freqs = []
        self.total_docs = 0
        self.seen_doc_keys = []
        self._seen_doc_key_set = set()
        return self.fit_transform_batch(processed_docs, doc_keys=doc_keys)

    def align_vector(self, vector: Sequence[float]) -> np.ndarray:
        """Zero-pad or trim a stored centroid vector to match current vocabulary width."""
        width = len(self.terms)
        if width == 0:
            return np.zeros(0, dtype=np.float64)

        arr = np.asarray(vector, dtype=np.float64).ravel()
        if arr.size == width:
            return _l2_normalize_vector(arr)
        if arr.size < width:
            padded = np.zeros(width, dtype=np.float64)
            padded[: arr.size] = arr
            return _l2_normalize_vector(padded)
        return _l2_normalize_vector(arr[:width])


class TopicClusterer:
    """Phase 2 NLP engine: preprocessing, centroid matching, discovery, auto-labeling."""

    def __init__(
        self,
        similarity_threshold: float = settings.NLP_SIMILARITY_THRESHOLD,
        min_cluster_size: int = settings.NLP_MIN_CLUSTER_SIZE,
        top_keywords: int = settings.NLP_TOP_KEYWORDS,
        label_keywords: int = settings.NLP_LABEL_KEYWORDS,
        max_features: int = settings.NLP_MAX_FEATURES,
        title_weight: int = settings.NLP_TITLE_WEIGHT,
        use_stemming: bool = settings.NLP_USE_STEMMING,
        ngram_max: int = settings.NLP_NGRAM_MAX,
        preprocessor: Optional[IndonesianTextPreprocessor] = None,
        vectorizer: Optional[IncrementalTfidfVectorizer] = None,
    ) -> None:
        if not 0.0 < similarity_threshold <= 1.0:
            raise ValueError("similarity_threshold must be in (0.0, 1.0]")
        if min_cluster_size < 2:
            raise ValueError("min_cluster_size must be >= 2")
        if top_keywords < 1 or label_keywords < 1:
            raise ValueError("top_keywords and label_keywords must be >= 1")
        if ngram_max < 1:
            raise ValueError("ngram_max must be >= 1")

        self.similarity_threshold = float(similarity_threshold)
        self.min_cluster_size = int(min_cluster_size)
        self.top_keywords = int(top_keywords)
        self.label_keywords = int(label_keywords)
        self.title_weight = int(title_weight)
        self.ngram_max = int(ngram_max)

        self.preprocessor = preprocessor or IndonesianTextPreprocessor(
            use_stemming=use_stemming
        )
        self.vectorizer = vectorizer or IncrementalTfidfVectorizer(
            max_features=max_features,
            ngram_range=(1, self.ngram_max),
        )

    @staticmethod
    def _resolve_surface_token(
        term: str,
        surface_counts: Optional[dict[str, Counter[str]]],
    ) -> str:
        """Map a normalized unigram or n-gram back to its dominant surface spelling."""
        if not surface_counts:
            return term
        parts = term.split(" ")
        resolved_parts: list[str] = []
        for part in parts:
            counts = surface_counts.get(part)
            if counts:
                # Deterministic tie-break: highest surface frequency, then alphabetical.
                resolved_parts.append(
                    sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]
                )
            else:
                resolved_parts.append(part)
        return " ".join(resolved_parts)

    def extract_keywords_and_label(
        self,
        centroid: Sequence[float] | np.ndarray,
        surface_counts: Optional[dict[str, Counter[str]]] = None,
    ) -> tuple[list[str], str]:
        """Extract deterministic top-K keywords and a Title-Case label from centroid."""
        vec = np.asarray(centroid, dtype=np.float64).ravel()
        if vec.size == 0 or not self.vectorizer.terms:
            return [], ""

        positive_indices = [idx for idx, w in enumerate(vec) if w > 0.0 and np.isfinite(w)]
        if not positive_indices:
            return [], ""

        ranked_indices = sorted(
            positive_indices,
            key=lambda idx: (
                -round(float(vec[idx]), 12),
                -self.vectorizer.terms[idx].count(" "),
                self.vectorizer.terms[idx],
            ),
        )

        keywords: list[str] = []
        seen: set[str] = set()
        for idx in ranked_indices:
            term = self.vectorizer.terms[idx]
            chosen = self._resolve_surface_token(term, surface_counts)
            if chosen in seen:
                continue
            # Avoid adding redundant unigrams already covered by an earlier multi-word phrase.
            if " " not in chosen and any(chosen in kw.split(" ") for kw in keywords):
                continue
            seen.add(chosen)
            keywords.append(chosen)
            if len(keywords) >= self.top_keywords:
                break

        label_words: list[str] = []
        seen_label_words: set[str] = set()
        for kw in keywords[: self.label_keywords]:
            for word in kw.split(" "):
                if word not in seen_label_words:
                    seen_label_words.add(word)
                    label_words.append(word.title())
        return keywords, " ".join(label_words)

    @staticmethod
    def _next_topic_seq(topics: Sequence[dict[str, Any]], date_str: str) -> int:
        """Compute next non-colliding integer sequence for `topik_{YYYYMMDD}_{seq:03d}`."""
        pattern = re.compile(rf"^topik_{re.escape(date_str)}_(\d+)$")
        max_seq = 0
        for topic in topics:
            topic_id = str(topic.get("topic_id", ""))
            match = pattern.match(topic_id)
            if match:
                max_seq = max(max_seq, int(match.group(1)))
        return max_seq + 1

    @staticmethod
    def _build_surface_map(pairs: Sequence[tuple[str, str]]) -> dict[str, Counter[str]]:
        """Accumulate surface-token frequencies per normalized stem."""
        surface_map: dict[str, Counter[str]] = {}
        for term, surface in pairs:
            counter = surface_map.get(term)
            if counter is None:
                counter = Counter()
                surface_map[term] = counter
            counter[surface] += 1
        return surface_map

    @staticmethod
    def _merge_surface_maps(
        maps: Sequence[dict[str, Counter[str]]],
    ) -> dict[str, Counter[str]]:
        merged: dict[str, Counter[str]] = {}
        for m in maps:
            for term, counter in m.items():
                if term not in merged:
                    merged[term] = Counter(counter)
                else:
                    merged[term].update(counter)
        return merged

    def cluster_articles(
        self,
        articles: Sequence[dict[str, Any]],
        active_topics: Optional[Sequence[dict[str, Any]]] = None,
        batch_time: Optional[datetime] = None,
    ) -> ClusteringResult:
        """Cluster unassigned articles against active topics and discover new clusters."""
        now_utc = _parse_utc_datetime(
            batch_time, datetime.now(timezone.utc)
        )
        all_existing_topics = list(active_topics or [])

        # Filter to unassigned articles (`topic_id is None`) and sort deterministically.
        pending: list[tuple[datetime, str, dict[str, Any]]] = []
        for article in articles:
            if article.get("topic_id") is not None:
                continue
            key = _extract_article_key(article)
            pub_dt = _parse_utc_datetime(
                article.get("published_at") or article.get("created_at"),
                now_utc,
            )
            pending.append((pub_dt, key, article))

        pending.sort(key=lambda item: (item[0], item[1]))

        if not pending:
            return ClusteringResult(
                article_topic_assignments={},
                updated_topics=[],
                new_topics=[],
                unmatched_article_keys=[],
                vocabulary_state=self.vectorizer.export_state(),
            )

        # Preprocess and vectorize the incoming batch together.
        processed_texts: list[str] = []
        surface_maps: list[dict[str, Counter[str]]] = []
        doc_keys: list[str] = []
        for _, key, article in pending:
            proc_text, pairs = self.preprocessor.preprocess_article(
                article.get("title"),
                article.get("clean_text"),
                title_weight=self.title_weight,
            )
            processed_texts.append(proc_text)
            surface_maps.append(self._build_surface_map(pairs))
            doc_keys.append(key)

        vectors = self.vectorizer.fit_transform_batch(processed_texts, doc_keys=doc_keys)

        # Prepare deep copies of active topics aligned to current vocabulary width.
        active_states: list[dict[str, Any]] = []
        for topic in all_existing_topics:
            if topic.get("status", "active") != "active":
                continue
            topic_copy = copy.deepcopy(topic)
            aligned = self.vectorizer.align_vector(topic_copy.get("centroid_vector", []))
            topic_copy["_centroid_np"] = aligned
            topic_copy["_dirty"] = False
            topic_copy["_surface_maps"] = []
            topic_copy["last_updated_at"] = _parse_utc_datetime(
                topic_copy.get("last_updated_at"), now_utc
            )
            if topic_copy.get("first_seen_at") is not None:
                topic_copy["first_seen_at"] = _parse_utc_datetime(
                    topic_copy.get("first_seen_at"), now_utc
                )
            active_states.append(topic_copy)

        active_states.sort(key=lambda t: str(t.get("topic_id", "")))
        centroid_matrix = (
            np.vstack([t["_centroid_np"] for t in active_states])
            if active_states and len(self.vectorizer.terms) > 0
            else None
        )

        assignments: dict[str, str] = {}
        unmatched_candidates: list[int] = []
        unmatched_article_keys: list[str] = []

        # Step C: Centroid matching against active topics.
        for idx, (pub_dt, key, _) in enumerate(pending):
            vec = vectors[idx]
            if float(np.linalg.norm(vec)) <= 0.0:
                unmatched_article_keys.append(key)
                continue

            if centroid_matrix is not None:
                sims = centroid_matrix @ vec
                best_pos = int(np.argmax(sims))
                best_sim = float(sims[best_pos])
            else:
                best_pos = -1
                best_sim = -1.0

            if best_pos >= 0 and best_sim >= self.similarity_threshold:
                matched = active_states[best_pos]
                assignments[key] = str(matched["topic_id"])

                prev_count = max(int(matched.get("article_count", 0)), 0)
                updated_centroid = _l2_normalize_vector(
                    (prev_count * matched["_centroid_np"] + vec) / (prev_count + 1)
                )
                matched["_centroid_np"] = updated_centroid
                centroid_matrix[best_pos] = updated_centroid
                matched["article_count"] = prev_count + 1
                matched["last_updated_at"] = max(matched["last_updated_at"], pub_dt)
                matched["_dirty"] = True
                matched["_surface_maps"].append(surface_maps[idx])
            else:
                unmatched_candidates.append(idx)

        updated_topics: list[dict[str, Any]] = []
        for topic_state in active_states:
            if not topic_state["_dirty"]:
                continue
            merged_surfaces = self._merge_surface_maps(topic_state["_surface_maps"])
            # Preserve existing keyword spelling preference if already defined.
            for existing_kw in topic_state.get("keywords", []):
                if isinstance(existing_kw, str) and existing_kw.strip():
                    stem_pairs = self.preprocessor.tokenize_with_surfaces(existing_kw)
                    for term, surf in stem_pairs:
                        merged_surfaces.setdefault(term, Counter())[surf] += 1

            keywords, generated_label = self.extract_keywords_and_label(
                topic_state["_centroid_np"], merged_surfaces
            )
            centroid_list = [float(v) for v in topic_state["_centroid_np"].tolist()]

            cleaned_topic = {
                k: v for k, v in topic_state.items() if not k.startswith("_")
            }
            cleaned_topic["centroid_vector"] = centroid_list
            cleaned_topic["keywords"] = keywords
            if not cleaned_topic.get("label"):
                cleaned_topic["label"] = generated_label
            updated_topics.append(cleaned_topic)

        # Step D: Dynamic discovery on remaining unmatched articles.
        new_topics: list[dict[str, Any]] = []
        if len(unmatched_candidates) < max(2, self.min_cluster_size):
            for idx in unmatched_candidates:
                unmatched_article_keys.append(pending[idx][1])
        else:
            sub_vectors = vectors[unmatched_candidates]
            clustering = AgglomerativeClustering(
                n_clusters=None,
                metric="cosine",
                linkage="average",
                distance_threshold=1.0 - self.similarity_threshold,
            )
            labels = clustering.fit_predict(sub_vectors)

            groups: dict[int, list[int]] = {}
            for local_i, cluster_label in enumerate(labels):
                groups.setdefault(int(cluster_label), []).append(
                    unmatched_candidates[local_i]
                )

            # Sort discovered candidate clusters deterministically by earliest article & key.
            ordered_groups = sorted(
                groups.values(),
                key=lambda member_idxs: (
                    min(pending[i][0] for i in member_idxs),
                    min(pending[i][1] for i in member_idxs),
                ),
            )

            date_str = now_utc.strftime("%Y%m%d")
            next_seq = self._next_topic_seq(all_existing_topics, date_str)

            for member_idxs in ordered_groups:
                if len(member_idxs) < self.min_cluster_size:
                    for idx in member_idxs:
                        unmatched_article_keys.append(pending[idx][1])
                    continue

                topic_id = f"topik_{date_str}_{next_seq:03d}"
                next_seq += 1

                centroid_vec = _l2_normalize_vector(
                    np.mean(vectors[member_idxs], axis=0)
                )
                merged_surfaces = self._merge_surface_maps(
                    [surface_maps[i] for i in member_idxs]
                )
                keywords, label = self.extract_keywords_and_label(
                    centroid_vec, merged_surfaces
                )

                timestamps = [pending[i][0] for i in member_idxs]
                for idx in member_idxs:
                    assignments[pending[idx][1]] = topic_id

                new_topics.append(
                    {
                        "topic_id": topic_id,
                        "label": label,
                        "keywords": keywords,
                        "centroid_vector": [float(v) for v in centroid_vec.tolist()],
                        "status": "active",
                        "article_count": int(len(member_idxs)),
                        "first_seen_at": min(timestamps),
                        "last_updated_at": max(timestamps),
                    }
                )

        return ClusteringResult(
            article_topic_assignments=assignments,
            updated_topics=updated_topics,
            new_topics=new_topics,
            unmatched_article_keys=unmatched_article_keys,
            vocabulary_state=self.vectorizer.export_state(),
        )

    def rebuild_active_state(
        self,
        active_articles: Sequence[dict[str, Any]],
        active_topics: Sequence[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Rebuild TF-IDF vocabulary and active topic centroids from active articles."""
        fallback_now = datetime.now(timezone.utc)
        topics_by_id: dict[str, dict[str, Any]] = {}
        for topic in active_topics:
            if topic.get("status", "active") != "active":
                continue
            tid = str(topic.get("topic_id", "")).strip()
            if tid:
                topics_by_id[tid] = copy.deepcopy(topic)

        if not topics_by_id:
            return [], self.vectorizer.export_state()

        scoped: list[tuple[datetime, str, str, dict[str, Any]]] = []
        for article in active_articles:
            tid = str(article.get("topic_id") or "").strip()
            if tid not in topics_by_id:
                continue
            key = _extract_article_key(article)
            pub_dt = _parse_utc_datetime(
                article.get("published_at") or article.get("created_at"),
                fallback_now,
            )
            scoped.append((pub_dt, key, tid, article))

        scoped.sort(key=lambda item: (item[0], item[1]))
        if not scoped:
            rebuilt_fallback: list[dict[str, Any]] = []
            for tid in sorted(topics_by_id):
                topic_doc = topics_by_id[tid]
                aligned = self.vectorizer.align_vector(topic_doc.get("centroid_vector", []))
                topic_doc["centroid_vector"] = [float(v) for v in aligned.tolist()]
                rebuilt_fallback.append(topic_doc)
            return rebuilt_fallback, self.vectorizer.export_state()

        processed_texts: list[str] = []
        surface_maps: list[dict[str, Counter[str]]] = []
        doc_keys: list[str] = []
        indices_by_topic: dict[str, list[int]] = {}
        for idx, (_, key, tid, article) in enumerate(scoped):
            proc_text, pairs = self.preprocessor.preprocess_article(
                article.get("title"),
                article.get("clean_text"),
                title_weight=self.title_weight,
            )
            processed_texts.append(proc_text)
            surface_maps.append(self._build_surface_map(pairs))
            doc_keys.append(key)
            indices_by_topic.setdefault(tid, []).append(idx)

        vectors = self.vectorizer.rebuild(processed_texts, doc_keys=doc_keys)

        rebuilt_topics: list[dict[str, Any]] = []
        for tid in sorted(topics_by_id):
            topic_doc = topics_by_id[tid]
            member_idxs = indices_by_topic.get(tid, [])
            if not member_idxs:
                aligned = self.vectorizer.align_vector(topic_doc.get("centroid_vector", []))
                topic_doc["centroid_vector"] = [float(v) for v in aligned.tolist()]
                rebuilt_topics.append(topic_doc)
                continue

            centroid_vec = _l2_normalize_vector(np.mean(vectors[member_idxs], axis=0))
            merged_surfaces = self._merge_surface_maps(
                [surface_maps[i] for i in member_idxs]
            )
            for existing_kw in topic_doc.get("keywords", []):
                if isinstance(existing_kw, str) and existing_kw.strip():
                    for term, surf in self.preprocessor.tokenize_with_surfaces(existing_kw):
                        merged_surfaces.setdefault(term, Counter())[surf] += 1

            keywords, generated_label = self.extract_keywords_and_label(
                centroid_vec, merged_surfaces
            )
            topic_doc["centroid_vector"] = [float(v) for v in centroid_vec.tolist()]
            topic_doc["keywords"] = keywords
            if not topic_doc.get("label"):
                topic_doc["label"] = generated_label
            rebuilt_topics.append(topic_doc)

        return rebuilt_topics, self.vectorizer.export_state()
