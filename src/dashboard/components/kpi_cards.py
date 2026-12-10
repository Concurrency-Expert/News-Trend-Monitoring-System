"""Build the four KPI cards displayed by the Django overview template."""


def build_kpi_cards(total_articles, topics, has_daily_stats):
    """Use only queried counts; unknown metrics stay unavailable."""
    available = total_articles is not None
    media_count = len({source for topic in topics for source in topic["sources"]}) if available else None
    values = (
        total_articles,
        len(topics) if available else None,
        media_count,
        sum(topic["is_trending"] is True for topic in topics) if available and has_daily_stats else None,
    )
    labels = (
        ("total", "Artikel", "Pada tanggal terpilih"),
        ("topic_count", "Topik terliput", "Memiliki artikel hari ini"),
        ("source_count", "Media terkait topik", "Sumber unik"),
        ("trending_count", "Topik trending", "Menurut statistik harian" if has_daily_stats else "Menunggu statistik harian"),
    )
    return [
        {"key": key, "label": label, "value": value, "hint": hint}
        for (key, label, hint), value in zip(labels, values)
    ]
