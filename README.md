# News Trend Monitoring System

Sistem monitoring tren berita Indonesia lintas portal (Detik, Republika, CNBC Indonesia, dan Kompas) berbasis pipeline ingestion terstruktur, mesin klasterisasi NLP TF-IDF inkremental deterministik, penyimpanan MongoDB, serta penjadwalan batch Airflow.

## Arsitektur & Alur Sistem

1. **Phase 1 — Ingestion (`src/ingestion/`):** Mengambil artikel terbaru lewat RSS feed dan index scraper per portal, melakukan canonicalization serta deduplikasi berbasis `url_hash` (SHA-256), membersihkan HTML noise, lalu menyimpan dokumen ke collection `articles` di MongoDB (`topic_id = None`).
2. **Phase 2 — NLP Clustering (`src/analytics/`):**
   - `IndonesianTextPreprocessor` (`src/analytics/text_preprocessor.py`) membersihkan suffix judul portal, timestamp Kompas, tagline iklan, dan dateline kota (Title Case maupun ALL-CAPS) tanpa membuang entitas nama kota di dalam isi berita, lalu melakukan penyaringan stopword PySastrawi + `MEDIA_STOPWORDS` dan stemming ber-cache.
   - `IncrementalTfidfVectorizer` (`src/analytics/topic_clusterer.py`) memelihara vocabulary append-only (mendukung unigram dan bigram) beserta tracking `seen_doc_keys` agar singleton artikel yang belum terklaster tidak mengalami double-counting pada `doc_freqs` saat diproses ulang di batch berikutnya, serta menyediakan `is_saturated()` dan `rebuild()` untuk mencegah saturasi vocabulary dan IDF drift.
   - `TopicClusterer` (`src/analytics/topic_clusterer.py`) mencocokkan artikel belum bertopik terhadap centroid topik `active` memakai cosine similarity dengan matrix centroid yang diperbarui in-place, lalu membentuk topik baru (`topik_YYYYMMDD_NNN`) melalui `AgglomerativeClustering` pada sisa artikel yang memenuhi `min_cluster_size`.
3. **Phase 3 — Persistence, Trend Scoring, & Orchestration:**
   - `NewsRepository` (`src/database/repository.py`) mengelola query berbatas lookback window, bulk write untuk assignment artikel dan dokumen topik (`TopicDocument`, `VocabularyStateDocument` pada `src/api/schemas.py`), pengarsipan topik usang, serta penyimpanan state vectorizer di collection `nlp_state`.
   - `TrendCalculator` (`src/analytics/trend_calculator.py`) menghitung `velocity` (rasio laju window terbaru vs baseline dengan Laplace smoothing), keragaman lintas portal (`portal_count`, `portals`), recency decay eksponensial, dan `trend_score`.
   - `NewsAnalyticsPipeline` (`src/analytics/pipeline.py`) dan Airflow DAG `news_analytics_pipeline` (`airflow/dags/news_analytics_dag.py`) mengorkestrasi seluruh siklus batch: archive topik lama -> rebuild vocabulary jika jenuh -> klasterisasi -> persist ke MongoDB -> hitung skor tren.

## Struktur Berkas Utama

| Berkas | Peran Utama |
| :--- | :--- |
| `config/settings.py` | Menyimpan konfigurasi MongoDB, HTTP scraper, `NLP_*`, dan `TREND_*` |
| `src/api/schemas.py` | Mendefinisikan schema Pydantic `ArticleDocument`, `TopicDocument`, dan `VocabularyStateDocument` |
| `src/database/mongo_client.py` | Koneksi MongoDB serta inisialisasi index collection `articles`, `topics`, dan `nlp_state` |
| `src/database/repository.py` | Layer persistence MongoDB berbasis bulk write untuk artikel, topik, dan state NLP |
| `src/analytics/text_preprocessor.py` | Pembersihan boilerplate portal, dateline, stopword media, dan stemming PySastrawi |
| `src/analytics/topic_clusterer.py` | TF-IDF inkremental (deduplikasi DF + rebuild), centroid matching, discovery, dan auto-labeling |
| `src/analytics/trend_calculator.py` | Deteksi topik usang dan perhitungan `velocity`, `portal_count`, serta `trend_score` |
| `src/analytics/pipeline.py` | Orchestrator batch end-to-end (`NewsAnalyticsPipeline`) |
| `src/analytics/calibration.py` | Utilitas sweep offline untuk kalibrasi threshold similarity dan n-gram pada data nyata |
| `airflow/dags/news_analytics_dag.py` | Definisi DAG Airflow terjadwal setiap 30 menit untuk pipeline analytics |

## Konfigurasi Default (`config/settings.py`)

| Parameter | Nilai Default | Fungsi |
| :--- | :---: | :--- |
| `NLP_SIMILARITY_THRESHOLD` | `0.35` | Ambang batas cosine similarity untuk matching dan klasterisasi berita multi-portal |
| `NLP_MIN_CLUSTER_SIZE` | `2` | Jumlah minimum artikel untuk membentuk topik baru |
| `NLP_TOP_KEYWORDS` | `8` | Jumlah kata kunci representatif yang disimpan pada dokumen topik |
| `NLP_LABEL_KEYWORDS` | `2` | Jumlah keyword penyusun label topik otomatis |
| `NLP_MAX_FEATURES` | `5000` | Kapasitas maksimum ukuran vocabulary TF-IDF inkremental |
| `NLP_TITLE_WEIGHT` | `3` | Faktor pengali bobot token judul relatif terhadap isi berita |
| `NLP_USE_STEMMING` | `True` | Mengaktifkan atau menonaktifkan stemming PySastrawi saat preprocessing |
| `NLP_NGRAM_MAX` | `1` | Ukuran n-gram maksimum (`1` untuk unigram, `2` untuk unigram + bigram) |
| `NLP_VOCAB_REBUILD_RATIO` | `0.95` | Rasio saturasi vocabulary untuk memicu rebuild otomatis dari artikel aktif |
| `NLP_LOOKBACK_HOURS` | `48` | Jendela waktu penarikan artikel unassigned (`topic_id = None`) |
| `NLP_ARCHIVE_AFTER_HOURS` | `48` | Batas inaktivitas sebelum topik `active` otomatis diarsipkan |
| `TREND_RECENT_WINDOW_HOURS` | `6` | Window terbaru untuk menghitung laju artikel saat ini |
| `TREND_BASELINE_WINDOW_HOURS` | `24` | Window pembanding untuk menghitung akselerasi (`velocity`) topik |

## Pengujian & Kalibrasi (`.venv`)

Jalankan seluruh unit test dan integration test melalui virtual environment proyek:

```bash
.\.venv\Scripts\pytest.exe -v tests/test_clustering.py tests/test_analytics_pipeline.py
```

Untuk menjalankan kalibrasi threshold terhadap sampel berita asli dari MongoDB atau snapshot JSON:

```bash
.\.venv\Scripts\python.exe -m src.analytics.calibration --mongo --limit 200
.\.venv\Scripts\python.exe -m src.analytics.calibration --json path\to\articles.json
```

Untuk mengeksekusi satu siklus batch analytics langsung terhadap MongoDB:

```bash
.\.venv\Scripts\python.exe -m src.analytics.pipeline
```
