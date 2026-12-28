# How to run / deploy Process Mining AI — a guide for the AI agent

Audience: an AI coding agent (or a human) asked to **run, verify, or deploy**
this repo. Follow the steps in order. Commands are given for Windows
PowerShell first (this repo's primary dev environment), with POSIX
equivalents where they differ. Always run commands from the repo root
unless a step says otherwise.

## 1. What you are deploying

One local, single-user app made of three processes:

| Process | Command | Addr | Role |
|---|---|---|---|
| Frontend | Vite (React) | http://localhost:5173 | UI only; proxies nothing, calls the API directly by relative `/api` |
| API | Robyn (`api.py`) | http://127.0.0.1:8080 | PM4Py analysis, import wizard, SQLite store, AI orchestration |
| AI sidecar | Bun (`ai-service/server.js`) | http://127.0.0.1:8091 | Embedded OpenCode host; the **only** code that talks to model providers |

Hard rules of the architecture (do not break these when deploying):

- **The app must work with the AI off.** Never require the sidecar, a
  provider key, or a model just to serve the dashboard.
- The sidecar binds `127.0.0.1` only and requires a shared Bearer token
  (`data/ai/token`, created by `scripts/dev.py`). Never expose port 8091.
- The AI only ever sees redacted/capped payloads built by the Python API.
  Do not "fix" a failing AI call by sending raw event logs.
- State lives in three places: **`db/app.db`** (SQLite: import history +
  chat), **`ai-settings.json`** (non-secret AI settings), **`data/ai/`**
  (sidecar token, OpenCode DB/config, sandbox — all gitignored).

## 2. Prerequisites

- Python **3.12** (`.python-version`) and [uv](https://docs.astral.sh/uv/)
- Node 18+ (frontend) and **Bun 1.3+** (AI sidecar)
- Optional: an OpenCode provider credential (`opencode auth login` or a key
  pasted in Settings) — only needed if you want live AI answers.

Check:

```powershell
uv --version; python --version; bun --version; node --version
```

## 3. First-time setup (dependency install)

Run once per machine, and again after `git pull` if lockfiles changed:

```powershell
uv sync                              # main API env (pandas, pm4py, robyn, …)
uv sync --project python-use         # isolated AI run_python env (numpy, pandas, polars, scipy, scikit-learn, statsmodels, networkx)
cd frontend; npm install; cd ..
cd ai-service; bun install; cd ..
```

- `python-use/` is a dependency-only uv project (`package = false`):
  `uv sync --project python-use` creates `python-use/.venv`. Without it the
  app still runs; only the AI's `run_python` tool reports it missing.
- The SQLite database needs **no setup step**: `db/app.db` and its schema
  are created automatically on first API start (see §7).

## 4. Run it (development — the normal case)

One command starts all three processes and cleans up child trees on Ctrl+C:

```powershell
uv run python scripts/dev.py
```

Then open **http://localhost:5173**. Expected console lines:
`AI sidecar listening at http://127.0.0.1:8091`, Robyn
`Starting server at http://127.0.0.1:8080`, Vite `ready … http://localhost:5173/`.

### Verify the deployment (do this every time, in order)

```powershell
# 1. Frontend serves
(Invoke-WebRequest http://localhost:5173/ -UseBasicParsing).StatusCode        # → 200
# 2. API healthy
(Invoke-WebRequest http://127.0.0.1:8080/api/health -UseBasicParsing).Content # → {"status":"ok",...}
# 3. AI sidecar reachable + host ready (may take ~10–45 s after cold start
#    while the OpenCode host warms up — that is normal, not a failure)
(Invoke-WebRequest http://127.0.0.1:8080/api/ai/status -UseBasicParsing).Content
#    → {"enabled":...,"sidecar_reachable":true,"sidecar_ready":true,...}
# 4. SQLite store works: create + list a chat conversation
#    (PowerShell: use a JSON body; the /api/chat/* routes are POST-with-body)
$body = @{ analysis_id = "an_sample" } | ConvertTo-Json
(Invoke-WebRequest http://127.0.0.1:8080/api/chat/conversations -Method Post -ContentType application/json -Body $body -UseBasicParsing).Content
```

POSIX equivalents: replace the `Invoke-WebRequest` lines with
`curl -s http://localhost:5173/`, `curl -s http://127.0.0.1:8080/api/health`,
`curl -s http://127.0.0.1:8080/api/ai/status`, and
`curl -s -X POST http://127.0.0.1:8080/api/chat/conversations -H 'Content-Type: application/json' -d '{"analysis_id":"an_sample"}'`.

### Three-terminal alternative (debugging one process)

```powershell
cd ai-service; bun run server.js        # terminal 1 — sidecar 8091
uv run python api.py                    # terminal 2 — API 8080 (repo root)
cd frontend; npm run dev                # terminal 3 — Vite 5173
```

If you start them yourself, the API and sidecar must share the token in
`data/ai/token`: set `AI_SIDECAR_TOKEN` to its contents in **both** shells
(`scripts/dev.py` does this for you — prefer it). A token mismatch shows up
as `sidecar_reachable:false` in `/api/ai/status` while the sidecar process
looks healthy; re-check the token before debugging anything else.

## 5. Stop it

- `scripts/dev.py`: **Ctrl+C** in its terminal (Windows: `taskkill /T /F` on
  each child tree; POSIX: terminate). Do not kill PIDs one by one unless a
  child is orphaned — check ports 5173/8080/8091 are free afterwards.
- Three-terminal mode: Ctrl+C each terminal.
- Restart after code changes: API and sidecar have no hot-reload — restart
  them. Vite hot-reloads the frontend. SQLite data in `db/app.db` survives
  every restart; in-memory upload/analysis caches do not.

## 6. Deploy beyond dev (production shape)

There is no bundled production server; deploy it as the same three
processes behind your own static hosting/reverse proxy:

1. Build the frontend: `cd frontend; npm run build` → `frontend/dist/`
   (serve that directory statically; it calls relative `/api/...`, so the
   static host and the API must share an origin or be proxied together).
2. Run the API with `uv run python api.py` on the host (binds 127.0.0.1) —
   or from the repo root with your process manager of choice.
3. Run the sidecar only if AI is wanted: `cd ai-service; bun run server.js`.
   Keep it loopback-only (it enforces a Bearer token, but defense in depth:
   never tunnel 8091).
4. Keep these writable by the service account: `db/` (SQLite + WAL),
   `data/ai/` (token, OpenCode DB), `ai-settings.json` location, and
   `python-use/.venv` (created at install time).
5. Back up `db/app.db` (stop the API or copy all of `app.db`,
   `app.db-wal`, `app.db-shm` together) plus `ai-settings.json` if you care
   about the saved provider/model choice. Provider keys are **not** in
   these files — they live in OpenCode's credential store (`data/ai/
   opencode.db` / your OpenCode auth); treat that store as secret material.
6. Env overrides: `APP_DB_PATH` (SQLite location, default `db/app.db`),
   `AI_SIDECAR_TOKEN` / `AI_TOKEN_FILE`, `AI_SIDECAR_URL`,
   `AI_SIDECAR_PORT`, `AI_SETTINGS_PATH`, `PYTHON_USE_PYTHON`.

Updating a deployment: `git pull` → re-run §3 installs if `uv.lock`,
`python-use/uv.lock`, `frontend/package.json`, or `ai-service/package.json`
changed → restart API + sidecar → re-run the §4 verification block.
SQLite schema changes are additive `CREATE TABLE IF NOT EXISTS` in
`appdb.py`; there is no migration framework — if you change a table shape,
write the upgrade in that same spirit and test against a copy of the old DB.

## 7. Data map (what lives where)

| Path | Contents | Commit? |
|---|---|---|
| `db/app.db` (+ `-wal`/`-shm`) | SQLite: `import_history` (metadata + analysis JSON, newest 20 kept), `chat_conversations`, `chat_messages` (incl. tool-call JSON) | **No** — gitignored; `db/.gitkeep` keeps the dir |
| `ai-settings.json` | Non-secret AI settings (enabled, provider/model, sharing level) | No |
| `data/ai/` | Sidecar token, OpenCode SQLite DB + clean config home, empty sandbox | No |
| `python-use/.venv/` | Isolated env for the AI `run_python` tool | No (recreate via §3) |
| `frontend/dist/` | Production build output | No |

Chat/history endpoints (all POST with JSON body, enforced `Content-Type`):
list/create/get/delete under `/api/chat/conversations*`, send a turn with
`POST /api/chat/send` (polls via `/api/ai/job`), import history under
`/api/import/history*`. The legacy stateless `POST /api/ai/chat`
(`{analysis_id, messages}`) still works.

## 8. Troubleshooting (symptom → first move)

- **`sidecar_reachable:false` but sidecar process runs** → token mismatch
  (§4) or sidecar still warming up. Wait 45 s, re-check `/api/ai/status`;
  if still false, compare `AI_SIDECAR_TOKEN` in both processes.
- **`sidecar_ready:false` indefinitely** → OpenCode host failed to init;
  check the sidecar console for `OpenCode host init failed`. The app itself
  keeps working with AI off — say so, don't block on it.
- **Port already in use (5173/8080/8091)** → a previous run is still alive.
  Find and stop it (§5); never just switch ports without checking the
  token/proxy assumptions.
- **AI answers error “AI is off / no provider or model”** → expected until
  a provider key + model are configured in Settings (`?view=settings`) and
  a real model call is allowed. The rule-based dashboard works regardless.
- **`run_python` says `python-use/.venv is missing`** → run
  `uv sync --project python-use` (§3), then restart the sidecar.
- **History link `?upload=…` shows “no longer in history”** → the entry was
  cleared (History → Clear history) or pruned (only the newest 20 imports
  are kept). Re-upload; do not chase the old UUID.
- **Chat thread empty after an API restart** → messages are in `db/app.db`;
  if the file was deleted/replaced the thread is gone (by design). Check
  `APP_DB_PATH` points at the same file across restarts.
- **Frontend loads but every API call fails** → you are probably opening
  the static build from a different origin than the API, or Vite/API fell
  over. Check §4 steps 1–2 from the same machine.

## 9. Tests (run before claiming a deploy is healthy)

```powershell
uv run python -m unittest discover -s tests -v   # backend (255 tests)
cd ai-service; bun test                          # sidecar tools/permissions
cd frontend; npm run build                       # frontend compiles
```

No real model calls happen in tests (a fake sidecar is used). A live model
sanity check is the Settings → **Test connection** button, which makes one
tiny real call — only press it when the user intended a live check.
