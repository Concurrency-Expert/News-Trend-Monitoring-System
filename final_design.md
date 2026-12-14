# Final System Design: News Trend Monitoring System

Dokumen ini menjelaskan desain utuh **News Trend Monitoring System** dari awal hingga kondisi final saat ini—mencakup arsitektur data, alur kerja (*end-to-end flow*), logika NLP & deteksi tren, skema database, kontrak REST API, antarmuka dashboard, orkestrasi, dan infrastruktur deployment.

---

## 1. Tujuan & Gambaran Besar Sistem

**News Trend Monitoring System** memantau berita nasional Indonesia dari 4 portal berita utama (**Detik**, **Republika**, **CNBC Indonesia**, dan **Kompas.com**) secara otomatis dan berkala. Sistem ini:
1. Mengumpulkan artikel baru tanpa duplikasi ke MongoDB.
2. Mengelompokkan berita yang membahas isu yang sama menjadi topik secara otomatis (*unsupervised clustering*).
3. Menghitung lonjakan tren harian, tren berkesinambungan 7 hari & 14 hari, serta mengarsipkan topik lama.
4. Menyajikan data melalui **FastAPI REST API** dan **Django Web Dashboard**.

---

## 2. Arsitektur Menyeluruh (*Medallion + Serving + Presentation*)

```mermaid
flowchart TD
    subgraph ORCH["Orkestrasi Terjadwal (Airflow 3.4 / src/scheduler.py)"]
        DagIng["DAG: news_ingestion_pipeline\n(menit 00 & 30 tiap jam)"]
        DagAna["DAG: news_analytics_pipeline\n(menit 05 & 35 tiap jam)"]
    end

    subgraph L1["1. BRONZE LAYER — Ingestion (src/ingestion/)"]
        Portals["4 Portal Berita:\ndetik, republika, cnbc, kompas"]
        Dual["Dual-Channel Discovery:\nRSSFeedFetcher + Web Index Scraper"]
        Dedup["URL Canonicalization + SHA-256 url_hash\nPre-fetch Deduplication vs MongoDB"]
        Detail["Detail Scraper + Sanitasi Teks & HTML"]
        ColArticles[("MongoDB: articles\n(topic_id: null)")]
        Portals --> Dual --> Dedup --> Detail --> ColArticles
    end

    subgraph L2["2. SILVER LAYER — NLP Clustering (src/analytics/)"]
        FetchNew["Query Artikel Unassigned\n(lookback 48 jam)"]
        Preproc["IndonesianTextPreprocessor\n(Strip dateline/boilerplate, Stopwords, PySastrawi)"]
        Vec["IncrementalTfidfVectorizer\n(Unigram + Bigram, Auto-Rebuild 95%)"]
        Cluster["TopicClusterer\n1. Match ke Centroid Aktif (cosine >= 0.32)\n2. AgglomerativeClustering (min 2 artikel)"]
        ColTopics[("MongoDB: topics & nlp_state")]
        ColArticles --> FetchNew --> Preproc --> Vec --> Cluster --> ColTopics
        Cluster -.->|"Bulk assign topic_id"| ColArticles
    end

    subgraph L3["3. GOLD LAYER — Trend Analytics (src/analytics/)"]
        Archive["Auto-Archive Topik\n(inaktif > 48 jam -> archived)"]
        Trend["TrendCalculator\nV_24h, SMA_7, SMA_14, Growth Rate\nis_trending = (growth >= 50% & V_24h >= 5)"]
        ColStats[("MongoDB: topic_daily_stats")]
        ColTopics --> Archive --> Trend --> ColStats
        ColArticles --> Trend
    end

    subgraph L4["4. SERVING LAYER — FastAPI (src/api/)"]
        API["FastAPI Service (:8001 / :8000)\n- GET /health\n- GET /api/trends?window=24h|7d|14d\n- GET /api/topics/{topic_id}/articles\n- GET /api/topics/{topic_id}/history\n- GET /api/stats/summary"]
        ColArticles & ColTopics & ColStats --> API
    end

    subgraph L5["5. PRESENTATION LAYER — Django Dashboard (src/dashboard/)"]
        Dash["Django Web App (:8000)\n- 01 Tren Berkesinambungan (Top 5: 7d & 14d)\n- 02 Filter Tanggal & Media (AJAX)\n- 03 Angka Utama (KPI Cards)\n- 04 Volume Artikel 7 Hari (Canvas)\n- 05 Peringkat Topik Harian (#Rank + Highlight)\n- Halaman Detail Topik (Artikel + Riwayat 14d)"]
        API -->|"api_client.py (utama)"| Dash
        ColArticles & ColTopics & ColStats -->|"Query harian & fallback"| Dash
    end

    DagIng --> L1
    DagAna --> L2 & L3
```

---

## 3. Alur Kerja Sistem dari Awal Sampai Akhir (*Flow*)

### Tahap 1 — Ingestion & Deduplikasi (`src/ingestion/`)
1. **Discovery Dual-Channel:**
   - `RSSFeedFetcher` (`src/ingestion/rss/feed_fetcher.py`) membaca RSS feed (untuk portal yang menyediakan RSS seperti Republika dan CNBC).
   - `ScraperFactory.get_strategy(source)` (`src/ingestion/scrapers/factory.py`) memilih strategi scraping per portal (`DetikStrategy`, `RepublikaStrategy`, `CNBCStrategy`, `KompasStrategy`) yang mewarisi `BasePortalStrategy` (*Template Method Pattern*).
2. **Pre-fetch Deduplication (Zero-Waste Scraping):**
   - Setiap URL yang ditemukan dikanonisasi (`canonicalize_url`, menghapus parameter tracking) lalu di-hash memakai SHA-256 (`url_hash`).
   - Kandidat disaring dulu di memori, lalu dicek secara batch ke koleksi `articles` di MongoDB (`{"url_hash": {"$in": all_hashes}}`). URL yang sudah ada langsung dilewati sebelum mengunduh halaman detail.
3. **Ekstraksi Detail & Penyimpanan Bronze:**
   - Hanya URL baru yang diunduh halaman penuhnya (`scrape_article_detail`), dibersihkan dari noise portal/HTML, divalidasi dengan `ArticleDocument` (`topic_id = None`), lalu disimpan ke koleksi `articles`.

### Tahap 2 — NLP Clustering & Daily Stats (`src/analytics/`)
Setiap siklus analytics (`NewsAnalyticsPipeline.run()`):
1. **Pengarsipan Topik Usang:** Topik berstatus `active` yang tidak mendapat pembaruan selama lebih dari `NLP_ARCHIVE_AFTER_HOURS` (`48 jam`) diubah statusnya menjadi `archived`.
2. **Rebuilding Vocabulary (Jika Jenuh):** Memuat state `IncrementalTfidfVectorizer` dari koleksi `nlp_state`. Jika jumlah fitur mendekati `95%` kapasitas (`NLP_MAX_FEATURES = 15000`), kosakata dan centroid seluruh topik `active` dibangun ulang dari artikel aktif agar tidak terjadi IDF drift.
3. **Preprocessing Teks (`IndonesianTextPreprocessor`):** Membersihkan suffix judul portal, timestamp, tagline iklan, dan dateline kota (tanpa menghapus nama kota di tengah isi berita), lalu menerapkan stopword PySastrawi + `MEDIA_STOPWORDS` dan stemming ber-cache. Pembobotan judul dikalikan `NLP_TITLE_WEIGHT = 2.0`.
4. **Clustering Dua Tahap (`TopicClusterer`):**
   - **Matching:** Artikel unassigned (`topic_id = None`, lookback 48 jam) dibandingkan ke centroid topik `active` memakai *cosine similarity*. Jika `>= 0.32` (`NLP_SIMILARITY_THRESHOLD`), artikel masuk ke topik tersebut dan centroid diperbarui *in-place*.
   - **Discovery:** Sisa artikel yang tidak cocok dikelompokkan dengan `AgglomerativeClustering`. Klaster dengan minimal `2` artikel (`NLP_MIN_CLUSTER_SIZE`) membentuk topik baru berlabel 2 kata kunci TF-IDF teratas (`topik_YYYYMMDD_NNN`).
5. **Perhitungan Skor & Statistik Harian (`TrendCalculator`):**
   - Menghitung `trend_score`, `velocity`, `portal_count` pada koleksi `topics`.
   - Menghitung Gold Layer `topic_daily_stats` per `(topic_id, date)`:
     - **`v_24h`:** jumlah artikel topik dalam 24 jam terakhir.
     - **`baseline_7d` & `baseline_14d`:** rata-rata volume harian (*Simple Moving Average*) dari 7 hari dan 14 hari sebelumnya.
     - **`growth_rate` (Laplace Smoothing):**
       $$\text{Growth Rate (\%)} = \frac{V_{24h} - \text{baseline\_7d}}{\text{baseline\_7d} + 1.0} \times 100\%$$
     - **Kriteria `is_trending`:**
       $$\text{is\_trending} = (\text{Growth Rate} \ge 50.0\%) \land (V_{24h} \ge 5)$$

### Tahap 3 — Serving Layer (`src/database/repository.py` & `src/api/`)
FastAPI (`src/api/main.py` & `src/api/routes.py`) menyediakan endpoint JSON berbasis Pydantic:
- **`GET /api/trends?window=24h|7d|14d&limit=20`:**
  - **`24h`:** menilai status trending **hari terbaru** (`is_trending` pakai `$first`), diurutkan berdasarkan `is_trending` ↓, `growth_rate` ↓, `window_volume` ↓.
  - **`7d` & `14d`:** menilai apakah topik **pernah trending minimal 1 hari** dalam jendela 7 atau 14 hari terakhir (`is_trending` pakai `$max`), menghitung `trending_days` dan `peak_growth_rate`, lalu diurutkan seragam berdasarkan `is_trending` ↓, `trending_days` ↓, `peak_growth_rate` ↓, `article_count` ↓.
- **`GET /api/topics/{topic_id}/articles?limit=50..200`:** Mengembalikan seluruh artikel milik suatu topik (terbaru lebih dulu).
- **`GET /api/topics/{topic_id}/history?days=14`:** Mengembalikan riwayat metrik harian topik hingga 90 hari terakhir.
- **`GET /api/stats/summary`:** Mengembalikan ringkasan global (total artikel, unassigned, total/active/archived topik, jumlah trending terkini, breakdown persentase per portal).
- **`GET /health`:** Mengecek status service dan konektivitas MongoDB.

### Tahap 4 — Presentation Layer (`src/dashboard/`)
Dashboard Django (`http://localhost:8000`) menggabungkan data real-time dari **FastAPI** dan query harian dari **MongoDB**:
1. **`01 / TREN BERKESINAMBUNGAN`:**
   - Memanggil FastAPI `/api/trends?window=7d&limit=5`, `/api/trends?window=14d&limit=5`, dan `/api/stats/summary` melalui `monitor/api_client.py` (dengan fallback otomatis ke MongoDB jika API tak terjangkau).
   - Menampilkan maksimal **5 topik trending** untuk jendela 7 hari dan 14 hari secara berkesinambungan (tidak terpengaruh perubahan filter tanggal maupun media).
   - Mengklik kartu topik mana pun akan membuka halaman detail (`/topics/<id>/?date=...&window=all`) yang memanggil `/api/topics/{id}/articles?limit=200` untuk menampilkan **seluruh artikel** topik tersebut.
2. **`02 / FILTER` – `05 / TOPIK`:**
   - Filter tanggal (UTC) dan media bekerja via **AJAX fragment** (`overview.js`) tanpa reload halaman penuh.
   - Menampilkan 4 **Kartu KPI** (*Artikel*, *Topik terliput*, *Media terkait topik*, *Topik trending*), **Grafik 7 Hari** (Canvas), dan tabel **Peringkat Topik** lengkap dengan nomor peringkat (`#1`, `#2`, ...), highlight baris trending, dan badge `TRENDING`.
   - Waktu pembaruan artikel ditampilkan dalam **UTC dan WIB** (`14 Dec 2026 04:31 UTC · 11:31 WIB`), ditambah jam live **WIB / JAKARTA** di header dan tema **Light / Dark / System**.

---

## 4. Desain Pola Perangkat Lunak (*Design Patterns*)

1. **Strategy Pattern (`src/ingestion/scrapers/portals/`):** Aturan parsing tiap portal (`DetikStrategy`, `RepublikaStrategy`, `CNBCStrategy`, `KompasStrategy`) terisolasi di kelas masing-masing.
2. **Factory Pattern (`ScraperFactory`):** Memilih kelas strategi berdasarkan nama sumber tanpa `if-elif` berulang di pipeline.
3. **Template Method Pattern (`BasePortalStrategy`):** Mendefinisikan kerangka baku request HTTP, retry, parsing HTML, dan sanitasi output.
4. **Pipes-and-Filters (`NewsIngestionPipeline`):** `Discovery` → `In-Memory Dedup` → `Pre-fetch DB Dedup` → `Detail Scrape` → `Sanitize & Persist`.
5. **Repository Pattern (`NewsRepository` & `NewsDatabaseRepository`):** Memisahkan logika analytics/API dari detail query PyMongo.

---

## 5. Skema Database MongoDB 9.0 & Indeks

| Koleksi | Lapisan | Field Utama | Indeks |
| :--- | :--- | :--- | :--- |
| **`articles`** | Bronze | `url_hash`, `title`, `clean_text`, `url`, `source`, `published_at`, `topic_id`, `created_at` | `url_hash` (unique), `published_at` (-1), `topic_id` (1), `(topic_id, published_at)` |
| **`topics`** | Silver | `topic_id`, `label`, `keywords`, `centroid_vector`, `status`, `article_count`, `first_seen_at`, `last_updated_at`, `trend_score`, `velocity`, `portal_count`, `portals` | `topic_id` (unique), `status` (1), `last_updated_at` (-1), `trend_score` (-1) |
| **`topic_daily_stats`** | Gold | `topic_id`, `date` (`YYYY-MM-DD`), `v_24h`, `baseline_7d`, `baseline_14d`, `growth_rate`, `is_trending`, `created_at` | `(topic_id, date)` (unique), `date` (-1), `is_trending` (1) |
| **`nlp_state`** | State | `state_id`, `terms`, `doc_freqs`, `total_docs`, `max_features`, `ngram_range`, `seen_doc_keys`, `updated_at` | `state_id` (unique) |

---

## 6. Infrastruktur Container & Port (`docker-compose.yml`)

| Service | Container | Port | Deskripsi |
| :--- | :--- | :--- | :--- |
| `mongodb` | `news_mongodb` | `127.0.0.1:27018 -> 27017` | Database MongoDB 9.0 |
| `api` | `news_api` | `8001 -> 8000` | FastAPI backend |
| `dashboard` | `news_dashboard` | `8000 -> 8000` | Django dashboard (`API_BASE_URL=http://api:8000`) |
| `airflow-postgres` | `news_airflow_postgres` | `5432` (internal) | Metadata PostgreSQL 16 untuk Airflow |
| `airflow-apiserver` | `news_airflow_apiserver` | `127.0.0.1:8080 -> 8080` | Web UI & API Airflow |
| `airflow-scheduler` | `news_airflow_scheduler` | - | Scheduler DAG Airflow |
| `airflow-dag-processor` | `news_airflow_dag_processor` | - | Processor DAG Airflow |

---

## 7. Panduan Menjalankan & Menguji

1. **Menjalankan Stack:**
   ```bash
   cd project
   cp .env.example .env
   docker compose up -d --build
   ```
   - Dashboard: `http://localhost:8000`
   - FastAPI Swagger UI: `http://localhost:8001/docs`
   - Airflow UI: `http://127.0.0.1:8080`

2. **Menjalankan Pengujian:**
   ```bash
   # Unit & E2E test ingestion, NLP, repository, dan FastAPI (62 tests)
   ./env/bin/pytest tests/ -v

   # Unit test dashboard Django (12 tests)
   docker compose exec -T dashboard python manage.py test tests -v 2

   # Smoke test integrasi dashboard + MongoDB
   docker compose exec -T dashboard python tests/integration_check.py
   ```
