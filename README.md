# News Trend Monitoring System

Sistem monitoring tren berita Indonesia lintas portal (**Detik**, **Republika**, **CNBC Indonesia**, dan **Kompas**) berbasis Medallion Architecture (`Bronze → Silver → Gold → Serving`), NLP topic clustering TF-IDF inkremental, REST API FastAPI, Django Dashboard + Pipeline Monitor, serta orkestrasi Apache Airflow 3.4.1 dan lightweight fallback scheduler.

---

## Arsitektur Medallion & Alur Sistem

1. **Bronze Layer — Ingestion (`src/ingestion/`):**
   - `NewsIngestionPipeline` (`src/ingestion/pipeline.py`) melakukan dual-channel discovery (RSS feed + web index scraper per portal), URL canonicalization, deduplikasi `url_hash` (SHA-256), pre-fetch filtering terhadap MongoDB, pembersihan HTML (`trafilatura` / BeautifulSoup), dan penyimpanan ke collection `articles` (`topic_id = None`).
   - Setiap siklus eksekusi mencatat status, durasi, dan metrik per portal ke collection `pipeline_runs`.
2. **Silver Layer — NLP Topic Clustering (`src/analytics/`):**
   - `IndonesianTextPreprocessor` (`src/analytics/text_preprocessor.py`) membersihkan suffix judul portal, timestamp Kompas, tagline iklan, serta dateline kota tanpa menghapus entitas lokasi di isi berita, lalu menyaring stopword PySastrawi + `MEDIA_STOPWORDS` (termasuk clickbait fillers dan English function stopwords), menjaga entitas alfanumerik (`G20`, `412EP`) dan akronim huruf kapital, serta menjalankan stemming ber-cache.
   - `IncrementalTfidfVectorizer` (`src/analytics/topic_clusterer.py`) memelihara vocabulary append-only berbasis sparse CSR matrix (`unigram + bigram`, `min_ngram_df=2`, `max_df_ratio=0.60`), melacak `seen_doc_keys` agar singleton tidak dihitung ganda dalam `doc_freqs`, serta mendukung `is_saturated()` dan `rebuild()`.
   - `TopicClusterer` (`src/analytics/topic_clusterer.py`) mencocokkan artikel baru terhadap centroid topik `active` dengan cosine similarity, membentuk topik baru (`topik_YYYYMMDD_NNN`) memakai `AgglomerativeClustering`, lalu menjalankan post-discovery `_merge_similar_groups` dan `_rescue_singletons` dengan pelabelan 2 kata berbasis bigram/akronim.
3. **Gold Layer — Trend Scoring & Daily Stats (`src/analytics/trend_calculator.py`, `src/database/`):**
   - `TrendCalculator` mengarsipkan topik inaktif (`archive_after_hours`), menghitung `velocity`, `portal_count`, exponential recency decay, dan `trend_score` pada collection `topics`.
   - Agregasi harian pada collection `topic_daily_stats` memisahkan rolling 24-hour volume (`v_24h` untuk deteksi spike real-time) dari calendar-day UTC article count (`daily_volume`), serta menghitung `baseline_7d` (SMA-7), `baseline_14d` (SMA-14), `growth_rate` dengan Laplace smoothing, dan flag `is_trending` (`growth_rate >= 50.0` dan `v_24h >= 5`).
4. **Serving Layer — FastAPI & Django Dashboard (`src/api/`, `src/dashboard/`):**
   - **FastAPI (`src/api/`):** Menyediakan endpoint `/health`, `/api/trends` (`window=24h|7d|14d`), `/api/topics/{topic_id}/articles`, `/api/topics/{topic_id}/history`, `/api/stats/summary`, dan `/api/pipeline/live` (snapshot count Medallion, run DAG terakhir, serta jejak per artikel).
   - **Django Monitor UI (`src/dashboard/`):** Halaman Overview `/` (filter tanggal UTC & portal, tren 7 & 14 hari, chart 7 hari, tabel topik + growth, modal detail artikel, Light/Dark/System theme, jam WIB live) dan halaman Pipeline Monitor `/pipeline/` (`LIVE AUTO-SYNC` auto-polling `5s/10s/30s/Off`, status Airflow 3.4 API/Scheduler/DAG Processor + fallback scheduler, pipeline Bronze → Silver → Gold → Serving, section `04 / ALIRAN REALTIME BERITA` berupa stepper 4 tahap per artikel `Bronze → NLP TF-IDF → Klaster Topik → Gold & UI` dengan filter tahap `clustered`/`queued`/`singleton`, preview `PENGELOMPOKAN TOPIK NLP`, kartu DAG `news_ingestion_pipeline` & `news_analytics_pipeline`, saturasi vocabulary NLP, serta riwayat `pipeline_runs` dengan filter DAG/status/trigger).
5. **Orkestrasi (`airflow/dags/`, `src/scheduler.py`):**
   - **Apache Airflow 3.4.1:** Menjalankan DAG `news_ingestion_pipeline` (`AIRFLOW_INGESTION_SCHEDULE`, default `0 * * * *` / setiap 1 jam di menit `:00`) dan `news_analytics_pipeline` (`AIRFLOW_ANALYTICS_SCHEDULE`, default `10 * * * *` / setiap 1 jam di menit `:10`, 10 menit setelah ingestion agar fase cron tidak bergeser) dengan trigger `"airflow"`.
   - **Fallback Scheduler (`src/scheduler.py`):** Threading loop ringan berbasis `INGESTION_INTERVAL_SECONDS` (default `3600` = `1 jam`) dan `ANALYTICS_INTERVAL_SECONDS` (default `4200` = `1 jam 10 menit`) dengan isolasi error per fase dan trigger `"scheduler"` — cocok untuk lokal atau server dengan RAM terbatas (mis. `t3.small`).

---

## Struktur Berkas Utama

| Berkas / Direktori | Peran Utama |
| :--- | :--- |
| `config/settings.py` | Konfigurasi Pydantic `MONGO_*`, HTTP scraper, `NEWS_CONFIGS`, `NLP_*`, dan `TREND_*` |
| `src/ingestion/` | Dual-channel fetcher/scraper per portal (`detik`, `republika`, `cnbc`, `kompas`), `NewsIngestionPipeline` |
| `src/analytics/text_preprocessor.py` | Pembersihan boilerplate, dateline, stopwords (ID + EN + clickbait), stemming cache, akronim |
| `src/analytics/topic_clusterer.py` | Incremental sparse CSR TF-IDF, centroid matching, clustering, cluster merge, singleton rescue |
| `src/analytics/trend_calculator.py` | Stale topic detection, `trend_score`/`velocity`, serta kalkulasi Gold layer `topic_daily_stats` (`v_24h` & `daily_volume`) |
| `src/analytics/pipeline.py` | Orchestrator batch end-to-end `NewsAnalyticsPipeline` + pencatatan `pipeline_runs` |
| `src/analytics/calibration.py` | Sweep kalibrasi offline threshold cosine similarity, n-gram, cohesion, dan inter-cluster similarity |
| `src/database/mongo_client.py` | Singleton PyMongo client dan inisialisasi index (`articles`, `topics`, `topic_daily_stats`, `nlp_state`, `pipeline_runs`) |
| `src/database/repository.py` | Repository layer Bronze/Silver/Gold/Telemetry (`NewsDatabaseRepository`, `NewsRepository`, `PipelineRunRepository`) |
| `src/api/` | FastAPI application (`main.py`, `routes.py`, `schemas.py`) |
| `src/dashboard/` | Django UI (`monitor/`, `components/`, `news_dashboard/`, `Dockerfile` + Gunicorn/WhiteNoise) |
| `src/scheduler.py` | Standalone fallback scheduler (`python -m src.scheduler`) untuk ingestion + analytics periodik |
| `airflow/dags/news_ingestion_dag.py` | Definisi DAG `news_ingestion_pipeline` |
| `airflow/dags/news_analytics_dag.py` | Definisi DAG `news_analytics_pipeline` |
| `Dockerfile` & `docker-compose.yml` | Multi-stage image (`app` & `airflow` Python 3.12), stack MongoDB + API + Dashboard + Airflow 3.4.1 + `--profile fallback` |

---

## Konfigurasi Default (`config/settings.py`)

| Parameter | Nilai Default | Fungsi |
| :--- | :---: | :--- |
| `NLP_SIMILARITY_THRESHOLD` | `0.32` | Ambang batas cosine similarity untuk matching ke topik aktif dan discovery cluster baru |
| `NLP_MIN_CLUSTER_SIZE` | `2` | Jumlah minimum artikel untuk membentuk topik baru |
| `NLP_TOP_KEYWORDS` | `8` | Jumlah keyword representatif yang disimpan pada dokumen topik |
| `NLP_LABEL_KEYWORDS` | `2` | Jumlah keyword penyusun label topik otomatis |
| `NLP_MAX_FEATURES` | `15000` | Kapasitas maksimum ukuran vocabulary TF-IDF inkremental |
| `NLP_TITLE_WEIGHT` | `2.0` | Faktor pengali bobot TF token judul relatif terhadap isi berita (tanpa penggabungan string) |
| `NLP_USE_STEMMING` | `True` | Mengaktifkan stemming PySastrawi dengan in-memory cache |
| `NLP_NGRAM_MAX` | `2` | Ukuran n-gram maksimum (`2` untuk unigram + bigram) |
| `NLP_MIN_NGRAM_DF` | `2` | Minimum document frequency agar bigram masuk vocabulary |
| `NLP_MAX_DF_RATIO` | `0.60` | Ambang maksimum proporsi dokumen (`IDF`-suppression untuk term terlalu umum) |
| `NLP_ENABLE_CLUSTER_MERGE` | `True` | Menggabungkan sub-cluster yang mirip pasca-discovery |
| `NLP_ENABLE_SINGLETON_RESCUE` | `True` | Mencoba assignment ulang artikel singleton ke centroid topik baru/aktif |
| `NLP_VOCAB_REBUILD_RATIO` | `0.95` | Rasio saturasi vocabulary untuk memicu rebuild otomatis dari artikel aktif |
| `NLP_LOOKBACK_HOURS` | `48` | Window waktu penarikan artikel unassigned (`topic_id = None`) |
| `NLP_ARCHIVE_AFTER_HOURS` | `48` | Batas inaktivitas sebelum topik `active` otomatis diarsipkan |
| `TREND_RECENT_WINDOW_HOURS` | `6` | Window terbaru untuk menghitung laju artikel saat ini |
| `TREND_BASELINE_WINDOW_HOURS` | `24` | Window pembanding untuk menghitung akselerasi (`velocity`) topik |

---

## Pembaruan & Optimasi Terbaru

- **Optimasi Pipeline NLP:**
  - Mengubah TF-IDF ke representasi sparse CSR matrix dan decoupling pembobotan judul (`NLP_TITLE_WEIGHT=2.0`) tanpa cross-boundary bigram palsu antara judul dan paragraf pembuka.
  - Menambahkan filter `min_ngram_df=2`, `max_df_ratio=0.60`, ekspansi `NLP_MAX_FEATURES` menjadi `15000`, serta menjaga akronim huruf kapital (`TNI`, `BBM`, `IHSG`) dan entitas alfanumerik (`G20`, `412EP`).
  - Memperluas `MEDIA_STOPWORDS` dengan clickbait fillers serta English function stopwords (`the`, `of`, `and`, `in`, `to`, `for`, dll.) untuk menghilangkan bigram noise seperti `"best of"` / `"of the"`.
  - Menambahkan tahap post-discovery `_merge_similar_groups` dan `_rescue_singletons` yang meningkatkan cohesion klaster dan rasio artikel terklaster.
- **Perbaikan Gold Layer (`daily_volume` vs `v_24h` Double-Counting):**
  - Menambahkan field opsional `daily_volume` (jumlah artikel pada calendar date UTC berjalan) di `TopicDailyStatsDocument`, `TrendCalculator.compute_daily_stats`, dan `TopicHistoryPoint`.
  - `TopicDailyStatsRepository.get_trends()` kini menjumlahkan `daily_volume` (fallback ke `v_24h` hanya jika `daily_volume` belum ada) untuk window `7d` dan `14d`, serta memakai `v_24h` untuk window `24h`. Perhitungan `baseline_7d` / `baseline_14d` pada hari berikutnya ikut memakai `daily_volume` sehingga topik dari kemarin tidak terhitung ganda lintas tengah malam UTC maupun salah menghasilkan `growth_rate = 0%`.
- **Pipeline Monitor UI (`/pipeline/`) & Telemetry (`pipeline_runs`):**
  - Menambahkan tracking `PipelineRunRepository` untuk `NewsIngestionPipeline` dan `NewsAnalyticsPipeline` dengan trigger terpisah (`manual`, `airflow`, `scheduler`).
  - Halaman `/pipeline/` melakukan health probe live terhadap FastAPI (`/health`) dan Airflow 3.4.1 (`/api/v2/monitor/health`), membaca jadwal aktif dari environment variable (`AIRFLOW_INGESTION_SCHEDULE`, `AIRFLOW_ANALYTICS_SCHEDULE`), menampilkan saturasi NLP serta expandable metrics per run, memperbaiki lookup directory DAG lewat helper `_find_dags_dir()` di `src/dashboard/monitor/pipeline_data.py` agar aman pada layout `/app/` di dalam container Docker (tanpa `IndexError` dari `parents[3]`), dan memperbaiki lebar CSS `.orch-item .status-badge` (`align-self: flex-start`) agar badge status tidak melebar penuh.
- **Hardening Docker & Airflow Production:**
  - Menyamakan base image stage `app` pada `Dockerfile` menjadi `python:3.12-slim` (konsisten dengan image `airflow` dan `dashboard`).
  - Menambahkan `gunicorn` + `whitenoise` serta `collectstatic` ke `src/dashboard/Dockerfile` agar Django production serving lebih stabil dan aman dibanding `runserver --insecure`.
  - Mengubah default `AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION` di `docker-compose.yml` menjadi configurable (default `false`) sehingga DAG langsung aktif saat pertama kali dijalankan, serta menjadwalkan `AIRFLOW_INGESTION_SCHEDULE` per `1 jam` (`0 * * * *`) dan `AIRFLOW_ANALYTICS_SCHEDULE` di menit `:10` (`10 * * * *`) dengan interval fallback `src/scheduler.py` `3600s` (`1 jam`) dan `4200s` (`1 jam 10 menit`).
  - Menambahkan service `scheduler` dengan Docker Compose `profiles: ["fallback"]` (`python -m src.scheduler`) untuk deployment server hemat RAM (seperti `t3.small`).
- **Realtime Pipeline Trace & Live API (`/pipeline/`, `/api/pipeline/live`):**
  - Menambahkan kontrol `LIVE AUTO-SYNC` (`5 dtk`, `10 dtk`, `30 dtk`, `Off`, jeda otomatis saat tab tidak aktif, dan mempertahankan rincian run `<details>` yang terbuka) di halaman `/pipeline/`.
  - Menambahkan section `04 / ALIRAN REALTIME BERITA` yang menampilkan ringkasan tahap, filter chip AJAX (`clustered`, `queued`, `singleton`), jejak perjalanan 4 langkah tiap berita (`01 Bronze Ingest` → `02 NLP TF-IDF` → `03 Klaster Topik` → `04 Gold & UI`), tautan topik klaster + kata kunci NLP, preview `PENGELOMPOKAN TOPIK NLP`, serta endpoint `GET /api/pipeline/live`.

---

## Cara Menjalankan

### 1. Mode Lokal (Virtual Environment `.venv` + Fallback Scheduler)

Pastikan MongoDB lokal aktif (sesuaikan `.env`, misalnya `MONGO_URI=mongodb://localhost:27017` dan `MONGO_DB_NAME=news_monitoring_db`), lalu aktifkan tiap komponen:

```powershell
# 1. Jalankan FastAPI Backend (port 8001)
.\.venv\Scripts\uvicorn.exe src.api.main:app --host 127.0.0.1 --port 8001

# 2. Jalankan Django Dashboard (port 8000) dari direktori src/dashboard
cd src\dashboard
..\..\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000 --noreload

# 3. Jalankan Fallback Scheduler (Ingestion & Analytics periodik)
.\.venv\Scripts\python.exe -m src.scheduler
```

Atau eksekusi batch satu kali secara manual:

```powershell
.\.venv\Scripts\python.exe -m src.ingestion.pipeline
.\.venv\Scripts\python.exe -m src.analytics.pipeline
```

### 2. Docker Compose — Full Stack + Airflow 3.4.1 (Server RAM >= 4 GB)

Salin `.env.example` ke `.env`, sesuaikan secret (`DJANGO_SECRET_KEY`, `AIRFLOW_JWT_SECRET`), lalu jalankan:

```bash
docker compose up -d --build
```

- Dashboard UI: `http://localhost:8000` dan `http://localhost:8000/pipeline/`
- FastAPI Docs: `http://localhost:8001/docs`
- Airflow 3.4 UI: `http://localhost:8080`

#### Kredensial Login Airflow 3.4 UI (`SimpleAuthManager`)

Pada `docker-compose.yml`, konfigurasi `AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_USERS: "admin:admin"` menggunakan format **`username:role`** (user `admin` dengan role `admin`), **bukan** `username:password`. Saat `airflow-apiserver` pertama kali menyala, Airflow otomatis membuat password acak ke `/opt/airflow/simple_auth_manager_passwords.json.generated`.

1. **Melihat password `admin` yang dibuat otomatis:**

   ```powershell
   docker compose exec -T airflow-apiserver cat /opt/airflow/simple_auth_manager_passwords.json.generated
   ```

   Atau cari di log startup container:

   ```powershell
   docker compose logs airflow-apiserver | Select-String "Password for user"
   ```

   *(Di bash/Linux gunakan `docker compose logs airflow-apiserver | grep "Password for user"`.)*

2. **Opsional — Membuat password statis custom untuk environment lokal:**
   - Buat file JSON lokal (misalnya `airflow_passwords.json`, pastikan **tidak di-commit** ke Git):
     ```json
     {"admin": "<password-custom-anda>"}
     ```
   - Mount file tersebut read-only ke service `airflow-apiserver` pada `docker-compose.yml` dan arahkan `AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_PASSWORDS_FILE`:
     ```yaml
     environment:
       AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_PASSWORDS_FILE: /opt/airflow/simple_auth_manager_passwords.json
     volumes:
       - ./airflow_passwords.json:/opt/airflow/simple_auth_manager_passwords.json:ro
     ```
   - Restart container `docker compose up -d airflow-apiserver`. Untuk deployment production, ganti `SimpleAuthManager` dengan auth manager resmi (misalnya FAB atau Keycloak) serta jangan pernah menyimpan password atau `.env` di repository.

### 3. Docker Compose — Mode Hemat RAM (`--profile fallback`, e.g., EC2 `t3.small`)

Jalankan hanya `mongodb`, `api`, `dashboard`, dan `scheduler` (tanpa PostgreSQL dan 4 container Airflow):

```bash
docker compose --profile fallback up -d --build mongodb api dashboard scheduler
```

---

## Pengujian & Kalibrasi

```powershell
# 1. Compile check seluruh modul Python
.\.venv\Scripts\python.exe -m compileall -q src config airflow tests

# 2. Seluruh unit & integration test (ingestion, NLP clustering, API, scheduler, E2E)
.\.venv\Scripts\pytest.exe -v

# 3. Django Dashboard test suite
cd src\dashboard
..\..\.venv\Scripts\python.exe manage.py test tests

# 4. Dashboard frontend JS test (Node.js)
node src\dashboard\tests\test_clock.cjs
node src\dashboard\tests\test_theme.cjs
node src\dashboard\tests\test_overview_ajax.cjs
node src\dashboard\tests\test_pipeline_ajax.cjs

# 5. Kalibrasi NLP threshold pada sampel MongoDB
.\.venv\Scripts\python.exe -m src.analytics.calibration --mongo --limit 200
```
