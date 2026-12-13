# Django dashboard

From the repository root, copy `.env.example` to `.env`, set a unique `DJANGO_SECRET_KEY`, then run `docker compose up --build -d` and open `http://localhost:8000`. Compose reads the root `.env` automatically. The dashboard reads MongoDB collections `articles`, `topics`, and optional `topic_daily_stats`. It never writes to them. Dates and the seven-day chart use UTC.

Environment: `MONGO_DB_NAME`, `MONGO_PORT`, `DASHBOARD_PORT`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_SECRET_KEY`, and optional `DJANGO_DEBUG=1`. Compose sets the container's `MONGO_URI` to `mongodb://mongodb:27017`. For local Python, install `src/dashboard/requirements.txt`, export the variables in `.env` to your shell (especially `MONGO_URI=mongodb://localhost:27018`), and run `python src/dashboard/manage.py runserver`.

The active branch has no running API or ingestion/analytics worker. Once those components are integrated, load the real collections to populate this dashboard. Without `topic_daily_stats`, the ranking uses NLP `trend_score` if available; daily growth and trending count remain unavailable.

`components/kpi_cards.py` prepares the four KPI values from query results. `components/charts.py` fills the seven-day volume series, including dates with no articles. The Django template renders the cards and `monitor/static/monitor/chart.js` draws the chart.

The display offers Light, Dark, and System themes. The choice is saved in browser local storage; System follows the device's color preference. The chart redraws when the effective theme changes.
The header clock updates every second in WIB (Asia/Jakarta); article dates, filters, and chart buckets remain in UTC.

Submitting the date/media filter and resetting it fetches a Django HTML fragment, updates the dashboard and chart without a page reload, and keeps the filter in browser history. The form and reset link still work as normal navigation when JavaScript is unavailable.

## Testing the unmerged team snapshots

Run dashboard unit tests and the MongoDB smoke test inside Compose:

```bash
docker compose exec -T dashboard python manage.py test tests
docker compose exec -T dashboard python tests/integration_check.py
```

With Node.js installed locally, run `node src/dashboard/tests/test_theme.cjs` for the theme selector and `node src/dashboard/tests/test_overview_ajax.cjs` for filtering, reset, chart redraw, and browser history.

`tests/integration_docs_check.py` runs the actual ingestion and NLP code from `docs/ingestion` and `docs/nlp` against a disposable MongoDB database, then checks the dashboard query layer. It stubs only the external RSS and article HTTP responses, so it does not make news-site requests. From the repository root, with MongoDB on port 27018:

```bash
python -m pip install --target src/dashboard/.integration-deps pymongo pydantic-settings PySastrawi feedparser trafilatura
python src/dashboard/tests/integration_docs_check.py
```

The script removes its test database after completion. The `.integration-deps` directory is temporary and can be deleted afterward. Airflow scheduling and FastAPI cannot be exercised from the active branch because their runnable services are not present there.
