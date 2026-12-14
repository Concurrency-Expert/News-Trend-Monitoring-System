# Catatan Perubahan (*Changelog*) — Integrasi Dashboard, API Tren 7d/14d, & Peningkatan UI

Dokumen ini merangkum secara lengkap dan utuh seluruh perubahan yang dilakukan pada repository `project/` di atas branch `feat/ingestion`, sehingga seluruh anggota tim dapat memahami file apa saja yang berubah, alasan teknis di baliknya, serta cara memverifikasinya.

---

## 1. Ringkasan Eksekutif (Masalah Awal → Solusi)

| Masalah Awal | Solusi yang Diimplementasikan |
| :--- | :--- |
| Dashboard Django hanya membaca MongoDB langsung dan belum memanggil REST API FastAPI (`src/api`). | Menambahkan `monitor/api_client.py` dan menghubungkan dashboard ke `/api/trends`, `/api/stats/summary`, `/api/topics/{id}/articles`, dan `/api/topics/{id}/history` (dengan fallback aman ke MongoDB bila API mati). |
| Belum ada tampilan tren **7 hari** dan **14 hari** yang berkesinambungan (independen dari filter tanggal/media harian). | Menambahkan section **`01 / TREN BERKESINAMBUNGAN`** di paling atas (di atas Filter) yang selalu menampilkan Top 5 topik trending 7 hari & 14 hari tanpa terpengaruh filter harian. |
| Di `GET /api/trends`, jendela `7d` & `14d` memakai `$first` pada `is_trending` dan `growth_rate`, sehingga hasilnya sama persis dengan `24h` dan topik yang meledak kemarin langsung hilang hari ini (contoh kasus: *RANS Nagita*). | Memperbarui `TopicDailyStatsRepository.get_trends` agar `24h` menilai status hari ini (`$first`), sedangkan `7d` & `14d` menilai apakah topik **pernah trending minimal 1 hari** dalam window (`$max`), menambahkan `trending_days` & `peak_growth_rate`, serta menyamakan urutan ranking `7d` dan `14d`. |
| Mengklik topik dari tren 7/14 hari hanya menampilkan artikel pada 1 tanggal saja. | Mengubah link kartu tren agar mengarah ke `?window=all` dan mengambil **seluruh artikel** topik via `GET /api/topics/{id}/articles?limit=200` (atau query penuh MongoDB bila ≥ 200 / API offline). |
| Tabel `Peringkat topik` belum memiliki nomor ranking, belum menyorot baris trending, dan bisa menempatkan topik non-trending di atas topik trending. | Menambahkan kolom **Peringkat** (`#1`, `#2`, ...), highlight baris `.is-trending-row`, badge **`TRENDING`**, dan mengurutkan topik `is_trending == True` terlebih dahulu. |
| Informasi pembaruan artikel hanya menampilkan waktu **UTC**. | Menambahkan konversi **WIB (UTC+7)** di samping **UTC** (`14 Dec 2026 04:31 UTC · 11:31 WIB`) serta menetapkan `TIME_ZONE = "UTC"` di Django. |

---

## 2. Daftar Lengkap File yang Ditambahkan & Dimodifikasi

Total ada **1 file baru** dan **13 file yang dimodifikasi** di dalam `project/`:

### A. File Baru
1. **`src/dashboard/monitor/api_client.py`**
   - Client HTTP ringan berbasis `urllib.request` & `json` (tanpa menambah dependency baru di `src/dashboard/requirements.txt`).
   - Membaca env `API_BASE_URL` (default `http://localhost:8001`).
   - Menyediakan fungsi:
     - `fetch_trends(window, limit=5)` → `GET /api/trends?window=...&limit=...`
     - `fetch_stats_summary()` → `GET /api/stats/summary`
     - `fetch_topic_history(topic_id, days=14)` → `GET /api/topics/{topic_id}/history?days=...`
     - `fetch_topic_articles(topic_id, limit=200)` → `GET /api/topics/{topic_id}/articles?limit=...`
   - Menangani error jaringan/HTTP/timeout dengan mengembalikan `None` sehingga dashboard bisa melakukan fallback dengan mulus.

### B. Layer Backend API & Data Access (`src/api/` & `src/database/`)
2. **`src/api/schemas.py`**
   - Pada model `TrendTopicItem`, menambahkan 2 field opsional (backward-compatible):
     - `peak_growth_rate: Optional[float] = None`
     - `trending_days: int = Field(default=0, ge=0)`
3. **`src/database/repository.py`**
   - Pada `TopicDailyStatsRepository.get_trends(window, limit)`:
     - **`is_trending`:** untuk `window == "24h"` tetap memakai `{"$first": "$is_trending"}`; untuk `window in ("7d", "14d")` memakai `{"$max": "$is_trending"}` agar topik yang sempat trending dalam 7/14 hari terakhir tetap masuk.
     - **Metrik baru di `$group` & `$project`:** menghitung `peak_growth_rate: {"$max": "$growth_rate"}` dan `trending_days: {"$sum": {"$cond": ["$is_trending", 1, 0]}}`, sambil menjaga `growth_rate: {"$first": "$growth_rate"}` agar kontrak lama tidak rusak.
     - **Sorting (`$sort`):**
       - `24h`: `is_trending` ↓, `growth_rate` ↓, `window_volume` ↓, `topic_id` ↑.
       - `7d` & `14d` (disamakan): `is_trending` ↓, `trending_days` ↓, `peak_growth_rate` ↓, `article_count` ↓, `topic_id` ↑.

### C. Layer Dashboard Django (`src/dashboard/`)
4. **`src/dashboard/monitor/data.py`**
   - Menambahkan konstanta `WIB = timezone(timedelta(hours=7))`, helper `_to_wib(dt)` (mengembalikan naive WIB datetime agar aman dari konversi timezone template Django), dan `_parse_iso_utc(value)` untuk parsing timestamp ISO dari FastAPI.
   - Menambahkan `_normalize_trend_items(items, limit=5)` untuk menyaring hanya `is_trending == True` maksimal 5 item dan menormalkan field termasuk `rank`, `peak_growth_rate`, dan `trending_days`.
   - Menambahkan `_query_continuous_trends_fallback(db, window_days, limit=5)` dan `_load_window_trends(...)` yang memanggil FastAPI dulu dan hanya fallback ke agregasi MongoDB (dengan logika identik) jika API tidak terjangkau.
   - Pada `load_overview(day=None, source="")`:
     - Mengurutkan `ranked` berdasarkan `is_trending is True` terlebih dahulu baru `growth`/`score` dan `count`, serta memberi nomor `rank` 1-based.
     - Memanggil `_load_window_trends` untuk `"7d"` dan `"14d"` (independen dari `day` dan `source`) dan `fetch_stats_summary()`.
     - Mengembalikan `latest_wib`, `trends_7d`, `trends_14d`, `trends_source`, dan `api_summary`.
   - Pada `load_topic(topic_id, day, source="", window="")`:
     - Mendukung `window="all"` (memanggil `fetch_topic_articles(canonical_topic_id, limit=200)` atau fallback query MongoDB tanpa filter tanggal) serta `window="7d"`/`"14d"` (rentang 7/14 hari).
     - Memanggil `fetch_topic_history(canonical_topic_id, days=14)` untuk mengisi riwayat 14 hari pada halaman detail topik.
5. **`src/dashboard/monitor/views.py`**
   - Pada `overview`: menambahkan nilai default `trends_7d`, `trends_14d`, `trends_source`, `api_summary`, dan `latest_wib` pada blok error `PyMongoError`.
   - Pada `topic_detail`: membaca query parameter `window` (`"7d"`, `"14d"`, atau `"all"`), meneruskannya ke `load_topic`, dan mengizinkan `day` kosong khusus ketika `window == "all"` (tetap 404 jika tanpa `date` pada akses normal).
6. **`src/dashboard/news_dashboard/settings.py`**
   - Menambahkan `TIME_ZONE = "UTC"` agar Django tidak menggeser objek `datetime` aware UTC ke default `America/Chicago` (UTC-6).
7. **`src/dashboard/monitor/templates/monitor/overview.html`**
   - Memindahkan section **`01 / TREN BERKESINAMBUNGAN`** (*Topik trending 7 & 14 hari terakhir*) ke atas **`02 / FILTER`** (indeks section berurut `01` s.d. `05`).
   - Menghapus kalimat penjelasan panjang di bawah judul tren, menghapus tag `BERKESINAMBUNGAN · FASTAPI /API/TRENDS`, dan menghapus teks `"12 topik trending terkini"` di ringkasan API global.
   - Membungkus seluruh area tiap kartu tren dalam `<a class="trend-item-link" ...>` yang mengarah ke `/topics/<id>/?date=YYYY-MM-DD&window=all` (memakai `{% with day_str=day|date:'Y-m-d' %}` agar `item.date` string tidak dikosongkan oleh filter `|date`).
   - Menyeragamkan isi metrik kartu `7 Hari` dan `14 Hari` (`+% puncak`, `hari trending`, `total artikel`).
   - Menambahkan kolom `Peringkat` (`#1`, `#2`, ...), kelas `.is-trending-row`, dan badge `TRENDING` pada tabel `Peringkat topik`.
   - Menambahkan tampilan jam **WIB** di samping **UTC** pada *Artikel Terbaru* (hero) dan *Pembaruan artikel terakhir* (footer).
8. **`src/dashboard/monitor/templates/monitor/topic.html`**
   - Menampilkan keterangan `"Seluruh artikel dalam topik ini"` dan tag `SELURUH ARTIKEL TOPIK` saat dibuka dengan `window=all` (serta keterangan rentang 7/14 hari untuk `7d`/`14d`).
   - Menambahkan panel **Riwayat Tren (Statistik 14 hari terakhir)** dari data `GET /api/topics/{topic_id}/history`.
9. **`src/dashboard/monitor/static/monitor/style.css`**
   - Mengubah `td:not(:first-child)` menjadi `td:not(.topic-cell)` agar teks topik tetap membungkus rapi setelah kolom `Peringkat` ditambahkan di posisi kolom pertama.
   - Menambahkan CSS variabel light/dark mode dan styling untuk `.rank-cell`, `.rank-pill`, `.is-trending-row`, `.trending-badge`, `.continuous-trends-panel`, `.continuous-trends-grid`, `.trend-window-card`, `.trend-item-link` (seluruh kartu clickable), `.api-summary-strip`, `.history-panel`, serta aturan responsif mobile.

### D. Infrastruktur & Konfigurasi (`docker-compose.yml`, `.env.example`)
10. **`docker-compose.yml`**
    - Pada service `dashboard`: menambahkan `API_BASE_URL: http://api:8000` di `environment` dan `api: condition: service_started` di `depends_on`.
11. **`.env.example`**
    - Menambahkan contoh variabel `API_BASE_URL=http://localhost:8001` untuk pengembangan lokal di luar container.

### E. Pengujian (`tests/` & `src/dashboard/tests/`)
12. **`tests/test_e2e_integration.py`**
    - Memperbarui `_InMemoryCollection.aggregate` agar mendukung operator `$max` dan `$cond` di tahap `$group`.
    - Menambahkan assertion `peak_growth_rate` dan `trending_days` pada `test_end_to_end_bronze_silver_gold_to_fastapi_serving`.
13. **`tests/test_api.py`**
    - Memperbarui `test_daily_stats_repository_trends_and_history` untuk memverifikasi `is_trending` (`$first` pada `24h` vs `$max` pada `7d`/`14d`), `peak_growth_rate`, `trending_days`, serta kesamaan `sort_stage` antara `7d` dan `14d`.
14. **`src/dashboard/tests/test_views.py`**
    - Menambahkan dan memperbarui unit test untuk:
      - Urutan layout `01 / TREN BERKESINAMBUNGAN` di atas `02 / FILTER`, hilangnya teks yang dihapus, tampilan `UTC · WIB`, ranking `#1`/`#2`, highlight `.is-trending-row`, dan link `?window=all`.
      - `fetch_trends`, `fetch_stats_summary`, `fetch_topic_history`, dan `fetch_topic_articles`.
      - Fallback MongoDB saat API tidak terjangkau (`_load_window_trends`).
      - Pembatasan max 5 topik berstatus `is_trending=True` (`_normalize_trend_items`).
      - Sorting topik trending di `load_overview` dan pemanggilan `load_topic(..., window="all")`.

---

## 3. Hasil Verifikasi Setelah Semua Perubahan

| Pengujian | Perintah | Hasil |
| :--- | :--- | :--- |
| **Backend / NLP / Ingestion / API Suite** | `./env/bin/pytest tests/ -v` | **62/62 passed** |
| **Dashboard Django Unit Tests** | `docker compose exec -T dashboard python manage.py test tests -v 2` | **12/12 passed** |
| **Dashboard + MongoDB Smoke Test** | `docker compose exec -T dashboard python tests/integration_check.py` | **OK** |
| **Verifikasi Live Endpoint & UI** | `http://localhost:8000/` & `http://api:8000/api/trends` | Urutan Top 5 `7d == 14d`, link `window=all` menampilkan seluruh artikel topik (17 & 20 artikel), tag lama terhapus, waktu `UTC · WIB` tampil benar. |

---

## 4. Catatan Penting untuk Tim

1. **Rebuild Container Setelah Pull:** Karena kode berada di image Docker `api` dan `dashboard`, jalankan `docker compose up -d --build api dashboard` setelah menarik perubahan ini.
2. **Kontrak API Tidak Memutus Kode Lama:** Penambahan `peak_growth_rate` dan `trending_days` pada `TrendTopicItem` bersifat opsional dengan nilai default, sehingga tidak merusak klien atau test yang sudah ada.
3. **Variabel Lingkungan Baru:** Pastikan `.env` lokal memiliki `API_BASE_URL=http://localhost:8001` bila menjalankan Django di luar Docker (`manage.py runserver`).
