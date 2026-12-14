"""Lightweight HTTP client for consuming the FastAPI News Trend Monitoring service."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)


def get_api_base_url() -> str:
    """Return the configured FastAPI base URL without a trailing slash."""
    return os.getenv("API_BASE_URL", "http://localhost:8001").strip().rstrip("/")


def _get_json(
    path: str,
    params: Optional[dict[str, Any]] = None,
    timeout: float = 2.5,
) -> Optional[dict[str, Any]]:
    """Perform a GET request to the FastAPI backend and decode JSON, or return None on error."""
    base_url = get_api_base_url()
    if not base_url:
        return None
    query = f"?{urlencode(params)}" if params else ""
    url = f"{base_url}{path}{query}"
    req = Request(url, headers={"Accept": "application/json"})
    try:
        with urlopen(req, timeout=timeout) as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read().decode("utf-8"))
            return payload if isinstance(payload, dict) else None
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("FastAPI request failed for %s: %s", url, exc)
        return None


def fetch_trends(window: str, limit: int = 5, timeout: float = 2.5) -> Optional[list[dict[str, Any]]]:
    """Call `GET /api/trends` for the given window (`24h`, `7d`, `14d`)."""
    payload = _get_json("/api/trends", params={"window": window, "limit": limit}, timeout=timeout)
    if payload is None:
        return None
    items = payload.get("items")
    return items if isinstance(items, list) else []


def fetch_stats_summary(timeout: float = 2.5) -> Optional[dict[str, Any]]:
    """Call `GET /api/stats/summary` for global KPI metrics across collections."""
    return _get_json("/api/stats/summary", timeout=timeout)


def fetch_topic_history(
    topic_id: str, days: int = 14, timeout: float = 2.5
) -> Optional[list[dict[str, Any]]]:
    """Call `GET /api/topics/{topic_id}/history` for chronological daily metrics."""
    safe_id = quote(str(topic_id), safe="")
    payload = _get_json(f"/api/topics/{safe_id}/history", params={"days": days}, timeout=timeout)
    if payload is None:
        return None
    history = payload.get("history")
    return history if isinstance(history, list) else []


def fetch_topic_articles(
    topic_id: str, limit: int = 200, timeout: float = 2.5
) -> Optional[list[dict[str, Any]]]:
    """Call `GET /api/topics/{topic_id}/articles` for all source articles in a topic."""
    safe_id = quote(str(topic_id), safe="")
    payload = _get_json(f"/api/topics/{safe_id}/articles", params={"limit": limit}, timeout=timeout)
    if payload is None:
        return None
    articles = payload.get("articles")
    return articles if isinstance(articles, list) else []
