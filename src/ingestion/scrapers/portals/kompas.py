from bs4 import BeautifulSoup
import logging
import re
from typing import List
from src.ingestion.scrapers.base import BasePortalStrategy
from src.ingestion.preprocessor import canonicalize_url, is_source_video
from config.settings import settings

logger = logging.getLogger(__name__)

class KompasStrategy(BasePortalStrategy):

    def __init__(self):
        super().__init__(source_name="kompas")
        self.index_url = settings.NEWS_CONFIGS["kompas"]["index_url"]

    def extract_index_urls(self):
        logger.info(f"Retrieveing index from: {self.index_url}")
        html = self.fetch_html(self.index_url)
        if not html:
            return []
        soup = BeautifulSoup(html, "lxml")
        candidate_urls = set()

        for a_tag in soup.find_all("a", href=True):
            raw_url = a_tag["href"]

            if "kompas.com" not in raw_url or "/read/" not in raw_url:
                continue

            if is_source_video(title="", url=raw_url) or "/galeri/" in raw_url:
                continue

            clean_url = canonicalize_url(raw_url)
            if clean_url:
                candidate_urls.add(clean_url)

        urls_list = list(candidate_urls)
        logger.info(f"Successfully fetched {len(urls_list)} articles from {self.source_name}")
        return urls_list

    def clean_portal_noise(self, text):

        if not text:
            return ""
        text = text.strip()

        # header slogan, promo bebas iklan, timestamp, byline penulis/Editor, disclaimer kolom
        text = re.sub(r"^[^\n]*Promo[^\n]*Langganan Kompas\.com[^\n]*\n*", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"^Tumbuh bersama kekuatan mimpi[^\n]*\n*", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"^Baca berita tanpa iklan[^\n]*\n*", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(
            r"^Kompas\.com,\s*\d{1,2}\s+[A-Za-z]+\s+\d{4},\s*\d{1,2}:\d{2}\s*WI[BTA]\s*\n*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        text = re.sub(r"^(?:[^\n]{2,60}\n+)?(?:Penulis|Editor)\s*\n+", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"^Artikel ini adalah kolom,[^\n]*\n*", "", text, flags=re.IGNORECASE).strip()

        # dateline di awal berita, seperti "BANDUNG BARAT, KOMPAS.com - " atau "KOMPAS.com – "
        text = re.sub(r"^(?:[A-Z0-9\s\.\-\/]{2,40},\s*)?KOMPAS\.com\s*[-–—]\s*", "", text).strip()

        # Inline social embed
        text = re.sub(
            r"(?:^|\n)\s*View this post on Instagram\s*(?:\n|$)",
            "\n",
            text,
            flags=re.IGNORECASE,
        )

        KOMPAS_TAIL_MARKERS = [
            "Bahas berita ini dengan KARIN",
            "Apresiasi Spesial",
            "Unduh Kompas.com App",
            "Terima kasih atas dukungan kepada KOMPAS.com",
            "Artikel ini telah masuk Arsip",
            "Terkini Lainnya",
            "Highlight Nusaraya",
        ]
        for marker in KOMPAS_TAIL_MARKERS:
            idx = text.find(marker)
            if idx != -1:
                text = text[:idx]

        return re.sub(r"\n\s*\n+", "\n\n", text).strip()

  

  