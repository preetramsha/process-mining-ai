# Process Mining AI

Local, single-user process-mining cockpit: a Robyn + PM4Py backend (`api.py`,
`ingestion.py`), a React 19 + Vite + Tailwind v4 frontend (`frontend/`), and an
optional AI layer (OpenCode V2 embedded host in a Bun sidecar, `ai-service/`,
plus the Python `ai/` package).

The app is **fully usable with AI off** (the default). Code computes facts,
the AI only chooses and explains (`code computes, AI chooses, you approve`).

## Quick start

Prerequisites: Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 18+, and
[Bun](https://bun.sh) for the AI sidecar. Install dependencies once:

```powershell
uv sync
uv sync --project python-use   # AI run_python venv (numpy/pandas/polars/scipy/…)
cd frontend; npm install; cd ..
cd ai-service; bun install; cd ..
```

One command starts all three processes (sidecar, API, Vite) and cleans up
child process trees on Ctrl+C (Windows `taskkill /T /F`, POSIX terminate):

```powershell
uv run python scripts/dev.py
```

Then open **http://localhost:5173**.

Or run three terminals:

```powershell
cd ai-service; bun run server.js     # AI sidecar on 127.0.0.1:8091
uv run python api.py                 # API on 127.0.0.1:8080
cd frontend; npm run dev             # Vite on http://localhost:5173
```

If the sidecar is not running the app still works; Settings shows
**AI unavailable** and AI endpoints return a readable error. Analysis, import
and rule-based dashboard plans still work with AI off.

## AI settings (gear button in the header, `?view=settings`, keeps `?upload=`)

1. **AI** — enable toggle, **off by default**.
2. **Provider** — live providers/connection state from OpenCode. Paste an API
   key for the selected provider (stored only in OpenCode's credential store;
   never logged, cached or returned — only last four characters are shown), or
   use the OpenCode CLI for OAuth/other credential methods, then **Refresh
   models**:
   ```powershell
   opencode auth login
   opencode auth list
   ```
3. **Model** — searchable list of chat models for the chosen provider;
   tool-call support is marked when the OpenCode API reports it (structured
   output is not reported by this API).
4. **Behaviour** — auto-generate after each analysis (off by default), timeout
   seconds (`0` = no timeout / infinite, the default), maximum agent steps
   (default 8). The model is only called automatically when AI is enabled **and**
   auto-generate is on; explicit clicks always require AI enabled.
5. **Data sharing** — see below; "Preview what will be sent" shows the exact
   redacted payload for the current analysis.
6. **Test connection** — one tiny real model call; shows latency, reply,
   tokens/cost or a readable error.

Non-secret settings live in gitignored `ai-settings.json` (written atomically).
Runtime data lives in gitignored `data/ai/` (sidecar SQLite DB, clean OpenCode
config home, empty session sandbox, shared random token). API keys live only
in OpenCode's credential store and are never returned to the browser.

Environment variables: `AI_SIDECAR_URL` (default `http://127.0.0.1:8091`),
`AI_SIDECAR_PORT` (sidecar bind port, default `8091`), `AI_SIDECAR_TOKEN`
(shared token; otherwise read/created at `data/ai/token`, mode 0600),
`AI_TOKEN_FILE`, `AI_SETTINGS_PATH`, `AI_OPENCODE_DB`, `AI_SIDECAR_URL`.

## What the AI layer does

### Facts → rule-based plan → AI plan (dashboard)

Every analysis gets a stable `analysis_id` (`an_…`; the sample is `an_sample`)
and a bounded server-side lookup storing the analysis, deterministic **facts**
and a small local sample for level-3 sharing. The browser never posts an
analysis back.

`ai/facts.py` computes event-level facts from the DataFrame: waits (average,
median, p90, total per edge), variants (main path share, long tail, slow
variants), rework (repeated activities, self-loops, back-and-forth loops),
endings (unexpected starts/ends, unfinished cases), duration distribution and
outliers, volume spikes/gaps (only with enough dates), per-case-attribute
segments (minimum group size), resources (only when a resource column exists;
resource names never enter facts), and data quality (duplicates, identical
timestamps, missing values, excluded/invalid/out-of-order rows).

`ai/plan.py` holds the shared 7-chart catalog and the **rule-based plan**
builder. The backend applies "hide when" rules itself, so the dashboard adapts
even with AI off. AI plans must pass strict validation (`ai/schemas.py`):
schema/limits, no digits in ANY human text, markup stripped, unknown chart/fact
ids and refs dropped, `min_frequency` clamped. Invalid output gets one retry
with the validation errors, then falls back to the rule-based plan. All
figures shown in insight cards are rendered from fact metrics (`duration.js`).

Plans are cached in a bounded LRU keyed by facts hash + provider + model +
sharing level/options + prompt version. Duplicate requests for the same key do
not call the model twice.

Dashboard: **AI insights** panel at the top (headline, summary, severity
highlight cards, caveats, follow-up questions), plan-ordered/sized charts with
a "why this chart" tooltip, and **More charts** for hidden charts. Clicking a
highlight scrolls to and emphasises the diagram node/edge (reusing selection
and `hl-path` styles; refs mapped to `n0…`/`e0…` ids), variant row, or case
rows. Diagram presets from the plan apply **once**; manual toolbar changes are
never overwritten; **Reset to default** restores classic defaults. Toggle
between **AI view** and **Classic view** (remembered per viewer). States:
not configured (link to Settings), analysing with current step/trace and
Cancel, done, failed with Retry; stale results from another log are cancelled
or ignored. AI content is labelled "AI-generated, check before acting" and
shows provider/model, generation time, token usage/cost when available.

### Privacy and security

1. **Aggregates (default):** activity names, edges, variants, counts,
   durations, attribute names; cases use aliases (`case_001`) mapped back
   locally.
2. **Aggregates plus categories:** also values of ticked low-cardinality
   columns (≤20 distinct values) that pass PII/free-text checks.
3. **Sample rows:** up to 20 (max 50) rows from ticked columns only, with a
   clear warning.

Personal/free-text/identifier-like columns (bundled Reporter, Resolver, Short
Description, claimant_name, agent_name, adjuster_name, emails, etc.) and raw
case IDs are never sent at levels 1 or 2. Payloads are capped (activities,
edges, variants, attributes, facts, sample rows/columns) with explicit
`meta.truncated` counts.

The sidecar (`ai-service/`, the only code importing OpenCode
`@opencode/sdk`/`@opencode/plugin` 2.6.7) binds `127.0.0.1`, requires the
shared Bearer token on every request, runs in an empty dedicated sandbox
directory with a clean `XDG_CONFIG_HOME` (no project/global MCP servers or
plugins), denies every built-in tool (shell, file read/write/edit, web,
subagents, etc.), force-denies unknown permission evaluations, and auto-rejects
any permission request. Sessions are removed after use (the SQLite session
tables are empty afterwards). State-changing AI endpoints require
`Content-Type: application/json` and reject unexpected `Origin` headers with a
JSON error. Prompts/responses are not logged unless debug logging is enabled;
the sidecar logs only method/path/status/duration.

What OpenCode still stores on disk: the sidecar SQLite DB `data/ai/opencode.db`
(plus WAL/SHM; holds schema/projects/KV and any credentials imported from the
global OpenCode auth/created in Settings), the clean config folder
`data/ai/opencode-config`, the empty `data/ai/sandbox`, the token file
`data/ai/token`, and OpenCode's global data dir `~/.local/share/opencode`
(existing CLI `auth.json`, `opencode.db`, logs/storage). Session rows are
deleted after each request.

### AI-assisted fixes in the import wizard

Suggestions are cards with what, why, confidence, affected row count, before
and after preview, Accept/Dismiss; **Accept all** covers one type at a time and
nothing is preselected. Accepted fixes use the existing `row_fixes` /
`excluded_rows` / `excluded_columns` paths; server validation remains
authority, and accepted suggestions are recorded in `import.ai_fixes` with
`ai_suggested`, `source` (`ai` or `rule_based`) and model metadata.
Entering a wizard step auto-loads **rule-based** candidates without calling a
model unless auto-generate is on; the explicit **Refresh suggestions** button
requests AI enrichment even when auto-generate is off.

- Preview: delimiter suggestion from the **header line only**.
- Mapping: role suggestions (column must exist; never case-id/timestamp roles)
  and exclude-column suggestions for personal/free-text columns.
- Review: fill blank Activity only for `fixable_activity` rows using values
  already in the file and showing the case's neighbouring events; exclude rows
  only when they cannot be fixed; merge near-duplicate activity names.
- Activity merging adds `activity_aliases` to `validate()`/`normalize()`, is
  included in every cache key, never mutates the stored DataFrame, is undoable,
  and is applied through the accepted `activity_aliases` request field.
- The API returns at most the first 100 invalid rows; the UI states that
  explicitly. AI only rewrites `why`/confidence for existing candidate ids and
  never invents values, rows, types or case-id/timestamp fixes.
- Verified on the Incident log: INC0305 (file row 2336) gets a blank-Activity
  suggestion from its neighbouring events ("Ticket assigned to level 1
  support") with before/after and neighbour context.

### Agentic investigation and "Ask about this process"

Plan generation uses a bounded agent loop (OpenCode plugin tools, prompt
`ai/prompts/plan_v2.txt`) with `max_agent_steps` enforced; cancellation aborts
the OpenCode session and removes it. Read-only tools bound to one analysis:
`list_facts(type)`, `get_fact(id)`, `get_edge_stats(source,target)`,
`get_variant(variant_id)`, `compare_variants(a,b)`,
`get_case_summary(case_alias)`, `segment(attribute,metric)`, `submit_plan(plan)`.
Inputs are validated, outputs size-capped, and all tool data comes from the
redacted/capped tool context (aliases only; no raw case ids or personal names).
Steps/trace ("Comparing variants…", "Inspecting a case…", etc.) are visible
live in the AI insights panel and Ask panel.

"Ask about this process" asks a question about the current analysis; answers
are validated JSON, cite fact ids (shown as chips; clicking highlights the
fact), can offer **Show on diagram** (validated node/edge refs), and say when
the data cannot answer. The same cancellation and step limits apply.

## API endpoints (new)

All `/api/ai/*` POSTs require JSON + allowed/absent Origin. Blocking sidecar
calls run in worker threads so `/api/health` and imports stay responsive during
slow model calls (verified with a slow fake sidecar and a 15–29 s real plan).

| Method & path | Purpose |
|---|---|
| `GET /api/ai/status` | enabled, sidecar reachable/ready, selected provider/model, timeout |
| `GET /api/ai/providers` | providers, connection state, safe key metadata, chat models |
| `POST /api/ai/providers/refresh` | force refresh catalog |
| `GET /api/ai/settings`, `POST /api/ai/settings` | read/save non-secret settings |
| `POST /api/ai/test` | tiny real model round trip (latency or readable error) |
| `POST /api/ai/provider-key` | connect provider API key via OpenCode credential store |
| `POST /api/ai/preview` | exact redacted payload + size for an analysis |
| `POST /api/ai/plan` | start plan job (`force`, `auto`); rule-based when AI/auto off |
| `POST /api/ai/job` | job state, current step, live trace, result/error |
| `POST /api/ai/cancel` | cancel job and its OpenCode session |
| `POST /api/ai/suggest-fixes` | import fix suggestions for an upload + mapping/options |
| `POST /api/ai/ask` | start "Ask about this process" job |
| `POST /api/ai/chat` | start a Chat turn (history in, plain-text reply; `run_python` available) |

The left-side navbar holds Dashboard / Chat / History / Settings. Chat
(`?view=chat`) is a persistent per-analysis conversation (SQLite-backed,
`db/app.db`, via `POST /api/chat/send` and the conversation endpoints) with
live, expandable tool calls; the AI can also run calculations via the
sandboxed `run_python` tool in the separate `python-use/` uv venv
(`uv sync --project python-use`), over the same redacted tool context.
Import history is likewise persisted in `db/app.db`, so recent uploads and
their `?upload=<uuid>` links survive API restarts. See
`how-to-deploy-run.md` for the full run/deploy guide.

Analysis responses now include a documented additive `analysis_id` field
(`/api/sample`, `/api/analyze`, `/api/import`, `/api/import/history/load`);
everything else in the analysis payload is unchanged with AI off.

## Commands & tests

| Command | Effect |
|---|---|
| `uv run python scripts/dev.py` | Start sidecar + API + Vite together |
| `uv run python api.py` | Robyn API on `127.0.0.1:8080` |
| `cd ai-service && bun run server.js` | OpenCode sidecar on `127.0.0.1:8091` |
| `cd ai-service && bun test` | Sidecar tool/permission tests (22 pass) |
| `cd frontend && npm run dev` | Vite dev server on `:5173` (proxies `/api`) |
| `cd frontend && npm run build` | Production build → `frontend/dist/` |
| `uv run python -m unittest discover -s tests -v` | Backend test suite |
| `uv run python process_mining.py` | Standalone PM4Py demo script |

No real model calls are made in tests: Python tests use a localhost fake
sidecar. Measured on the bundled datasets with `deepseek/deepseek-flash`:
Incident (242,901 rows / 31,588 cases): rule plan valid, real AI plan valid in
22.3 s, payload 44,286 B (43.2 KB), tool trace shown; Insurance (180,000 rows /
30,000 cases): real AI plan valid in 29.2 s, payload 43,245 B (42.2 KB).
Redaction leak checks for planted/bundled personal names, free text and case
IDs at levels 1–2 found none. The real connection test (`deepseek/deepseek-flash`)
replied "OK" in 2.2 s.

## Configuration notes

- Timeout: `timeout_seconds: 0` means **no timeout (infinite)** and is the
  default; a positive value is forwarded to the sidecar/OpenCode session.
  Test connection keeps a 45 s cap so the Settings button cannot hang forever.
- Sidecar request size cap is 2 MB; payloads are capped by redaction (~43–45 KB
  for the bundled logs at levels 1–3; tool context ~72–94 KB).
- Fact computation adds ~9 s to first import of the ~200k-row bundled logs;
  `analyze()` itself is unchanged.
- OpenCode package versions are pinned exactly: `@opencode/sdk@2.6.7`,
  `@opencode/plugin@2.6.7`; requires Bun 1.3+. OAuth/CLI credential management
  uses the separately installed `opencode` CLI (`opencode auth login`).

See `allinfo.md` for the full codebase map.
