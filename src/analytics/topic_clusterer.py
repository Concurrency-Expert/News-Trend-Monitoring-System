"""Incremental TF-IDF vectorization and cosine topic clustering for news articles."""

from __future__ import annotations

import copy
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

import numpy as np
from scipy import sparse
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.preprocessing import normalize

from config.settings import settings
from src.analytics.text_preprocessor import IndonesianTextPreprocessor

_TOKEN_PATTERN = (
    r"(?u)\b(?:[a-zA-Z]+[0-9]+[a-zA-Z0-9]*|[0-9]+[a-zA-Z]+[a-zA-Z0-9]*|[a-zA-Z]{2,})\b"
)
_TOKEN_EXTRACT_RE = re.compile(
    r"\b(?:[a-zA-Z]+[0-9]+[a-zA-Z0-9]*|[0-9]+[a-zA-Z]+[a-zA-Z0-9]*|[a-zA-Z]{2,})\b"
)

def _to_stdlib_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        utc_dt = dt.replace(tzinfo=timezone.utc)
    else:
        utc_dt = dt.astimezone(timezone.utc)
    # Strip datetime subclasses (e.g. Airflow's pendulum.DateTime) to plain stdlib datetime
    return datetime(
        utc_dt.year,
        utc_dt.month,
        utc_dt.day,
        utc_dt.hour,
        utc_dt.minute,
        utc_dt.second,
        utc_dt.microsecond,
        tzinfo=timezone.utc,
    )


def _parse_utc_datetime(value: Any, fallback: datetime) -> datetime:
    """Normalize datetime or ISO-8601 string into timezone-aware UTC datetime."""
    if isinstance(value, datetime):
        return _to_stdlib_utc(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return _to_stdlib_utc(parsed)
        except ValueError:
            return _to_stdlib_utc(fallback)
    return _to_stdlib_utc(fallback)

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
        min_ngram_df: int = 2,
        max_df_ratio: float = 0.60,
        min_docs_for_max_df: int = 20,
    ) -> None:
        if max_features < 1:
            raise ValueError("max_features must be >= 1")
        if len(ngram_range) != 2 or ngram_range[0] < 1 or ngram_range[1] < ngram_range[0]:
            raise ValueError("ngram_range must be a valid (min_n, max_n) tuple with 1 <= min_n <= max_n")
        if max_seen_keys < 1:
            raise ValueError("max_seen_keys must be >= 1")
        if min_ngram_df < 1:
            raise ValueError("min_ngram_df must be >= 1")
        if not 0.0 < max_df_ratio <= 1.0:
            raise ValueError("max_df_ratio must be in (0.0, 1.0]")
        if min_docs_for_max_df < 2:
            raise ValueError("min_docs_for_max_df must be >= 2")
        self.max_features = max_features
        self.sublinear_tf = sublinear_tf
        self.ngram_range = (int(ngram_range[0]), int(ngram_range[1]))
        self.max_seen_keys = int(max_seen_keys)
        self.min_ngram_df = int(min_ngram_df)
        self.max_df_ratio = float(max_df_ratio)
        self.min_docs_for_max_df = int(min_docs_for_max_df)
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
            "min_ngram_df": int(self.min_ngram_df),
            "max_df_ratio": float(self.max_df_ratio),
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
            min_ngram_df=int(state.get("min_ngram_df", 2)),
            max_df_ratio=float(state.get("max_df_ratio", 0.60)),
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

        if self.min_ngram_df > 1:
            batch_df = Counter(
                {
                    tok: cnt
                    for tok, cnt in batch_df.items()
                    if " " not in tok or cnt >= self.min_ngram_df
                }
            )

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

    def _compute_idf(self) -> np.ndarray:
        """Compute smooth IDF weights, suppressing ultra-common corpus terms past `max_df_ratio`."""
        if not self.terms:
            return np.zeros(0, dtype=np.float64)
        df_array = np.asarray(self.doc_freqs, dtype=np.float64)
        idf = np.log((1.0 + self.total_docs) / (1.0 + df_array)) + 1.0
        if self.total_docs >= self.min_docs_for_max_df and self.max_df_ratio < 1.0:
            max_df_abs = int(self.total_docs * self.max_df_ratio)
            idf[df_array > max_df_abs] = 0.0
        return idf

    def _docs_to_tf_sparse(self, docs: Sequence[str]) -> sparse.csr_matrix:
        """Convert normalized document strings into a sparse TF matrix (sublinear when enabled)."""
        if not docs:
            return sparse.csr_matrix((0, len(self.terms)), dtype=np.float64)
        if not self.terms:
            return sparse.csr_matrix((len(docs), 0), dtype=np.float64)

        cv = CountVectorizer(
            lowercase=False,
            token_pattern=_TOKEN_PATTERN,
            ngram_range=self.ngram_range,
            vocabulary=self.term_to_idx,
            dtype=np.float64,
        )
        tf_matrix = cv.transform(docs).tocsr()
        if self.sublinear_tf and tf_matrix.nnz > 0:
            tf_matrix.data = 1.0 + np.log(tf_matrix.data)
        return tf_matrix

    def transform_batch(self, processed_docs: Sequence[str]) -> np.ndarray:
        """Transform documents using existing vocabulary and IDF statistics without mutating state."""
        docs = [doc if isinstance(doc, str) else "" for doc in processed_docs]
        if not docs:
            return np.empty((0, len(self.terms)), dtype=np.float64)
        if not self.terms:
            return np.zeros((len(docs), 0), dtype=np.float64)

        tf_matrix = self._docs_to_tf_sparse(docs)
        idf_diag = sparse.diags(self._compute_idf(), format="csr")
        tfidf_matrix = (tf_matrix @ idf_diag).tocsr()
        return normalize(tfidf_matrix, norm="l2", axis=1, copy=False).toarray()

    def transform_weighted_batch_sparse(
        self,
        title_docs: Sequence[str],
        body_docs: Sequence[str],
        title_weight: float = 2.0,
    ) -> sparse.csr_matrix:
        """Transform separate title and body texts into L2-normalized sparse TF-IDF vectors."""
        if len(title_docs) != len(body_docs):
            raise ValueError("title_docs and body_docs lengths must match.")
        t_clean = [doc if isinstance(doc, str) else "" for doc in title_docs]
        b_clean = [doc if isinstance(doc, str) else "" for doc in body_docs]
        if not b_clean:
            return sparse.csr_matrix((0, len(self.terms)), dtype=np.float64)
        if not self.terms:
            return sparse.csr_matrix((len(b_clean), 0), dtype=np.float64)

        tf_body = self._docs_to_tf_sparse(b_clean)
        if title_weight > 0.0:
            tf_title = self._docs_to_tf_sparse(t_clean)
            tf_combined = (tf_title * float(title_weight) + tf_body).tocsr()
        else:
            tf_combined = tf_body

        idf_diag = sparse.diags(self._compute_idf(), format="csr")
        tfidf_matrix = (tf_combined @ idf_diag).tocsr()
        return normalize(tfidf_matrix, norm="l2", axis=1, copy=False).tocsr()

    def _register_unseen_token_sets(
        self,
        unseen_token_sets: list[set[str]],
        unseen_keys: Sequence[str],
    ) -> None:
        """Expand vocabulary and update global DF counts for unseen documents."""
        if not unseen_token_sets:
            return
        self._expand_vocabulary(unseen_token_sets)
        self.total_docs += len(unseen_token_sets)
        for token_set in unseen_token_sets:
            for tok in token_set:
                idx = self.term_to_idx.get(tok)
                if idx is not None:
                    self.doc_freqs[idx] += 1
        if unseen_keys:
            self._register_seen_keys(unseen_keys)

    def _select_unseen_indices(
        self,
        n_docs: int,
        doc_keys: Optional[Sequence[str]],
    ) -> tuple[list[int], list[str]]:
        """Identify indices not yet tracked in `seen_doc_keys`, deduplicating within batch."""
        if doc_keys is None:
            return list(range(n_docs)), []
        if len(doc_keys) != n_docs:
            raise ValueError("doc_keys length must match batch document count.")
        new_indices: list[int] = []
        batch_seen: set[str] = set()
        for idx, key in enumerate(doc_keys):
            if key not in self._seen_doc_key_set and key not in batch_seen:
                batch_seen.add(key)
                new_indices.append(idx)
        return new_indices, [doc_keys[i] for i in new_indices]

    def fit_transform_batch(
        self,
        processed_docs: Sequence[str],
        doc_keys: Optional[Sequence[str]] = None,
    ) -> np.ndarray:
        """Update global DF/IDF statistics for unseen docs and return L2 TF-IDF vectors."""
        docs = [doc if isinstance(doc, str) else "" for doc in processed_docs]
        if not docs:
            return np.empty((0, len(self.terms)), dtype=np.float64)

        new_indices, unseen_keys = self._select_unseen_indices(len(docs), doc_keys)
        if new_indices:
            token_sets = [set(self._extract_doc_terms(docs[i])) for i in new_indices]
            self._register_unseen_token_sets(token_sets, unseen_keys)

        return self.transform_batch(docs)

    def fit_transform_weighted_batch_sparse(
        self,
        title_docs: Sequence[str],
        body_docs: Sequence[str],
        title_weight: float = 2.0,
        doc_keys: Optional[Sequence[str]] = None,
    ) -> sparse.csr_matrix:
        """Update global DF/IDF from separate title/body docs and return sparse L2 TF-IDF matrix."""
        if len(title_docs) != len(body_docs):
            raise ValueError("title_docs and body_docs lengths must match.")
        t_clean = [doc if isinstance(doc, str) else "" for doc in title_docs]
        b_clean = [doc if isinstance(doc, str) else "" for doc in body_docs]
        if not b_clean:
            return sparse.csr_matrix((0, len(self.terms)), dtype=np.float64)

        new_indices, unseen_keys = self._select_unseen_indices(len(b_clean), doc_keys)
        if new_indices:
            token_sets = [
                set(self._extract_doc_terms(t_clean[i]))
                | set(self._extract_doc_terms(b_clean[i]))
                for i in new_indices
            ]
            self._register_unseen_token_sets(token_sets, unseen_keys)

        return self.transform_weighted_batch_sparse(
            t_clean, b_clean, title_weight=title_weight
        )

    def _reset_state(self) -> None:
        self.terms = []
        self.term_to_idx = {}
        self.doc_freqs = []
        self.total_docs = 0
        self.seen_doc_keys = []
        self._seen_doc_key_set = set()

    def rebuild(
        self,
        processed_docs: Sequence[str],
        doc_keys: Optional[Sequence[str]] = None,
    ) -> np.ndarray:
        """Reset vocabulary/IDF statistics and fit cleanly from a fresh active corpus."""
        self._reset_state()
        return self.fit_transform_batch(processed_docs, doc_keys=doc_keys)

    def rebuild_weighted_sparse(
        self,
        title_docs: Sequence[str],
        body_docs: Sequence[str],
        title_weight: float = 2.0,
        doc_keys: Optional[Sequence[str]] = None,
    ) -> sparse.csr_matrix:
        """Reset vocabulary/IDF statistics and rebuild sparse weighted TF-IDF vectors."""
        self._reset_state()
        return self.fit_transform_weighted_batch_sparse(
            title_docs, body_docs, title_weight=title_weight, doc_keys=doc_keys
        )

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
        title_weight: float = settings.NLP_TITLE_WEIGHT,
        use_stemming: bool = settings.NLP_USE_STEMMING,
        ngram_max: int = settings.NLP_NGRAM_MAX,
        min_ngram_df: int = settings.NLP_MIN_NGRAM_DF,
        max_df_ratio: float = settings.NLP_MAX_DF_RATIO,
        enable_cluster_merge: bool = settings.NLP_ENABLE_CLUSTER_MERGE,
        enable_singleton_rescue: bool = settings.NLP_ENABLE_SINGLETON_RESCUE,
        preprocessor: Optional[IndonesianTextPreprocessor] = None,
        vectorizer: Optional[IncrementalTfidfVectorizer] = None,
    ) -> None:
        if not 0.0 < similarity_threshold <= 1.0:
            raise ValueError("similarity_threshold must be in (0.0, 1.0]")
        if min_cluster_size < 2:
            raise ValueError("min_cluster_size must be >= 2")
        if top_keywords < 1 or label_keywords < 1:
            raise ValueError("top_keywords and label_keywords must be >= 1")
        if title_weight < 0.0:
            raise ValueError("title_weight must be >= 0")
        if ngram_max < 1:
            raise ValueError("ngram_max must be >= 1")

        self.similarity_threshold = float(similarity_threshold)
        self.min_cluster_size = int(min_cluster_size)
        self.top_keywords = int(top_keywords)
        self.label_keywords = int(label_keywords)
        self.title_weight = float(title_weight)
        self.ngram_max = int(ngram_max)
        self.enable_cluster_merge = bool(enable_cluster_merge)
        self.enable_singleton_rescue = bool(enable_singleton_rescue)

        self.preprocessor = preprocessor or IndonesianTextPreprocessor(
            use_stemming=use_stemming
        )
        self.vectorizer = vectorizer or IncrementalTfidfVectorizer(
            max_features=max_features,
            ngram_range=(1, self.ngram_max),
            min_ngram_df=min_ngram_df,
            max_df_ratio=max_df_ratio,
        )

    @staticmethod
    def _format_label_word(
        word: str,
        surface_counts: Optional[dict[str, Counter[str]]],
        acronym_counts: Optional[Counter[str]],
    ) -> str:
        """Format a label word as UPPERCASE when dominant acronym usage is detected."""
        ac_count = acronym_counts.get(word, 0) if acronym_counts else 0
        if ac_count <= 0:
            return word.title()
        total_surf = 0
        if surface_counts:
            total_surf = sum(counter.get(word, 0) for counter in surface_counts.values())
        if total_surf == 0 or ac_count * 2 >= total_surf:
            return word.upper()
        return word.title()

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
        acronym_counts: Optional[Counter[str]] = None,
    ) -> tuple[list[str], str]:
        """Extract deterministic top-K keywords and an acronym-aware Title-Case label."""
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
        for kw in keywords:
            new_words = [w for w in kw.split(" ") if w not in seen_label_words]
            if not new_words:
                continue
            if len(label_words) + len(new_words) <= self.label_keywords:
                for word in new_words:
                    seen_label_words.add(word)
                    label_words.append(
                        self._format_label_word(word, surface_counts, acronym_counts)
                    )
                if len(label_words) >= self.label_keywords:
                    break

        if len(label_words) < self.label_keywords:
            for kw in keywords:
                for word in kw.split(" "):
                    if word in seen_label_words:
                        continue
                    seen_label_words.add(word)
                    label_words.append(
                        self._format_label_word(word, surface_counts, acronym_counts)
                    )
                    if len(label_words) >= self.label_keywords:
                        break
                if len(label_words) >= self.label_keywords:
                    break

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

    @staticmethod
    def _merge_counters(counters: Sequence[Counter[str]]) -> Counter[str]:
        merged: Counter[str] = Counter()
        for counter in counters:
            merged.update(counter)
        return merged

    @staticmethod
    def _sparse_group_centroid(
        vectors_csr: sparse.csr_matrix, member_idxs: Sequence[int]
    ) -> np.ndarray:
        """Compute L2-normalized centroid from a subset of sparse TF-IDF rows."""
        return _l2_normalize_vector(
            np.asarray(vectors_csr[member_idxs].mean(axis=0)).ravel()
        )

    def _merge_similar_groups(
        self,
        valid_groups: list[list[int]],
        vectors_csr: sparse.csr_matrix,
    ) -> list[list[int]]:
        """Iteratively merge discovered clusters whose centroids meet `similarity_threshold`."""
        if not self.enable_cluster_merge or len(valid_groups) <= 1:
            return valid_groups

        groups = [sorted(g) for g in valid_groups]
        centroids = [self._sparse_group_centroid(vectors_csr, g) for g in groups]

        while len(groups) > 1:
            centroid_mat = np.vstack(centroids)
            csim = centroid_mat @ centroid_mat.T
            np.fill_diagonal(csim, -1.0)
            best_sim = float(np.max(csim))
            if best_sim < self.similarity_threshold:
                break

            rounded_best = round(best_sim, 12)
            rows, cols = np.where(np.round(csim, 12) == rounded_best)
            best_i, best_j = min((int(r), int(c)) for r, c in zip(rows, cols) if r < c)

            groups[best_i] = sorted(groups[best_i] + groups[best_j])
            groups.pop(best_j)
            centroids[best_i] = self._sparse_group_centroid(vectors_csr, groups[best_i])
            centroids.pop(best_j)

        return groups

    def _rescue_singletons(
        self,
        valid_groups: list[list[int]],
        singleton_idxs: Sequence[int],
        vectors_csr: sparse.csr_matrix,
    ) -> tuple[list[list[int]], list[int]]:
        """Assign unmatched singletons to the closest discovered group if above threshold."""
        if not self.enable_singleton_rescue or not valid_groups or not singleton_idxs:
            return valid_groups, list(singleton_idxs)

        centroids = [self._sparse_group_centroid(vectors_csr, g) for g in valid_groups]
        centroid_mat = np.vstack(centroids)
        still_unmatched: list[int] = []

        for idx in singleton_idxs:
            vec = vectors_csr[idx].toarray().ravel()
            sims = centroid_mat @ vec
            best_sim = float(np.max(sims))
            if best_sim >= self.similarity_threshold:
                rounded_best = round(best_sim, 12)
                best_g = min(
                    k for k, val in enumerate(sims) if round(float(val), 12) == rounded_best
                )
                valid_groups[best_g].append(idx)
                centroid_mat[best_g] = self._sparse_group_centroid(
                    vectors_csr, valid_groups[best_g]
                )
            else:
                still_unmatched.append(idx)

        return valid_groups, still_unmatched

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

        # Preprocess and vectorize title & body separately (decoupled TF, zero boundary noise).
        title_texts: list[str] = []
        body_texts: list[str] = []
        surface_maps: list[dict[str, Counter[str]]] = []
        acronym_maps: list[Counter[str]] = []
        doc_keys: list[str] = []
        for _, key, article in pending:
            t_text, b_text, pairs, ac_counts = self.preprocessor.preprocess_article_parts(
                article.get("title"),
                article.get("clean_text"),
            )
            title_texts.append(t_text)
            body_texts.append(b_text)
            surface_maps.append(self._build_surface_map(pairs))
            acronym_maps.append(ac_counts)
            doc_keys.append(key)

        vectors_csr = self.vectorizer.fit_transform_weighted_batch_sparse(
            title_texts,
            body_texts,
            title_weight=self.title_weight,
            doc_keys=doc_keys,
        )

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
            topic_copy["_acronym_maps"] = []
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
        row_norms = np.asarray(vectors_csr.power(2).sum(axis=1)).ravel()
        for idx, (pub_dt, key, _) in enumerate(pending):
            if float(row_norms[idx]) <= 0.0:
                unmatched_article_keys.append(key)
                continue

            vec = vectors_csr[idx].toarray().ravel()
            if centroid_matrix is not None:
                sims = centroid_matrix @ vec
                best_sim = float(np.max(sims))
                rounded_best = round(best_sim, 12)
                best_pos = min(
                    k for k, val in enumerate(sims) if round(float(val), 12) == rounded_best
                )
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
                matched["_acronym_maps"].append(acronym_maps[idx])
            else:
                unmatched_candidates.append(idx)

        updated_topics: list[dict[str, Any]] = []
        for topic_state in active_states:
            if not topic_state["_dirty"]:
                continue
            merged_surfaces = self._merge_surface_maps(topic_state["_surface_maps"])
            merged_acronyms = self._merge_counters(topic_state["_acronym_maps"])
            # Preserve existing keyword spelling preference if already defined.
            for existing_kw in topic_state.get("keywords", []):
                if isinstance(existing_kw, str) and existing_kw.strip():
                    stem_pairs = self.preprocessor.tokenize_with_surfaces(existing_kw)
                    for term, surf in stem_pairs:
                        merged_surfaces.setdefault(term, Counter())[surf] += 1

            keywords, generated_label = self.extract_keywords_and_label(
                topic_state["_centroid_np"], merged_surfaces, merged_acronyms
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
            sub_csr = vectors_csr[unmatched_candidates]
            sim_mat = (sub_csr @ sub_csr.T).toarray()
            dist_mat = np.clip(1.0 - sim_mat, 0.0, 2.0)
            np.fill_diagonal(dist_mat, 0.0)

            clustering = AgglomerativeClustering(
                n_clusters=None,
                metric="precomputed",
                linkage="average",
                distance_threshold=1.0 - self.similarity_threshold,
            )
            labels = clustering.fit_predict(dist_mat)

            groups: dict[int, list[int]] = {}
            for local_i, cluster_label in enumerate(labels):
                groups.setdefault(int(cluster_label), []).append(
                    unmatched_candidates[local_i]
                )

            valid_groups: list[list[int]] = []
            singleton_idxs: list[int] = []
            for member_idxs in groups.values():
                if len(member_idxs) >= self.min_cluster_size:
                    valid_groups.append(sorted(member_idxs))
                else:
                    singleton_idxs.extend(member_idxs)

            valid_groups.sort(
                key=lambda member_idxs: (
                    min(pending[i][0] for i in member_idxs),
                    min(pending[i][1] for i in member_idxs),
                )
            )
            singleton_idxs.sort(key=lambda i: (pending[i][0], pending[i][1]))

            # Step D1 & D2: Merge over-fragmented clusters and rescue borderline singletons.
            valid_groups = self._merge_similar_groups(valid_groups, vectors_csr)
            valid_groups, still_unmatched = self._rescue_singletons(
                valid_groups, singleton_idxs, vectors_csr
            )
            for idx in still_unmatched:
                unmatched_article_keys.append(pending[idx][1])

            valid_groups.sort(
                key=lambda member_idxs: (
                    min(pending[i][0] for i in member_idxs),
                    min(pending[i][1] for i in member_idxs),
                )
            )

            date_str = now_utc.strftime("%Y%m%d")
            next_seq = self._next_topic_seq(all_existing_topics, date_str)

            for member_idxs in valid_groups:
                topic_id = f"topik_{date_str}_{next_seq:03d}"
                next_seq += 1

                centroid_vec = self._sparse_group_centroid(vectors_csr, member_idxs)
                merged_surfaces = self._merge_surface_maps(
                    [surface_maps[i] for i in member_idxs]
                )
                merged_acronyms = self._merge_counters(
                    [acronym_maps[i] for i in member_idxs]
                )
                keywords, label = self.extract_keywords_and_label(
                    centroid_vec, merged_surfaces, merged_acronyms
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

        title_texts: list[str] = []
        body_texts: list[str] = []
        surface_maps: list[dict[str, Counter[str]]] = []
        acronym_maps: list[Counter[str]] = []
        doc_keys: list[str] = []
        indices_by_topic: dict[str, list[int]] = {}
        for idx, (_, key, tid, article) in enumerate(scoped):
            t_text, b_text, pairs, ac_counts = self.preprocessor.preprocess_article_parts(
                article.get("title"),
                article.get("clean_text"),
            )
            title_texts.append(t_text)
            body_texts.append(b_text)
            surface_maps.append(self._build_surface_map(pairs))
            acronym_maps.append(ac_counts)
            doc_keys.append(key)
            indices_by_topic.setdefault(tid, []).append(idx)

        vectors_csr = self.vectorizer.rebuild_weighted_sparse(
            title_texts, body_texts, title_weight=self.title_weight, doc_keys=doc_keys
        )

        rebuilt_topics: list[dict[str, Any]] = []
        for tid in sorted(topics_by_id):
            topic_doc = topics_by_id[tid]
            member_idxs = indices_by_topic.get(tid, [])
            if not member_idxs:
                aligned = self.vectorizer.align_vector(topic_doc.get("centroid_vector", []))
                topic_doc["centroid_vector"] = [float(v) for v in aligned.tolist()]
                rebuilt_topics.append(topic_doc)
                continue

            centroid_vec = self._sparse_group_centroid(vectors_csr, member_idxs)
            merged_surfaces = self._merge_surface_maps(
                [surface_maps[i] for i in member_idxs]
            )
            merged_acronyms = self._merge_counters(
                [acronym_maps[i] for i in member_idxs]
            )
            for existing_kw in topic_doc.get("keywords", []):
                if isinstance(existing_kw, str) and existing_kw.strip():
                    for term, surf in self.preprocessor.tokenize_with_surfaces(existing_kw):
                        merged_surfaces.setdefault(term, Counter())[surf] += 1

            keywords, generated_label = self.extract_keywords_and_label(
                centroid_vec, merged_surfaces, merged_acronyms
            )
            topic_doc["centroid_vector"] = [float(v) for v in centroid_vec.tolist()]
            topic_doc["keywords"] = keywords
            if not topic_doc.get("label"):
                topic_doc["label"] = generated_label
            rebuilt_topics.append(topic_doc)

        return rebuilt_topics, self.vectorizer.export_state()
