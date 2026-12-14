from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from src.ingestion.pipeline import NewsIngestionPipeline
from src.ingestion.preprocessor import (
    canonicalize_url,
    extract_published_date,
    generate_url_hash,
    is_source_video,
    parse_date,
    sanitize_common_noise,
)
from src.ingestion.rss.feed_fetcher import RSSFeedFetcher
from src.ingestion.scrapers.factory import ScraperFactory


def test_canonicalize_url_removes_tracking_and_normalizes():
    raw = "http://WWW.Kompas.com/read/2026/11/27/120000123/judul/?utm_source=ig&b=2&a=1&fbclid=xyz#section"
    expected = "https://www.kompas.com/read/2026/11/27/120000123/judul?a=1&b=2"
    assert canonicalize_url(raw) == expected


def test_generate_url_hash_is_deterministic_sha256():
    url = "https://news.detik.com/berita/d-123/test"
    h1 = generate_url_hash(url)
    h2 = generate_url_hash(url)
    assert h1 == h2
    assert len(h1) == 64


def test_is_source_video_filters_video_and_cnbc_non_article_channels():
    assert is_source_video("VIDEO: Banjir Jakarta", "https://example.com/news") is True
    assert is_source_video("", "https://www.cnbcindonesia.com/news/20261123131206-7-787594/foto") is True
    assert is_source_video("", "https://www.cnbcindonesia.com/news/20261123131917-8-787607/tv") is True
    assert is_source_video("Berita Ekonomi", "https://www.cnbcindonesia.com/news/20261123151114-4-787660/ok") is False


def test_parse_date_indonesian_and_iso():
    dt_id = parse_date("27 November 2026 14:30 WIB")
    assert dt_id == datetime(2026, 11, 27, 7, 30, tzinfo=timezone.utc)

    dt_iso = parse_date("2026-11-27T14:30:00+07:00")
    assert dt_iso == datetime(2026, 11, 27, 7, 30, tzinfo=timezone.utc)


def test_extract_published_date_cascade_meta_jsonld_and_url():
    html_meta = '<html><head><meta property="article:published_time" content="2026-11-27T10:00:00+07:00"></head></html>'
    assert extract_published_date(html_meta, "") == datetime(2026, 11, 27, 3, 0, tzinfo=timezone.utc)

    html_jsonld = '''
    <html><head>
      <script type="application/ld+json">
        {"@graph": [{"@type": "NewsArticle", "datePublished": "2026-11-27T11:15:00+07:00"}]}
      </script>
    </head></html>
    '''
    assert extract_published_date(html_jsonld, "") == datetime(2026, 11, 27, 4, 15, tzinfo=timezone.utc)

    kompas_url = "https://money.kompas.com/read/2019/08/01/124215826/berita"
    assert extract_published_date("<html></html>", kompas_url) == datetime(2019, 8, 1, 5, 42, 15, tzinfo=timezone.utc)

    cnbc_url = "https://www.cnbcindonesia.com/news/20261123151114-4-787660/berita"
    assert extract_published_date("<html></html>", cnbc_url) == datetime(2026, 11, 23, 8, 11, 14, tzinfo=timezone.utc)


def test_clean_portal_noise_all_four_portals():
    kompas = ScraperFactory.get_strategy("kompas")
    k_raw = "Kompas.com, 27 November 2026, 13:00 WIB\n\nPenulis\n\nJAKARTA, KOMPAS.com - Isi berita.\n\nHighlight Nusaraya"
    assert kompas.clean_portal_noise(k_raw) == "Isi berita."

    detik = ScraperFactory.get_strategy("detik")
    d_raw = "Jakarta -\n\nIsi berita detik.\n\nBaca selengkapnya di sini\n\n(akd/akd)"
    assert detik.clean_portal_noise(d_raw) == "Isi berita detik."

    republika = ScraperFactory.get_strategy("republika")
    r_raw = "REPUBLIKA.CO.ID, SEMARANG, – Isi berita republika.\n\nKonten ini diolah dengan bantuan AI."
    assert republika.clean_portal_noise(r_raw) == "Isi berita republika."

    cnbc = ScraperFactory.get_strategy("cnbc")
    c_raw = "Judul Berita\n\nJakarta, CNBC Indonesia - Isi berita cnbc.\n\nBagikan:\n\n(fab/fab)"
    assert cnbc.clean_portal_noise(c_raw) == "Isi berita cnbc."


def test_cnbc_extract_index_urls_skips_photo_and_tv_channels():
    html = """
    <html><body>
      <a href="https://www.cnbcindonesia.com/market">Kategori</a>
      <a href="https://www.cnbcindonesia.com/news/20261123151114-4-787660/berita">Berita</a>
      <a href="https://www.cnbcindonesia.com/market/20261123155028-17-787679/market">Market</a>
      <a href="https://www.cnbcindonesia.com/news/20261123131206-7-787594/foto">Foto</a>
      <a href="https://www.cnbcindonesia.com/news/20261123131917-8-787607/tv">TV</a>
    </body></html>
    """
    cnbc = ScraperFactory.get_strategy("cnbc")
    with patch.object(cnbc, "fetch_html", return_value=html):
        urls = cnbc.extract_index_urls()
    assert len(urls) == 2
    assert all("-7-" not in u and "-8-" not in u for u in urls)


def test_sanitize_common_noise_strips_baca_juga():
    raw = "Paragraf 1.\n\nBaca juga: Artikel lain\n\nParagraf 2."
    assert sanitize_common_noise(raw) == "Paragraf 1.\n\nParagraf 2."


def test_rss_fetcher_filters_video_and_canonicalizes():
    rss_xml = b"""<?xml version="1.0" encoding="UTF-8" ?>
    <rss version="2.0"><channel>
      <item>
        <title>Berita Sah</title>
        <link>http://www.cnbcindonesia.com/news/20261123151114-4-787660/sah?utm_source=rss</link>
        <pubDate>Mon, 23 Nov 2026 15:11:14 +0700</pubDate>
      </item>
      <item>
        <title>VIDEO: Klip</title>
        <link>https://www.cnbcindonesia.com/news/20261123131917-8-787607/tv</link>
        <pubDate>Mon, 23 Nov 2026 13:19:17 +0700</pubDate>
      </item>
    </channel></rss>"""

    mock_resp = MagicMock()
    mock_resp.content = rss_xml
    mock_resp.raise_for_status.return_value = None

    with patch("src.ingestion.rss.feed_fetcher.requests.get", return_value=mock_resp):
        articles = RSSFeedFetcher().fetch_feeds_by_source("cnbc")

    assert len(articles) == 1
    assert articles[0]["url"] == "https://www.cnbcindonesia.com/news/20261123151114-4-787660/sah"


def test_pipeline_prefetch_dedup_skips_existing_articles():
    mock_collection = MagicMock()
    mock_db = MagicMock()
    mock_db.__getitem__.return_value = mock_collection
    mock_client = MagicMock()
    mock_client.__getitem__.return_value = mock_db

    existing_url = "https://www.kompas.com/read/2026/11/27/100000/lama"
    new_url = "https://www.kompas.com/read/2026/11/27/110000/baru"
    existing_hash = generate_url_hash(existing_url)

    mock_collection.find.return_value = [{"url_hash": existing_hash}]

    mock_strategy = MagicMock()
    mock_strategy.extract_index_urls.return_value = [existing_url, new_url]
    mock_strategy.scrape_article_detail.return_value = {
        "title": "Berita Baru",
        "clean_text": "Isi berita baru.",
        "published_at": datetime(2026, 11, 27, 4, 0, tzinfo=timezone.utc),
    }

    pipeline = NewsIngestionPipeline(mongo_client=mock_client)
    with patch.object(pipeline.rss_fetcher, "fetch_feeds_by_source", return_value=[]), \
         patch("src.ingestion.pipeline.ScraperFactory.get_strategy", return_value=mock_strategy):
        metrics = pipeline.run_portal("kompas")

    assert metrics["discovered"] == 2
    assert metrics["new_to_scrape"] == 1
    assert metrics["saved"] == 1
    mock_strategy.scrape_article_detail.assert_called_once_with(new_url)
    mock_collection.insert_one.assert_called_once()