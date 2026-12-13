from bs4 import BeautifulSoup
import logging
import re
from typing import List
from urllib.parse import urljoin

from src.ingestion.scrapers.base import BasePortalStrategy
from src.ingestion.preprocessor import canonicalize_url, is_source_video
from config.settings import settings

logger = logging.getLogger(__name__)

class RepublikaStrategy(BasePortalStrategy):

    def __init__(self):
        super().__init__(source_name="republika")
        self.index_url = settings.NEWS_CONFIGS["republika"]["index_url"]

    def extract_index_urls(self) -> List[str]:

        logger.info(f"Retrieveing index from: {self.index_url}")
        html = self.fetch_html(self.index_url)
        if not html:
            return []

        soup = BeautifulSoup(html, "lxml")
        candidate_urls = set()

        for a_tag in soup.find_all("a", href=True):
            raw_url = a_tag["href"].strip()
            full_url = urljoin(self.index_url, raw_url)

            if "republika.co.id" not in full_url:
                continue

            if "/berita/" not in full_url:
                continue

            if is_source_video(title="", url=full_url) or "/inpicture/" in full_url:
                continue

            clean_url = canonicalize_url(full_url)
            if clean_url:
                candidate_urls.add(clean_url)

        urls_list = list(candidate_urls)
        logger.info(f"Successfully fetched {len(urls_list)} articles from {self.source_name}")
        return urls_list
    
    def clean_portal_noise(self, text: str) -> str:
        if not text:
            return ""

        text = text.strip()
        # Byline opini: "Oleh : Nama"
        text = re.sub(r"^Oleh\s*:\s*[^\n]+\n*", "", text, flags=re.IGNORECASE).strip()

        # dateline: "REPUBLIKA.CO.ID, KOTA, – " atau "KOTA, DD Bulan YYYY — " atau "KOTA -- "
        text = re.sub(
            r"^(?:REPUBLIKA\.CO\.ID\s*,\s*)?[A-Z][A-Z\s\.]{1,30}(?:,\s*\d{1,2}\s+[A-Za-z]+\s+\d{4})?\s*,?\s*(?:--|[-–—])\s*",
            "",
            text,
        )

        text = re.sub(
            r"(?:^|\n)\s*(?:Lihat postingan ini di Instagram|View this post on Instagram)\s*(?:\n|$)",
            "\n",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"(?:^|\n)\s*sumber\s*:\s*Antara\s*Foto[^\n]*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"(?:^|\n)\s*Konten ini diolah dengan bantuan AI\.?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )

        return re.sub(r"\n\s*\n+", "\n\n", text).strip()
