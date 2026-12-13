from typing import Any, Dict

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):

    # MONGO DB CONFIGURATION
    MONGO_URI: str = Field(default="mongodb://localhost:27018")
    MONGO_DB_NAME: str = Field(default="news_monitoring_db")

    # HTTP CLIENT CONFIGURATION
    # use for agar tidak terdetect sebagai bot di firewall
    DEFAULT_HEADERS: Dict[str, str] = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
            "AppleWebKit/537.36 (KHTML, like Gecko)"
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    REQUEST_TIMEOUT: int = 15
    MAX_RETRIES: int = 3

    # ENDPOINT PORTAL BERITA
    NEWS_CONFIGS: Dict[str, Dict[str, Any]] = {
        "detik": {
            "name": "detik.com",
            "rss_url": None,
            "index_url": "https://news.detik.com/indeks",
        },
        "republika": {
            "name": "Republika",
            "rss_url": "https://www.republika.co.id/rss/nasional",
            "index_url": "https://www.republika.co.id/index.aspx",
        },
        "cnbc": {
            "name": "CNBC Indonesia",
            "rss_url": "https://www.cnbcindonesia.com/news/rss",
            "index_url": "https://www.cnbcindonesia.com/indeks/",
        },
        "kompas": {
            "name": "Kompas.com",
            "rss_url": None,
            "index_url": "https://indeks.kompas.com/",
        },
    }

    # NLP CLUSTERING CONFIGURATION (Phase 2)
    NLP_SIMILARITY_THRESHOLD: float = 0.32
    NLP_MIN_CLUSTER_SIZE: int = 2
    NLP_TOP_KEYWORDS: int = 8
    NLP_LABEL_KEYWORDS: int = 2
    NLP_MAX_FEATURES: int = 15000
    NLP_TITLE_WEIGHT: float = 2.0
    NLP_USE_STEMMING: bool = True
    NLP_NGRAM_MAX: int = 2
    NLP_MIN_NGRAM_DF: int = 2
    NLP_MAX_DF_RATIO: float = 0.60
    NLP_ENABLE_CLUSTER_MERGE: bool = True
    NLP_ENABLE_SINGLETON_RESCUE: bool = True
    NLP_VOCAB_REBUILD_RATIO: float = 0.95
    NLP_LOOKBACK_HOURS: int = 48
    NLP_ARCHIVE_AFTER_HOURS: int = 48
    TREND_RECENT_WINDOW_HOURS: int = 6
    TREND_BASELINE_WINDOW_HOURS: int = 24

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )


settings = Settings()