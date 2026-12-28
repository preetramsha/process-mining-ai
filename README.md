# Process Mining AI

**Understand how work actually flows.** Drop in an event log (CSV, Excel, or XES) and get a discovered process map, its bottlenecks, variants, and case timings — plus an optional AI analyst that explains the findings and answers questions about your log in a chat.

![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-6-646CFF?logo=vite&logoColor=white)
![Bun](https://img.shields.io/badge/Bun-sidecar-000000?logo=bun&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-db%2Fapp.db-003B57?logo=sqlite&logoColor=white)

> **Code computes, AI chooses, you approve.** Deterministic code (PM4Py) computes every figure; the AI only picks which charts matter and explains them. The app is **fully usable with AI off** — the default.

![Dashboard with AI insights](docs/screenshots/dashboard.png)

## Highlights

- **Process discovery** — directly-follows graph, process tree, variants, bottlenecks, and case tables from any event log, with an import wizard that maps columns, previews fixes, and suggests data-quality repairs.
- **Rule-based insights with AI off** — a local facts engine (waits, rework, variants, segments, data quality) drives a smart dashboard plan even with no model configured.
- **Optional AI analyst** — bring your own provider key/model; the AI plans the dashboard, answers questions with cited facts, and suggests import fixes. Every AI figure is rendered from computed fact metrics, never from model-invented numbers.
- **Chat with visible tool calls** — persistent per-analysis conversations (stored in SQLite) where the analyst can inspect facts and run **sandboxed Python calculations** (`run_python` in an isolated uv venv: numpy, pandas, polars, scipy, scikit-learn, statsmodels, networkx). Every tool call expands to show its input and result.
- **Privacy by levels** — what leaves your machine is your choice: aggregates only (default; cases are aliased), aggregates + ticked low-cardinality categories, or a capped sample of ticked columns. Personal/free-text columns and raw case IDs never leave at levels 1–2.
- **Persistent history** — recent imports and chat threads live in a local SQLite database (`db/app.db`), so your history and `?upload=<uuid>` links survive restarts.

![Chat](docs/screenshots/chat.png)

## Quick start

Prerequisites: Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 18+, [Bun](https://bun.sh) (for the AI sidecar).

```powershell
# Windows (PowerShell) — from the repo root, once:
uv sync
uv sync --project python-use   # isolated venv for the AI's run_python tool
cd frontend; npm install; cd ..
cd ai-service; bun install; cd ..

# Then start everything (sidecar + API + frontend) with one command:
uv run python scripts/dev.py
```

```bash
# macOS/Linux — same thing:
uv sync
uv sync --project python-use
(cd frontend && npm install)
(cd ai-service && bun install)
uv run python scripts/dev.py
```

Open **http://localhost:5173** — a sample log is pre-loaded, so you can explore the dashboard immediately. Upload your own log with **Upload event log** (or drag-and-drop it onto the page).

Prefer separate terminals? `cd ai-service && bun run server.js`, `uv run python api.py`, and `cd frontend && npm run dev` are equivalent — see **[how-to-deploy-run.md](how-to-deploy-run.md)** for the full run/deploy/troubleshooting guide.

## How it works

```mermaid
flowchart LR
    U[You · browser] -->|React 19 + Vite| F[Frontend<br/>localhost:5173]
    F -->|/api| A[Robyn API · api.py<br/>127.0.0.1:8080]
    A --> P[PM4Py discovery<br/>+ facts engine]
    A --> DB[(SQLite · db/app.db<br/>history + chat)]
    A -->|shared token| S[Bun sidecar · ai-service<br/>127.0.0.1:8091]
    S --> M[Your model provider]
    S -->|run_python sandbox| PY[python-use venv<br/>numpy · pandas · scipy …]
```

1. **Facts first.** Every analysis computes deterministic facts locally (edge waits, variant shares, rework loops, segments, data-quality issues) in `ai/facts.py`.
2. **A plan next.** A rule-based planner (and optionally the AI) chooses which charts to show, in what order, and which findings to highlight — the backend enforces "hide when" rules itself.
3. **AI explains, code proves.** AI answers must cite fact ids, and every number in the UI is rendered from fact metrics — the model cannot invent figures, activities, or cases. Invalid AI output is retried once with the validation errors, then falls back to the rule-based plan.

### The AI layer, safely

- **Off by default.** Nothing calls a model until you enable AI in Settings and ask explicitly (auto-generate is also off by default).
- **Token-protected loopback sidecar.** The Bun sidecar binds `127.0.0.1`, requires a shared secret token, runs in an empty sandbox with a clean config home, and denies every built-in tool (shell, files, web, subagents). The only tools are bounded, read-only process-mining tools plus the screened, audit-sandboxed `run_python`.
- **Your keys stay yours.** Provider API keys live only in the embedded host's credential store — never logged, cached in the app, or returned to the browser (only the last 4 characters are shown).
- **Provenance on screen.** AI content is labelled “AI-generated, check before acting” with provider/model, generation time, and token usage/cost when available.

### Data sharing levels

| Level | What is sent to the model |
|---|---|
| 1 · Aggregates (default) | Activity names, edges, variants, counts, durations, attribute names; cases aliased (`case_001`) |
| 2 · + Categories | Also values of low-cardinality columns you tick (≤20 distinct values, PII-checked) |
| 3 · Sample rows | Up to 20 raw rows (max 50) from columns you tick — with a clear warning |

Settings → **Preview what will be sent** shows the exact redacted payload for the current analysis before anything is sent.

## Using it

- **Dashboard** (`?view=` absent) — AI view (insights, plan-driven charts, “Ask this process”) or Classic view; toggle is remembered per browser.
- **Chat** (`?view=chat`) — multi-turn conversation per analysis with live, expandable tool calls and a Stop button. The analyst can run sandboxed Python over the same redacted context when a calculation helps.
- **History** (`?view=history`) — recent imports from the SQLite store; reopening one restores its analysis without re-processing, and each row copies a bookmarkable `?upload=<uuid>` link.
- **Settings** (`?view=settings`) — enable AI, connect a provider (API key or CLI OAuth), pick a model, tune behaviour (timeout, agent steps, sharing level), and test the connection with one tiny real call.

<details>
<summary><b>Full reference</b> — endpoints, environment, commands, layout</summary>

### Commands

| Command | Effect |
|---|---|
| `uv run python scripts/dev.py` | Start sidecar + API + Vite together |
| `uv run python api.py` | Robyn API on `127.0.0.1:8080` |
| `cd ai-service && bun run server.js` | AI sidecar on `127.0.0.1:8091` |
| `cd frontend && npm run dev` | Vite dev server on `:5173` (proxies `/api`) |
| `cd frontend && npm run build` | Production build → `frontend/dist/` |
| `uv run python -m unittest discover -s tests -v` | Backend tests (255; no real model calls — fake sidecar) |
| `cd ai-service && bun test` | Sidecar tool/permission tests (22) |
| `uv run python process_mining.py` | Standalone discovery demo script |

### API endpoints (AI)

All `/api/ai/*` POSTs require JSON + an allowed/absent `Origin`. Blocking sidecar calls run in worker threads, so health checks and imports stay responsive during slow model calls.

| Method & path | Purpose |
|---|---|
| `GET /api/ai/status` | Enabled, sidecar reachable/ready, selected provider/model, timeout |
| `GET /api/ai/providers` · `POST /api/ai/providers/refresh` | Provider catalog, connection state, safe key metadata, chat models |
| `GET /api/ai/settings` · `POST /api/ai/settings` | Read/save non-secret settings (`ai-settings.json`, written atomically) |
| `POST /api/ai/test` | Tiny real model round trip (latency or readable error) |
| `POST /api/ai/provider-key` | Connect a provider API key via the credential store |
| `POST /api/ai/preview` | Exact redacted payload + size for an analysis |
| `POST /api/ai/plan` · `POST /api/ai/job` · `POST /api/ai/cancel` | Dashboard plan jobs with live step/trace |
| `POST /api/ai/ask` | “Ask about this process” job (validated JSON answer, fact citations) |
| `POST /api/ai/suggest-fixes` | Import-wizard fix suggestions |
| `POST /api/ai/chat` | Stateless chat turn (`{analysis_id, messages}`) with `run_python` available |

Chat conversations persist via `POST /api/chat/conversations` (list), `/create`, `/get`, `/delete`, and `POST /api/chat/send` (append user turn + start job; the runner appends the assistant reply and its tool calls to SQLite on completion).

Analysis responses include an additive `analysis_id` (`an_…`; the sample is `an_sample`). Everything else is unchanged with AI off.

### Configuration

- Timeout: `timeout_seconds: 0` = no timeout (the default); a positive value is forwarded to the sidecar. Test connection keeps a 45 s cap.
- Environment: `APP_DB_PATH` (default `db/app.db`), `AI_SIDECAR_URL`, `AI_SIDECAR_PORT` (8091), `AI_SIDECAR_TOKEN` / `AI_TOKEN_FILE` (`data/ai/token`), `AI_SETTINGS_PATH`, `AI_OPENCODE_DB`, `PYTHON_USE_PYTHON`.
- Runtime state (gitignored): `db/app.db*` (history + chat), `ai-settings.json`, `data/ai/` (sidecar token, host DB, clean config, sandbox), `python-use/.venv/`.

### Project layout

```
api.py / ingestion.py   Robyn API + import pipeline (PM4Py discovery)
appdb.py                SQLite store (db/app.db): import history + chat
ai/                     facts, rule-based plans, redaction, settings, jobs, prompts
ai-service/             Bun sidecar: embedded host + agent tools (only code importing the host SDK)
python-use/             Isolated uv venv for the AI run_python tool (+ audit sandbox)
frontend/               React 19 + Vite + Tailwind v4 (dashboard, chat, settings, wizard)
db/                     Local SQLite database (created on first run)
how-to-deploy-run.md    Step-by-step run/deploy guide (written for AI agents)
allinfo.md              Full codebase map
datasets/               Bundled sample logs (Incident, Insurance, …)
tests/                  Backend test suite (fake sidecar, no real model calls)
scripts/dev.py          One-command dev launcher (all three processes)
```

</details>

## License

This repository does not yet include a license file — add one before distributing. Note that process discovery uses [PM4Py](https://pm4py.org), which is distributed under the AGPL license; see its terms before deploying commercially.
