# ActiveWatcher Insights

FastAPI + React analytics stack for `activewatcher` event data.

It reads your source database in read-only mode from:

- `~/.local/share/activewatcher/events.sqlite3`

and builds an analytics layer with:

- focus sessions (`time to distraction`)
- app and workspace transition flows
- browser tab categorization (`rule -> local LLM -> manual override`)
- interactive dashboard with ECharts

## Project layout

- `backend/` FastAPI API and DuckDB materialized analytics layer
- `frontend/` React + Vite dashboard

## Backend setup

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e .
uvicorn app.main:app --reload --port 8000
```

### Backend environment variables

- `AW_SOURCE_DB` (default `~/.local/share/activewatcher/events.sqlite3`)
- `AW_ANALYTICS_DB` (default `backend/data/analytics.duckdb`)
- `AW_CLASSIFICATION_RULES` (default `backend/app/classification_rules.json`)
- `AW_TIMEZONE` (default `Europe/Berlin`)
- `AW_REFRESH_INTERVAL_SECONDS` (default `45`)
- `AW_LLM_ENABLED` (default `true`)
- `AW_OLLAMA_BASE_URL` (default `http://localhost:11434`)
- `AW_OLLAMA_MODEL` (default `qwen2.5:7b`)
- `AW_LLM_TIMEOUT_SECONDS` (default `25`)
- `AW_LLM_CONFIDENCE_THRESHOLD` (default `0.55`)
- `AW_CORS_ORIGINS` (default `http://localhost:5173,http://127.0.0.1:5173`)
- `AW_API_KEY` (default empty, disables API key check)

## Frontend setup

```bash
cd frontend
npm install
npm run dev
```

Frontend uses `VITE_API_BASE_URL` (default `http://localhost:8000`) and optional `VITE_API_KEY` for protected endpoints.

## API overview

- `GET /api/meta`
- `GET /api/summary?from&to&step_seconds`
- `GET /api/timeline?from&to&step_seconds`
- `GET /api/focus/sessions?from&to&step_seconds`
- `GET /api/flows/apps?from&to`
- `GET /api/flows/workspaces?from&to`
- `GET /api/tabs/classifications?status=unknown|all|manual|rule|llm`
- `POST /api/tabs/classifications/override`
- `POST /api/llm/classify-pending`
- `POST /api/admin/refresh`

## Notes

- Source DB is never modified.
- Materialized analytics live in `backend/data/analytics.duckdb`.
- LLM classification only runs for `unknown` fingerprints and uses strict JSON output.
