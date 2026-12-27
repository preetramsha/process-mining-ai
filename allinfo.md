# Process Mining AI — Complete Codebase Reference (`allinfo.md`)

> **Purpose:** A single, detailed map of *everything* in this repository: structure,
> backend, frontend, API contract, ingestion/validation rules, datasets, tests,
> dependencies, caching, configuration, quirks and limitations.
> **Generated:** 2026-12-28, by reading every first-party source file in the repo.
> **Repo root:** `C:\Users\gamingpc\Desktop\process-mining-ai`
> **Git:** single commit `ac233d0238c3990ccf0d978a16d77afc20d4faf8` — `init`
> (2026-12-28 03:01:30 +0530, author `preetramsha`), **31 tracked files**.
> Vendored/generated trees (`frontend/node_modules/`, `.venv/`, `__pycache__/`,
> `frontend/dist/`) are inventoried but not documented line-by-line.
> This file supersedes nothing — note the tracked `README.md` is **empty (0 bytes)**.

---

## Table of contents

1. [What this app is](#1-what-this-app-is)
2. [Repository tree](#2-repository-tree)
3. [File inventory](#3-file-inventory)
4. [Tech stack & dependencies](#4-tech-stack--dependencies)
5. [Running it](#5-running-it)
6. [Architecture](#6-architecture)
7. [Backend — `api.py` (Robyn HTTP server)](#7-backend--apipy-robyn-http-server)
8. [Backend — `analyze()` payload schema](#8-backend--analyze-payload-schema)
9. [Backend — `ingestion.py` (parse / detect / validate / normalize)](#9-backend--ingestionpy-parse--detect--validate--normalize)
10. [Backend — scripts: `main.py`, `process_mining.py`](#10-backend--scripts-mainpy-process_miningpy)
11. [API reference (all endpoints)](#11-api-reference-all-endpoints)
12. [Frontend — entry & API client](#12-frontend--entry--api-client)
13. [Frontend — `App.jsx` (the cockpit page)](#13-frontend--appjsx-the-cockpit-page)
14. [Frontend — `ImportWizard.jsx` (4-step import)](#14-frontend--importwizardjsx-4-step-import)
15. [Frontend — `ProcessDiagram.jsx` + `processGraph.js`](#15-frontend--processdiagramjsx--processgraphjs)
16. [Frontend — `Charts.jsx` (8 visualisations)](#16-frontend--chartsjsx-8-visualisations)
17. [Frontend — `duration.js` & CSS (`tokens.css`, `base.css`, `index.css`)](#17-frontend--durationjs--css-tokensthemes)
18. [Data flow, end to end](#18-data-flow-end-to-end)
19. [Caching — every cache, where, and how big](#19-caching--every-cache-where-and-how-big)
20. [Bundled datasets](#20-bundled-datasets)
21. [Tests](#21-tests)
22. [Configuration, ports, CORS](#22-configuration-ports-cors)
23. [Design decisions & invariants (the "rules" of this codebase)](#23-design-decisions--invariants)
24. [Known limitations, quirks & risks](#24-known-limitations-quirks--risks)
25. [Troubleshooting](#25-troubleshooting)
26. [Glossary](#26-glossary)
27. [Appendix A — tracked files (git)](#appendix-a--tracked-files-git)
28. [Appendix B — signatures index](#appendix-b--signatures-index)
29. [Appendix C — verification performed](#appendix-c--verification-performed)

---

## 1. What this app is

**Process Mining AI** is a local, single-user web app that:

1. Takes an **event log** (CSV / Excel / XES, or a built-in 5-order sample),
2. Runs **PM4Py process discovery** in Python (directly-follows graph + inductive
   process tree),
3. Computes summary/variant/case/bottleneck metrics, and
4. Renders an interactive dashboard: a Cytoscape process diagram, 8 charts,
   variant & case tables.

The distinctive part is not the discovery (that is one PM4Py call) but the
**import wizard**: uploaded files are parsed, columns are auto-detected and
mapped by the user, every row is validated with exact source-row diagnostics,
invalid rows must be *repaired by hand or explicitly excluded* (nothing is
silently dropped or invented), and out-of-order events are stable-sorted
chronologically. Results are cached at three layers (browser, API preview/
validation, API analysis/history) so re-uploads and reloads are cheap.

There is **no database, no auth, no persistence** — all state lives in the
Robyn process memory and is lost on restart.

---

## 2. Repository tree

```
process-mining-ai/
├── allinfo.md                      ← this file (untracked, newly added)
├── README.md                       (0 bytes, empty)
├── pyproject.toml                  Python project (uv)
├── uv.lock                         Python lockfile (~270 KB, 36 packages)
├── .python-version                 "3.12"
├── .gitignore                      Python artefacts + .venv
├── main.py                         6-line stub ("Hello from process-mining-ai!")
├── process_mining.py               65-line standalone PM4Py demo script
├── ingestion.py                    1,182 lines — parse/detect/validate/normalize
├── api.py                          594 lines — Robyn server + analyze()
├── datasets/
│   ├── Incident_Management_CSV.csv          28,065,706 B · 242,901 data rows · ";"-delimited
│   └── Insurance_claims_event_log (2).csv   32,513,346 B · 180,000 data rows · comma, 14 cols
├── tests/
│   └── test_ingestion_validation.py         419 lines · 21 unittest tests
├── __pycache__/                             (ignored) compiled .pyc (cp312)
├── .venv/                                   (ignored) uv virtualenv
└── frontend/
    ├── index.html                  Vite HTML shell, fonts, <div id="root">
    ├── vite.config.js              React + Tailwind v4 plugins, :5173, /api proxy → :8080
    ├── package.json                12 runtime + 4 dev deps, scripts dev/build/preview
    ├── package-lock.json           npm lock (~110 KB)
    ├── bun.lock                    Bun lock (~49 KB) — both lockfiles are tracked
    ├── .gitignore                  node_modules/ , dist/
    ├── .hallmark/                  design-skill artefacts (see §3)
    │   ├── .gitignore              shots/ before/ before.json before.txt compare.html
    │   ├── preflight.json          (tracked) scanned design findings 2026-12-28
    │   ├── before.json/.txt        (ignored) heavy old-design lint output
    │   └── shots/*.png             (ignored) 5 dev-server screenshots
    ├── dist/                       (ignored) last Vite build: index.html 918 B,
    │                               assets/index-*.css 28,554 B, assets/index-*.js 1,370,672 B
    ├── node_modules/               (ignored) installed deps (cytoscape, d3-*, tailwind…)
    └── src/
        ├── main.jsx                React 19 root + TanStack QueryClientProvider
        ├── App.jsx                 909 lines — the whole cockpit page
        ├── api.js                  190 lines — fetch/XHR client + session caches
        ├── duration.js             57 lines — hours → "1y 10mo" formatting
        ├── index.css               Tailwind v4 import + token/base imports + page chrome
        ├── tokens.css              69 lines — @theme colours/fonts/spacing (dark slate/sky)
        ├── base.css                23 lines — reset/base typography
        └── components/
            ├── ImportWizard.jsx    1,009 lines — 4-step modal import wizard
            ├── ProcessDiagram.jsx  599 lines — Cytoscape DFG viewer + toolbar/minimap/detail card
            ├── processGraph.js     254 lines — graph elements/styles/stats for Cytoscape
            └── Charts.jsx          469 lines — 8 charts (TanStack Charts + Chart.js + canvas)
```

---

## 3. File inventory

| File | Lines | Size (B) | Tracked | Role |
|---|---|---|---|---|
| `api.py` | 594 | 24,266 | ✅ | Robyn server, 9 endpoints, `analyze()`, all server caches |
| `ingestion.py` | 1,182 | 49,789 | ✅ | Parsing, column detection, validation, normalization |
| `main.py` | 6 | 95 | ✅ | uv-scaffold stub; **not** the app entry point |
| `process_mining.py` | 65 | 2,287 | ✅ | Standalone PM4Py demo on hardcoded sample data |
| `tests/test_ingestion_validation.py` | 419 | 19,703 | ✅ | 21 tests: validation, ordering, cache, 250k-row, incident CSV |
| `frontend/src/App.jsx` | 909 | 39,123 | ✅ | Dashboard page (header, panels, tables, history) |
| `frontend/src/components/ImportWizard.jsx` | 1,009 | 45,591 | ✅ | 4-step import modal |
| `frontend/src/components/ProcessDiagram.jsx` | 599 | 22,333 | ✅ | Interactive DFG diagram |
| `frontend/src/components/Charts.jsx` | 469 | 15,645 | ✅ | 7 TanStack/Chart.js charts + canvas case-path preview |
| `frontend/src/components/processGraph.js` | 254 | 8,471 | ✅ | Cytoscape elements/stylesheet/statistics |
| `frontend/src/api.js` | 190 | 6,197 | ✅ | HTTP client + 3 browser session caches |
| `frontend/src/duration.js` | 57 | 1,796 | ✅ | `formatDuration`, `formatDurationShort` |
| `frontend/src/main.jsx` | 15 | 417 | ✅ | Mounts `<App/>` in StrictMode + QueryClient |
| `frontend/src/index.css` | 49 | 1,553 | ✅ | Tailwind import, body/button/scrollbar rules, Hallmark stamp comment |
| `frontend/src/tokens.css` | 69 | 2,119 | ✅ | Design tokens (`@theme static` + `:root` spacing/z-index) |
| `frontend/src/base.css` | 23 | 2,408 | ✅ | Box-sizing, focus, headings, `.container`, reduced-motion |
| `frontend/index.html` | 20 | 820 | ✅ | Title "Process Mining AI: Process Cockpit", theme-color `#020617` |
| `frontend/vite.config.js` | 13 | 284 | ✅ | Plugins react+tailwindcss; port 5173; `/api`→`127.0.0.1:8080` |
| `frontend/package.json` | 31 | 735 | ✅ | `dev`/`build`/`preview` scripts |
| `pyproject.toml` | 12 | 253 | ✅ | name `process-mining-ai` 0.1.0, `requires-python >=3.12` |
| `README.md` | 0 | 0 | ✅ | **Empty** |
| `.python-version` | 1 | 5 | ✅ | `3.12` |
| `.gitignore` (root) | 10 | 109 | ✅ | `__pycache__/ *.py[oc] build/ dist/ wheels/ *.egg-info .venv` |
| `frontend/.gitignore` | 2 | 20 | ✅ | `node_modules/ dist/` |
| `datasets/*.csv` | — | ~60.6 MB total | ✅ | Two large sample logs (see §20) |
| `uv.lock` | — | 269,935 | ✅ | Exact Python deps (36 packages, see §4) |
| `frontend/package-lock.json` | — | 109,762 | ✅ | npm lock |
| `frontend/bun.lock` | — | 48,703 | ✅ | Bun lock (binary/text lock; both managers present) |
| `frontend/.hallmark/preflight.json` | 22 | 1,154 | ✅ | Design audit snapshot (fonts/palette/motion/spacing/framework) |
| `frontend/.hallmark/before.json`, `before.txt` | — | 1,494 / 6,309 | ❌ ignored | Sloplint "before" record: 33 fails, 2 reflex, 2 warns on the *old* design |
| `frontend/.hallmark/shots/*.png` | — | 80–278 KB ×5 | ❌ ignored | Screenshots at 375 / 1280×800 / 1440×900 / 1440-full / 1920×1080 |
| `frontend/dist/assets/index-CB9KYVLl.js` | — | 1,370,672 | ❌ ignored | Last production bundle (Chart.js+Cytoscape heavy) |
| `frontend/dist/assets/index-BKR4Kdr_.css` | — | 28,554 | ❌ ignored | Compiled CSS |

---

## 4. Tech stack & dependencies

### Backend (Python ≥3.12, managed by [uv](https://docs.astral.sh/uv/))

Direct dependencies (`pyproject.toml`):

| Package | Constraint | Used where |
|---|---|---|
| `pandas>=3.1.2` | dataframes everywhere; `read_csv`/`read_excel`, factorize, groupby | `ingestion.py`, `api.py`, `process_mining.py` |
| `pm4py>=2.7.23.18` | process discovery: `format_dataframe`, `discover_dfg`, `discover_process_tree_inductive` | `api.py:analyze()`, `process_mining.py` |
| `robyn>=0.88.0` | HTTP server on `127.0.0.1:8080`, `ALLOW_CORS` | `api.py` |
| `openpyxl>=3.1.5` | Excel `.xlsx/.xls` reading (via pandas) | `ingestion.parse_upload` |

Transitive (from `uv.lock`, 36 packages total): `numpy, scipy, networkx,
matplotlib, lxml, graphviz, contourpy, cycler, pillow, fonttools, python-dateutil,
pytz, tzdata, orjson, uvloop, rustimport, watchdog, tqdm, dill, multiprocessing,
cvxopt, inquirerpy, prompt-toolkit, pfzy, pyparsing, packaging, toml, colorama,
wcwidth, et-xmlfile`. Notes:

- `numpy` is **imported directly** by `ingestion.py` but only present
  transitively (via pandas/pm4py) — not declared in `pyproject.toml`.
- `.python-version` pins `3.12`; tests were run under CPython 3.12
  (`__pycache__/*.cpython-312.pyc` present).

### Frontend (Node, Vite 6, React 19, plain JavaScript — no TypeScript)

Runtime (`frontend/package.json`):

| Package | Version | Actually imported? |
|---|---|---|
| `react`, `react-dom` | `^19.0.0` | ✅ everywhere |
| `@tanstack/react-query` | `^5.0.0` | ✅ `main.jsx`, `App.jsx` (health + sample queries) |
| `@tanstack/charts` | `^1.6.1` | ✅ `Charts.jsx` (canvas charts; pre-release API used directly) |
| `chart.js` + `react-chartjs-2` | `^4.4.0` / `^5.3.0` | ✅ `Charts.jsx` — only for `BottleneckChart` |
| `cytoscape` + `cytoscape-dagre` | `^3.35.1` / `^4.1.0` | ✅ `ProcessDiagram.jsx` |
| `framer-motion` | `^12.0.0` | ✅ `App.jsx`, `ImportWizard.jsx` (fadeUp, AnimatePresence) |
| `gsap` | `^3.12.5` | ✅ `App.jsx` — count-up tween of the bottleneck figure only |
| `@gsap/react` | `^2.1.2` | ⚠️ **declared but never imported** |
| `lucide-react` | `^1.96.0` | ✅ icons in App/Diagram/Wizard |

Dev: `vite ^6.0.0`, `@vitejs/plugin-react ^4.3.0`, `tailwindcss ^4.0.0`,
`@tailwindcss/vite ^4.0.0` (Tailwind v4 CSS-first config: `@theme` in `tokens.css`).

Fonts: **Inter** (400–800) + **JetBrains Mono** (400,600) from Google Fonts in
`frontend/index.html`.

Lockfiles: **both** `package-lock.json` (npm) and `bun.lock` are tracked;
`node_modules/` on disk was installed with either — pick one manager.
`zustand`, `d3-*`, etc. visible under `node_modules/` are transitive deps of
the packages above, not direct imports.

---

## 5. Running it

Prerequisites: Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 18+ (or Bun).

```powershell
# Backend — terminal 1 (listens on http://127.0.0.1:8080)
uv run python api.py

# Frontend — terminal 2 (http://localhost:5173, proxies /api → :8080)
cd frontend
npm install        # or: bun install
npm run dev        # or: bun run dev
```

| Command | Effect |
|---|---|
| `uv run python api.py` | Robyn server; logs show route registration at startup |
| `uv run python process_mining.py` | Standalone demo; opens PM4Py tree/DFG viewer windows (needs a GUI/graphviz) |
| `uv run python main.py` | Prints `Hello from process-mining-ai!` (scaffold stub only) |
| `cd frontend && npm run dev` | Vite dev server :5173 with `/api` proxy |
| `cd frontend && npm run build` | Production build → `frontend/dist/` |
| `cd frontend && npm run preview` | Serve the build locally |
| `uv run python -m unittest discover -s tests -v` | Run the 21 backend tests (see §21) |

There is **no** Docker, CI, lint, formatter, env-file, or frontend test setup.

---

## 6. Architecture

```mermaid
flowchart LR
    subgraph FE["Frontend — Vite :5173 (React 19)"]
        App["App.jsx<br/>cockpit page"]
        Wiz["ImportWizard.jsx<br/>4-step modal"]
        Dia["ProcessDiagram.jsx<br/>Cytoscape + Dagre"]
        Ch["Charts.jsx<br/>TanStack Charts · Chart.js · canvas"]
        APIjs["api.js<br/>fetch/XHR + browser caches"]
        App --> Dia & Ch & Wiz
        Wiz --> APIjs
        App --> APIjs
    end
    subgraph BE["Backend — Robyn :8080 (Python)"]
        API["api.py<br/>9 endpoints · analyze() · caches"]
        ING["ingestion.py<br/>parse · detect · validate · normalize"]
        PM["PM4Py<br/>discover_dfg · inductive tree"]
        API --> ING
        API --> PM
    end
    APIjs -->|"JSON (base64 file on preview)"| API
```

Key separation (stated in `ingestion.py` docstring and honoured throughout):

- **`ingestion.py`** — pure DataFrame logic, no HTTP, no PM4Py.
- **`api.py`** — HTTP + caching + PM4Py discovery + metrics (`analyze()`).
- **Frontend** — presentation only; the backend owns discovery, never the browser.

---

## 7. Backend — `api.py` (Robyn HTTP server)

Module docstring: *"Robyn API for process-mining-ai. Run: `uv run python api.py`
(listens on http://127.0.0.1:8080)"*. 594 lines. Imports `pandas`, `pm4py`,
`robyn.{ALLOW_CORS, Robyn, jsonify}`, and from `ingestion`:
`SOURCE_ROW_COLUMN, detect_columns, normalize, parse_upload, suggest_mappings, validate`.

### Server setup

```python
app = Robyn(__file__)
ALLOW_CORS(app, origins=["http://localhost:5173", "http://127.0.0.1:5173"], headers="*")
# ... routes ...
if __name__ == "__main__":
    app.start(host="127.0.0.1", port=8080)
```

### Sample data

`SAMPLE_DATA` (lines 31–58): the same 26 rows / 5 orders as `process_mining.py` —
*Order 1–5*, activities `Order Received → Payment Processed → Inventory Checked
[→ Inventory Restocked (Order 4 only)] → Product Shipped → Order Delivered`,
timestamps 2026-12-01…06. `GET /api/sample` analyses it **once** and memoises
the result in `_SAMPLE_ANALYSIS`.

### Helper: `_num(x, nd=2)`

`round(float(x), nd)` — every hour/count figure in payloads is rounded this way
(shares use `nd=1`).

### Caching helpers (bounded LRU on `OrderedDict`)

- `_sha256(raw: bytes) -> str` — hex digest.
- `_cache_key(payload)` — SHA-256 of canonical JSON (`sort_keys`, compact separators).
- `_cache_get(cache, key)` — hit → `move_to_end` (LRU touch), else `None`.
- `_cache_put(cache, key, value, maximum)` — insert/touch, evict oldest while over cap.

### `analyze(df) -> dict` (lines 98–243) — the discovery core

1. **Canonicalise columns.** Accepts legacy names (`case_id`, `activity`,
   `timestamp`) *and* XES names produced by `normalize()` (`case:concept:name`,
   `concept:name`, `time:timestamp`). Column names are stripped; duplicates
   dropped (`df.loc[:, ~df.columns.duplicated()]`).
2. **Validate shape.** Raises `ValueError` listing actual columns if any of
   case/activity/timestamp is missing.
3. **Preserve extras.** All non-required columns travel through PM4Py as event
   attributes. `SOURCE_ROW_COLUMN` (`source_row`) is added as `1..len(df)` when
   absent (direct `/api/analyze` uploads), carried through discovery, but
   **excluded from the user-facing attribute lists**.
4. **Parse + stable sort.** `pd.to_datetime(..., dayfirst=True, errors="raise")`,
   then `sort_values(["case_id","timestamp"], kind="mergesort")` — chronological
   per case, identical timestamps keep source order, nothing dropped/duplicated.
5. **Discover.** `pm4py.format_dataframe(...)`, then
   `discover_dfg(event_log)` and `discover_process_tree_inductive(event_log)`.
6. **Per-case rollup** (groupby case_id): `duration_hours` (max−min),
   `events`, `activities` (ordered list), `start`/`end` strings, `attributes`
   (first non-empty value per extra column), `is_variant` (sequence ≠ most
   frequent variant). Variants ranked by count desc, then first case id.
7. **Edges & bottlenecks.** From the DFG dict: per-edge `count`, `avg_hours`,
   `max_hours` (waits computed by zipping consecutive events per case).
   `bottlenecks` = edges sorted by `avg_hours` desc.
8. **Node metrics.** Activity order = first appearance (stable UI layout);
   `node_frequency` from a `Counter`; `node_avg_incoming_hours` = mean wait over
   all traversals *into* each activity (0 for start activities).
9. **Attribute classification.** An extra column is **case-level** if ≥98% of
   cases have ≤1 distinct value, else **event-level** (`case_attributes` /
   `event_attributes` in the payload).

Returns the dict documented in §8. `summary.source_rows_preserved` is always `True`.

### `/api/analyze` request handling

`_request_json(request)` copes with Robyn 0.88 (`request.json` may be a method
or a property): uses it if a non-empty dict, else parses `request.body`
(bytes → utf-8 → `json.loads`). `/api/analyze` accepts **either**:

- `{"csv": "<string>"}` — parsed via `ingestion.parse_upload("upload.csv", …)`;
  cache key = SHA-256 of the CSV text.
- `{"rows": [{...}, ...]}` — `pd.DataFrame(body["rows"])`; cache key = hash of rows.

Otherwise returns `{"error": "Send JSON with either 'csv' (string) or 'rows' ..."}`.
All exceptions return `{"error": str(exc)}` (HTTP 200 with error body — the
frontend `parse()` treats `body.error` as failure).

### Import-wizard server state (lines 299–406)

In-memory, single-process, deliberately bounded:

| Structure | Cap | Contents |
|---|---|---|
| `_UPLOADS` | 3 | `upload_id → {df, filename, format, validation_cache, validate_cache, content_key}` |
| `_UPLOAD_BY_CONTENT` | (with uploads) | `(sha256, extension, delimiter) → upload_id` — dedupe identical re-uploads |
| `_PREVIEW_CACHE` | 3 | same content key → preview payload |
| `_HISTORY` | 5 | `history_id (uuid) → {imported_at, filename, format, rows, valid_events, excluded_events, cases, events, activities, analysis, import, cache_key}` |
| `_ANALYSIS_CACHE` | 3 | analysis-key → full result payload (shared by `/api/analyze` and `/api/import`) |

- `_evict_upload(id)` removes the upload and every content/preview entry pointing at it.
- `_store_upload(df, filename, fmt, content_key)` — if the content key already
  has a live upload, refreshes filename/format, moves it to MRU, returns the
  **existing** id (no re-parse). Otherwise stores a new `uuid4().hex` id and
  evicts oldest uploads over the cap.
- `_validate_cached(entry, mapping, excluded, row_options)` — memoises
  `ingestion.validate()` per upload under a hash of
  `{mapping, sorted(excluded), row_options}`; cap **8** reports per upload;
  passes the upload's `validation_cache` into `validate()` for base reuse (§9).
- `_record_history(cache_key, payload)` — stable UUID per distinct import
  (same file+mapping+decisions ⇒ same UUID, reused on re-import); stamps
  `imported_at` (UTC ISO), meta fields (see §11), moves to MRU, caps at 5.
- `_get_upload(body)` — raises `ValueError("Upload expired or not found. Please
  upload the file again.")` for unknown ids.
- `_row_options(body)` — extracts `{row_fixes, excluded_rows, exclude_all_invalid}`
  from a request body (used by validate + import).

---

## 8. Backend — `analyze()` payload schema

Every analysis response (`/api/sample`, `/api/analyze`, `/api/import`,
history load) is this dict (JSON-serialised by Robyn `jsonify`):

```jsonc
{
  "summary": {
    "cases": 5, "events": 26, "activities": 6, "variants": 2,
    "avg_case_hours": 0.0, "max_case_hours": 0.0,
    "source_rows_preserved": true
  },
  "process_tree": "…string form of the inductive process tree…",
  "dfg": {
    "nodes": ["Order Received", "…"],              // first-appearance order
    "edges": [{"source": "…", "target": "…", "count": 5,
               "avg_hours": 0.0, "max_hours": 0.0}],
    "start_activities": {"Order Received": 5},
    "end_activities": {"Order Delivered": 5},
    "node_frequency": {"Order Received": 5},
    "node_avg_incoming_hours": {"Order Received": 0, "…": 0.0}
  },
  "variants": [{"activities": ["…"], "count": 4, "cases": ["Order 1", "…"], "share": 80.0}],
  "cases": [{"case_id": "Order 1", "duration_hours": 0.0, "events": 5,
             "activities": ["…"], "start": "2026-12-01 09:00:00",
             "end": "2026-12-02 12:00:00", "is_variant": false,
             "attributes": {"Channel": "web"}}],
  "bottlenecks": [ /* edges sorted by avg_hours desc */ ],
  "activity_frequency": [{"activity": "…", "count": 5}],
  "attributes": ["Channel"],            // all extra columns (excl. source_row)
  "case_attributes": [],                 // ≥98% constant within cases
  "event_attributes": ["Channel"]        // the rest
}
```

`/api/import` wraps it as `{"analysis": <above>, "import": {...}, "history_id": "<uuid>", "cached"?: true}`
where `import` contains: `filename, format, rows, total_source_rows, valid_events,
excluded_events, invalid_events, fixed_rows, total_cases, unique_activities,
out_of_order_events, affected_cases, preserved_custom_attributes,
source_rows_preserved, attributes, case_attributes, event_attributes,
excluded_columns, mapped (the mapping), warnings`.

---

## 9. Backend — `ingestion.py` (parse · detect · validate · normalize)

1,182 lines. Module contract (docstring): *separate from api.py; every stage
works on plain DataFrames of strings and never guesses silently* — problems are
structured `blocking` errors, row-level invalid events (exact source row, Case
ID, original values), or warnings. Invalid rows are imported only after manual
repair or explicit exclusion; `api.py` refuses import otherwise. Sorting
reorders, never drops/duplicates/invents.

### Constants

| Name | Value | Meaning |
|---|---|---|
| `MISSING_TOKENS` | `{"", "na", "n/a", "null", "none", "nan", "-", "nil", "<na>"}` | cells treated as missing |
| `REQUIRED_ROLES` | `["case_id", "activity", "timestamp"]` | must be mapped |
| `OPTIONAL_ROLES` | `["resource", "cost", "department", "start_timestamp", "end_timestamp", "lifecycle"]` | may be mapped |
| `ALL_ROLES` | required + optional (9 roles) | detection targets |
| `CANONICAL` | `case_id→case:concept:name`, `activity→concept:name`, `timestamp→time:timestamp`, `resource→org:resource`, `cost→cost`, `department→org:group`, `start/end_timestamp→(same)`, `lifecycle→lifecycle:transition` | XES names emitted by `normalize()` |
| `SYNONYMS` | per-role ordered lists (see below) | header matching, best first |
| `BOOL_TOKENS` | `{"true","false","yes","no","y","n"}` | boolean type detection |
| `SOURCE_ROW_COLUMN` | `"source_row"` | 1-based data-row position, preserved through sorting |
| `MAX_INVALID_ROWS` | `100` | invalid rows detailed per validation report |
| `ORDERING_EXAMPLE_CASES` | `5` | affected cases sampled in ordering info |
| `ORDERING_EXAMPLE_EVENTS` | `20` | events shown per sampled case |
| `MAX_CACHED_BASES` | `2` | base-validation cache entries per upload |

`SYNONYMS` (normalised: lowercase, alphanumerics only):
- **case_id:** caseid, case, orderid, processid, processinstance, instanceid, traceid, workitemid, correlationid, casename, order, ticketid, incidentid
- **activity:** activity, activityname, event, eventname, operation, action, task, step, nodename, statename, status, stage
- **timestamp:** timestamp, eventtime, time, createdat, eventdate, datetime, date, completetime, eventtimestamp, activitytime
- **resource:** resource, assigneduser, assignedto, assignee, user, employee, originator, responsible, actor, performedby, username, handler
- **cost:** cost, amount, price, value, fee, totalcost, costs, charge
- **department:** department, dept, team, orgunit, organization, organisation, group, unit
- **start_timestamp:** starttimestamp, starttime, startdate, begintimestamp, fromtimestamp, start
- **end_timestamp:** endtimestamp, endtime, enddate, completiontimestamp, totimestamp, end
- **lifecycle:** lifecycle, eventtype, lifecycletransition, transition, eventclass, lifecycletype

### String-cleaning primitives

- `is_missing(v)` — true for `None`, `pd.isna`, or stripped/lowercased token in `MISSING_TOKENS`.
- `_missing_mask(series)` — vectorised `is_missing` (one C-level pass; scalar fallback).
- `_clean_str_series(series)` — stripped strings; missing → `""`.
- `_raw_str_series(series)` — **verbatim** original text (whitespace-only cells
  like `" "` preserved; only true null/NaN → `""`). Critical: validation
  diagnostics report the *raw* cell; downstream stages re-clean.
- `_clean_str_frame(df)` — strips headers, de-duplicates repeated headers by
  appending `_1`, `_2`…, converts every column via `_raw_str_series`.

### Parsing

- `_parse_xes(raw)` — streaming `ET.iterparse`; `<trace>` attrs →
  `case_id` (from `concept:name`) and `trace_<key>`; `<event>` attrs →
  `activity`/`timestamp` + cleaned keys (`[^0-9A-Za-z_]+ → _`);
  emits one row per event; raises if no events found.
- `_parse_timestamps(series, errors="coerce")` — the *single* timestamp parser:
  `pd.to_datetime(..., format="mixed", dayfirst=True)`. Day-first matters:
  `05/08/2023` = 5 Aug (incident log is `DD/MM/YYYY HH:MM`); ISO unaffected.
- `detect_delimiter(text)` — drops blank lines (Sniffer is thrown off by
  trailing spaces-only lines), picks the most frequent of `, ; \t |` in the
  **header line**; `csv.Sniffer` fallback over first 50 lines/8192 chars; default `,`.
- `parse_upload(filename, raw, delimiter=None) -> (df, fmt, detected_delimiter)`:
  - `.csv`/`.txt`: decode `utf-8-sig` → fallback `latin-1`; `pd.read_csv(dtype=str,
    keep_default_na=False, sep=…, skip_blank_lines=False)` so physical line
    positions survive; `fmt="csv"`.
  - `.xlsx`/`.xls`: `pd.read_excel(dtype=str, keep_default_na=False)`; `fmt="excel"`.
  - `.xes`: `_parse_xes`; `fmt="xes"`.
  - else: `ValueError("Unsupported file type … Use .csv, .xlsx or .xes")`.
  - Raises on zero columns. Then `_clean_str_frame`, and for csv/excel drops
    **completely empty lines** (blank / whitespace-only / delimiters-only)
    while **preserving the original DataFrame index**, so later rows keep exact
    source/file row numbers. Rows with any real content are untouched.

### Column detection — `detect_columns(df) -> list[dict]`

Per column: `name, type, missing, unique, invalid, samples[0:3]`, then after
assignment `suggested_role, confidence, method, possible_roles (top 3 ≥0.5), level`.

- **Sampling:** `_sample(series, limit=500)` — evenly strided over non-missing values.
- **Type inference** on the sample: all values in `BOOL_TOKENS` (with at least
  one true/false/yes/no) → `boolean`; else all numeric → `integer`/`decimal`
  (decimal if any `[.eE]`); else ≥90% parse as day-first datetimes →
  `datetime` (and counts full-column `invalid`); else `string`.
- **Header scoring** `_header_score(norm, role)`: exact synonym →
  `0.97 − rank×0.015` (`header`); contained synonym (or header inside synonym,
  len ≥4) → `0.72 − rank×0.015` (`header`); fuzzy `SequenceMatcher` ratio ≥0.82 →
  `0.55 + 0.2×(ratio−0.82)/0.18` (`fuzzy`); else 0.
- **Data bonuses** `_role_candidates`: timestamp+datetime `+0.12`; case_id with
  repetition ≥0.25 `+0.08`; activity string with unique-ratio ≤0.4 `+0.05`;
  resource (2–500 uniques, ratio ≤0.5) `+0.06`; cost numeric `+0.12`;
  department (2–50 uniques) `+0.05`; lifecycle boolean `+0.08`. Plain `timestamp`
  preferred over start/end: header starting `start`/`end` gets `−0.25` for the
  `timestamp` role. Scores clamped to `[0, 0.98]`; method suffix `+data` when a
  data bonus applies. **Data signals only boost a header-backed candidate —
  they never assign a required field alone when ambiguous.**
- **Assignment** `_assign_roles`: greedy best-score-first over all
  (column, role) pairs ≥0.55; a pair is assigned only if score ≥0.85 **or**
  beats the runner-up column for that role by ≥0.06. One column per role and vice versa.
- **Level detection** `_column_levels`: per-case `nunique`; column is `case`
  if ≥98% of cases have ≤1 distinct value, else `event`; capped at 5,000 cases
  for cost; `unknown` when no case column.
- `suggest_mappings(columns)` — legacy `role → column|None` dict; uses scored
  assignment for detection dicts, header-only greedy for plain name lists.

### Validation — `validate(...) -> report`

Signature: `validate(df, mapping, excluded=None, row_fixes=None,
excluded_rows=None, exclude_all_invalid=False, cache=None)`.

**Mapping resolution** (`_resolve_mapping` / `_resolve_column`): exact hit, else
unique case-insensitive/whitespace-trimmed match (so `"EVENT"`, `" case id "`
work); unresolvable names kept verbatim so the missing-mapping error shows the
user's own name. Only the mapped column is ever read for a role — e.g. Activity
comes from the mapped `Event` column, never from `Resolver`.

**Structural errors:** each required role unmapped/missing →
`{"code": "missing_mapping_<role>", "message": "No column mapped to <role>", "count": 1}`;
`blocking = bool(errors)`. When blocking, row analysis is skipped.

**Base validation** (`_compute_base_validation`, cached): cleaned case/activity
arrays, parsed timestamps (`int64` ns), missing/invalid masks, `pd.factorize`
codes for cases/activities, valid-only counters, and per-case *chronological
descents* (events whose timestamp is earlier than the previous event of the
same case in source order), duplicate events (same case+activity+timestamp,
`keep=False`), identical-timestamp-different-activity events, single-event
cases, invalid-cost count. `_get_base_validation` memoises per
`(case_id, activity, timestamp, cost)` mapping (LRU, cap 2) in the caller-supplied
cache (the upload entry in `api.py`) — changing one row fix/exclusion reuses
parsed timestamps/codes/ordering and only adjusts affected counters/cases.

**Row decisions:**
- `_parse_row_fixes` — list of `{"row_index", "activity"}` (or dict form);
  blank/missing-token values ignored; **never invents an activity**.
- `_parse_excluded_rows` / `_coerce_row_index` — accepts 0-based `row_index`
  or `{source_row}` dicts; out-of-range dropped.
- A fix is *fixable* only when the row's sole problem is missing Activity
  (case present, timestamp valid, not excluded). Fixes never overwrite a
  present value and never rescue missing case/timestamp.
- `exclude_all_invalid=True` — every still-invalid row counts as excluded
  (explicit bulk action from the wizard).

**Invalid-row diagnostics** (first 100 unresolved; exact totals): each has
`row_index` (0-based in parsed frame), `source_row` (= 1-based data row incl.
blank lines), `row_number` (same), `file_row` (= source_row+1, counting header),
`error` (from first reason), `reasons` ⊆ `{missing_case_id, missing_activity,
invalid_timestamp}`, `fixable_activity`, all original `values` per column, plus
`_activity_diagnostic`: `mapped_column, raw_value/raw_activity_value,
parsed_value/parsed_activity_value, missing_kind, value_type, case_id` where
`_missing_kind` ∈ `null | NaN | empty_string | whitespace_only | missing_token | None`.

**Warnings** (codes): `missing_case_id`, `missing_activity` (includes
`mapped_column` + `first_offending_row` diagnostic), `invalid_timestamps`,
`duplicate_events`, `identical_timestamps`, `single_event_cases`,
`out_of_order_events` (`auto_sort: True`, affected-case count), `invalid_cost`.

**Ordering block** (`_ordering_examples`): `out_of_order_events`, `affected_cases`,
`affected_case_ids_sample`, `examples` (≤5 cases × ≤20 events, source order,
each event flagged `out_of_order`), `auto_sort/will_sort: True`,
`deletes_events: False`, explanatory message.

**Stats** include both effective and source counts: `rows, columns, total_source_rows,
valid_events, invalid_events, excluded_events, fixed_rows, cases/total_cases,
source_cases, activities/unique_activities, source_activities,
out_of_order_events, affected_cases, unmapped_columns, excluded_columns,
preserved_custom_attributes (= unmapped, non-excluded columns),
invalid_rows_total, invalid_rows_showing`. Plus `import_summary` (subset used by `/api/import`).

### Normalization — `normalize(df, mapping, excluded=None, row_fixes=None, excluded_rows=None, exclude_all_invalid=False) -> DataFrame`

- Resolves mapping tolerantly; applies manual fixes under the same fixable rules.
- Keeps rows with case≠"" ∧ activity≠"" ∧ timestamp parses, minus excluded rows
  (invalid rows are a safety-net drop for direct callers; `api.py` blocks import
  before this state).
- Emits canonical columns: `case:concept:name`, `concept:name`,
  `time:timestamp`, `source_row` (int, from `_orig_positions` — monotonic integer
  index *is* the original position when `parse_upload` preserved it).
- Optional roles: resource/department/lifecycle as cleaned strings (missing→`None`);
  cost as numeric (coerced); start/end timestamps parsed.
- **Every unmapped, non-excluded column is preserved under its original name**
  (collision with an emitted name → `<name>_attr`).
- Stable `mergesort` by `(case, timestamp)`, index reset. Input frame never mutated.

---

## 10. Backend — scripts: `main.py`, `process_mining.py`

- **`main.py`** (6 lines): uv scaffold stub, `print("Hello from process-mining-ai!")`. Not used by the app.
- **`process_mining.py`** (65 lines): original standalone proof-of-concept —
  hardcoded 5-order sample → `pm4py.format_dataframe` →
  `discover_process_tree_inductive` + `view_process_tree` →
  `discover_dfg` + `view_dfg` → prints *"Process mining completed!"*.
  The same sample data lives in `api.py:SAMPLE_DATA`. Side-effectful on import
  (module-level code); not imported by anything.

---

## 11. API reference (all endpoints)

Base: `http://127.0.0.1:8080` (dev frontend proxies `/api` → here). All
responses are JSON via Robyn `jsonify`; errors are `{"error": "..."}` bodies.

| # | Method & path | Request | Response | Notes |
|---|---|---|---|---|
| 1 | `GET /api/health` | — | `{"status":"ok","framework":"robyn"}` | Frontend header pill |
| 2 | `GET /api/sample` | — | analysis dict (§8) | Memoised in `_SAMPLE_ANALYSIS`; computed once |
| 3 | `POST /api/analyze` | `{"csv": str}` or `{"rows": [{...}]}` | analysis dict, or `{"error": …}` | Legacy/simple upload; cached by content hash. **No mapping wizard** — columns must already be `case_id/activity/timestamp` (or XES names) |
| 4 | `POST /api/import/preview` | `{"filename", "content_base64", "delimiter"?}` | `{upload_id, filename, format, rows, delimiter, columns[], preview_rows (≤50), suggestions, cached?}` | Parses + stores upload; identical bytes+ext+delimiter reuse stored upload/preview (`cached:true`, caller filename echoed) |
| 5 | `POST /api/import/validate` | `{upload_id, mapping, excluded_columns?, row_fixes?, excluded_rows?, exclude_all_invalid?}` | validation report (§9) | Memoised per upload; `upload_id` unknown → error |
| 6 | `POST /api/import` | same as validate | `{analysis, import{…}, history_id, cached?}` or blocking `{error, errors, warnings, stats, invalid_rows, ordering, blocking?}` | Refuses while `report.blocking` **or** any unresolved invalid row (error names first offender: source row, Case ID, mapped column, raw value, missing kind). Cached imports refresh history and return `cached:true` |
| 7 | `GET /api/import/history` | — | `{history: [{id, imported_at, filename, format, rows, valid_events, excluded_events, cases, events, activities}]}` newest first | Metadata only — `analysis`/`import`/`cache_key` stripped |
| 8 | `POST /api/import/history/load` | `{history_id}` or `{id}` | `{analysis, import, history_id, cached:true}` | Unknown id → error text prompting re-upload; touches LRU |
| 9 | `POST /api/import/history/clear` | — | `{history: []}` | Clears `_HISTORY` only (analyses/uploads unaffected) |

Expiry semantics: uploads live until evicted (cap 3) — a stale wizard step
fails with *"Upload expired or not found. Please upload the file again."*
History survives upload eviction (it stores the full analysis) but not an API restart.

---

## 12. Frontend — entry & API client

### `frontend/index.html`
`lang="en"`, charset/viewport, `theme-color #020617`, meta description,
Google Fonts preconnect + Inter/JetBrains Mono, title
**"Process Mining AI: Process Cockpit"**, `<div id="root">`, module script `/src/main.jsx`.

### `frontend/src/main.jsx` (15 lines)
`createRoot(...).render(<StrictMode><QueryClientProvider client={new QueryClient()}><App/></QueryClientProvider></StrictMode>)`; imports `./index.css` first.

### `frontend/src/api.js` (190 lines) — the entire HTTP layer

- `parse(res)` — `res.json()` (fallback `{}`); throws `body.error` or status text
  when `!res.ok || body.error`.
- **Session caches** (`Map`, LRU-ish via delete+set, default cap 5):
  `previewCache`, `validateCache` (cap 10), `importCache`.
  `fileCacheKey(file)` — SHA-256 of file bytes via `crypto.subtle.digest`,
  fallback `` `${name}:${size}:${lastModified}` ``.
- `fetchSample()` → `GET /api/sample`; `analyzeCsv(csv)` → `POST /api/analyze`
  (exported but **unused by the current UI** — uploads go through the wizard);
  `fetchHealth()` → `GET /api/health`.
- `fileToBase64(file)` — `FileReader.readAsDataURL`, strips prefix.
- `postJson(path, payload, onProgress)` — **XHR** (not fetch) solely for
  `upload.onprogress` → integer %; parses JSON leniently; rejects on network
  error or HTTP ≥400 without an error body; resolves with the body otherwise
  (so `/api/import` blocking payloads reach the wizard intact).
- `previewUpload(file, {onProgress, delimiter})` — cache key `sha256:…:<delimiter|auto>`;
  hit → `{...cached, filename: file.name, cached:true}` + `onProgress(100)`.
- `validateUpload(uploadId, mapping, {excludedColumns, excludedRows, rowFixes, excludeAllInvalid})`
  — key = JSON of all options; hit returns without network.
- `importUpload(...)` — same keying; only caches successful (error-free) bodies.
- History: `fetchHistory()` (special-cased messages: network → *"Is it running
  on port 8080?"*; 404 → *"API server is running old code. Restart it"*),
  `loadHistoryItem(id)`, `clearHistory()`.

---

## 13. Frontend — `App.jsx` (the cockpit page)

909 lines, default-exported `App`. Imports: React hooks, `useQuery`,
Framer Motion (`AnimatePresence, motion`), `gsap`, `lucide-react`
(AlertTriangle, ArrowRight, Check, FileUp, History, Link2, RefreshCw, X),
api helpers, `formatDuration`, 8 chart components, `ImportWizard`, `ProcessDiagram`.

### Local components
- `fadeUp` — shared motion variants (`opacity/y` in/out).
- `syncUploadParam(id)` / `uploadLink(id)` — keep `?upload=<history-uuid>` in the URL via `history.replaceState`.
- `Panel({title, subtitle, actions, children, className})` — section card (`rounded-card border-rule bg-paper-2`) used for every block.
- `CasePathTooltip({tip})` — fixed popover (520px) clamped into the viewport by
  measuring itself in `useLayoutEffect`; shows case id/events/duration/main-vs-variant + `CasePathChart`.
- `LegendChip({swatch,label})` — Start/End/Bottleneck swatches.
- `AnimatedFigure({value})` — GSAP tween (0.7s, `power2.out`) counting the
  slowest-transition figure up; renders final value without JS-motion; static
  under `prefers-reduced-motion`.
- `Skeleton()` — loading placeholder (6 stat cells + diagram block, `animate-pulse`).

### State
`upload` (imported analysis | null), `sourceName` (header dataset label),
`dragging`, `wizardOpen`, `wizardFile`, `visibleCaseCount` (100, +100 batches —
protects memory on huge logs), `caseTip`, `historyOpen/Items/Loading/Error/LoadingId`,
`bookmarkError`, `copiedId`. Queries: `health` (default refetch), `sample`
(`staleTime: Infinity` — fetched/analysed once per session).

### Effects & actions
- On mount: `refreshHistory()`; read `?upload=` → `loadHistoryItem` restores
  that analysis, or on failure shows *"Upload link expired"* alert and clears the param.
- New `data` → reset `visibleCaseCount=100`, clear `caseTip`.
- `caseTip` active → hide on any scroll/resize (captured listener).
- `openWizard(file?)`, `onDrop` (drop anywhere on the controls card opens wizard),
  `onImported(analysis, meta)` (sets upload, syncs `?upload=<history_id>`, closes wizard, refreshes history).
- `openHistoryItem`, `clearUploadHistory`, `copyHistoryLink` (clipboard + 2s check feedback).
- Derived: `topBottleneck = bottlenecks[0]`, `maxCase`, `mainVariant = variants[0]`,
  `bottleneckShare = round(top.avg_hours / summary.avg_case_hours × 100)`.

### Rendered page (top → bottom)
1. **Sticky header:** wordmark *"Process Mining AI"*, dataset name (truncated, md+),
   API status pill (pulsing accent dot when online, error styling offline; `role="status"`).
2. **Title block:** H1 *"Understand how work actually flows."*, lead *"PM4Py discovers
   the workflow, variants and bottlenecks in this event log."*, plus the drop-card with
   **Load sample data** (primary; clears upload + URL param; spinner while refetching),
   **Upload event log**, **History** (with count badge) buttons; hint text (CSV/Excel/XES,
   caching note).
3. **History panel** (toggleable): rows with filename, `format · localised imported_at · rows`,
   `cases · events · activities`, *Load data →*, copy-link button; *Clear history*; loading/empty/error states.
4. **Alerts:** `bookmarkError` ("Upload link expired"), sample `error` ("Analysis failed").
5. **Loading:** `Skeleton` while `sample.isLoading && !data`.
6. **Dashboard** (`AnimatePresence mode="wait"`, keyed `upload|sample`):
   - *Discovered process* panel — `ProcessDiagram`, stats line (activities, transitions,
     starts-at, ends-at), inductive tree string in mono.
   - *Stat strip* — 6 hairline cells: Cases ("orders analysed"), Events, Activities,
     Variants, Avg case time, Longest case (hint = case id).
   - *Bottlenecks* panel (2/3 width, `BottleneckChart`) + *Slowest transition* panel
     (source → target, animated figure, "% of average case", main-path share,
     max wait, occurrences).
   - *Activity frequency* + *Case duration* panels (2-col).
   - *Incoming wait by activity*, *Cases started over time*, *Duration vs events* (3-col).
   - *Duration spread by path* (`DurationBoxChart`, full width).
   - *Process variants* table (path chips with arrows, case count + first 8 case ids
     `+N more`, share % + animated bar) beside *Cases* table (case id mono, events,
     duration + proportional bar, Main path/Variant pill, attributes column when present;
     hover → `CasePathTooltip`; **Show 100 more cases** batching button).
7. **Footer:** "PM4Py discovery · Robyn API on port 8080 · TanStack Charts and Chart.js · Cytoscape diagram".
8. `CasePathTooltip` portal-ish overlay + `<ImportWizard>` mounted always (renders null when closed).

Accessibility notes: `role="status/alert/dialog/tooltip/img"`, aria-labels on icon
buttons and charts, keyboard Escape handling lives in the diagram, focus-visible
outlines from `base.css`, reduced-motion respected in AnimatedFigure/Skeleton/CSS.

---

## 14. Frontend — `ImportWizard.jsx` (4-step import)

1,009 lines. Modal (`role="dialog" aria-modal`, backdrop click closes only when
not busy, Framer Motion entrance), steps header `STEPS = [Upload, Preview, Mapping, Review and import]`.

Constants: `REQUIRED` (case_id/Activity, activity/Activity, timestamp/Timestamp —
labels *Case ID/Activity/Timestamp*), `OPTIONAL` (resource, cost, department,
start_timestamp, end_timestamp, lifecycle), `REASON_LABELS` for the three
invalid reasons, `formatSize()` (B/KB/MB).

Subcomponents: `InvalidRowCard({row, onFix, onExclude, busy})` — shows
*Source row N (file row M) · Case ID …*, reason pills, for missing-activity rows
the raw-vs-parsed diagnostic (`JSON.stringify(row.raw_value) → parsed … (kind)`),
all original column values (empty → red "missing"), fix input+button
(only when `row.fixable_activity`; Enter submits) and *Exclude this row*.
`ProgressBar({value})` — `scaleX` pill.

### State machine
`step, file, preview, mapping, report, progress, busy, dragging, error,
ackWarnings, delimiterChoice ('auto'), customAction {}, excludedRows [],
rowFixes {} (by row_index), excludeAllInvalid, showOrdering`, `startedFor` ref
(dedupes auto-start for a dropped file). Reset effect on close restores everything.

- `startPreview(selected, {delimiter})` — resets decisions, calls
  `previewUpload` with progress; preselects mapping **only for detections with
  confidence ≥ 0.8**; uncertain ones stay unassigned (offered as clickable
  suggestions). → step 1.
- **Step 0 Upload:** dashed dropzone (drag/drop + browse; `accept=".csv,.xlsx,.xls,.xes,…"`);
  busy → progress bar *Reading \<file\>… N%*.
- **Step 1 Preview:** meta line (filename · format · rows · columns · "first 50 rows shown"
  · cached badge); **delimiter selector** (Auto (+detected), Comma, Semicolon, Tab, Pipe —
  changing re-runs preview); sticky-header table of `preview_rows` with per-column
  `type · N missing · N invalid`; empty/whitespace cells render red "missing".
- **Step 2 Mapping:** three required selects (`*`, disabled options already used
  elsewhere), six optional selects ("Not mapped"); `suggestionHint(role)` —
  "High confidence match" or clickable *Suggested: \<col\> (NN%)*.
  **Custom attributes** section: every unmapped column listed with type, level
  (case/event), missing count, sample values; per-column select
  *Keep as custom attribute* (default) / *Exclude column*; counters
  *Mapped N · Preserved N · Excluded N*. Continue blocked until required filled.
- `goToReview()` — **fresh mapping clears row decisions**, calls
  `validateUpload`, → step 3.
- **Step 3 Review and import:**
  - 8-cell summary grid: Total source rows, Valid/Invalid/Excluded events,
    Total cases, Unique activities, Out-of-order events, Affected cases
    (Invalid > 0 in error colour); preserved-attributes line; fixed-rows note.
  - Blocking errors list.
  - **Chronological ordering card** (when >0): explanation + *Inspect affected
    records* toggle → per-case tables (source row, activity, timestamp; out-of-order
    rows highlighted + "before an earlier event"), truncation note.
  - **Invalid events section** (when unresolved > 0): counts, policy text,
    *Exclude all N invalid row(s)* bulk button, truncation note (first 100 shown
    by the API), `InvalidRowCard` list.
  - **Your row decisions** list with per-row Undo (bulk exclude, exclusions, fixes).
  - Warnings list; if unresolved invalid → red hint; else checkbox
    *"Import with these warnings (…sorting reorders valid events; it never deletes them)"*.
  - Excluded/unmapped-column footnotes. Footer *Import and discover* disabled while
    `busy || blocking || unresolvedInvalid > 0 || (warnings && !ackWarnings)`.
- Row actions `applyActivityFix / undoActivityFix / excludeRow / undoExclusion /
  setExcludeAll` all funnel into `refreshValidation(next)` — revalidates against
  the **stored upload only** (no re-upload; backend cache makes it cheap).
- `doImport()` — `importUpload` with progress; on error body with
  `errors/invalid_rows` it rebuilds the report and stays on step 3; on success
  calls `onImported(body.analysis, body.import)`.
- Footer: Back / Continue to mapping / Validate (spinner) / Import and discover.

---

## 15. Frontend — `ProcessDiagram.jsx` + `processGraph.js`

### `processGraph.js` (254 lines) — pure graph/presentation logic
- `token(name)` — reads a CSS custom property; `tokenColor(name)` — Cytoscape
  can't parse `oklch()`, so it paints the colour to a 1×1 canvas and reads back
  sRGB hex (cached in `colorCache`).
- `lerpColor(a,b,t)` — hex interpolation (node background slow-waits gradient).
- `nodeFrequency(dfg)` — `dfg.node_frequency` or fallback (start count + incoming edges).
- `nodeAvgWait(dfg)` — `dfg.node_avg_incoming_hours` or count-weighted fallback from edges.
- `graphStats(dfg)` — `{freq, waits, freqRange, waitRange, countRange, bottleneck}`
  (ranges padded ±0.5 when degenerate).
- `buildElements(dfg, stats, freqLabels=true)` — nodes `n0…` with
  `nameLabel = "Name\nN events"`, `bgColor` lerped `paper-3 → accent` by incoming
  wait, classes `start-activity`/`end-activity`; edges `e0…` with
  `label = "<count>×, <short duration>"`, class `bottleneck` on the slowest edge.
- `levelPositions(dfg)` — deterministic longest-path levels → preset `{x,y}`
  (240px columns centred per level, 150px rows); fallback layout.
- `buildStylesheet(stats)` — Cytoscape stylesheet: round-rect nodes sized by
  `mapData(freq, …, 120, 164)`, height 58; edge width `mapData(count,…,1.5,5.5)`,
  bezier, triangle arrows, paper-coloured label background; state selectors
  `.perf-off .selected .hl-path .search-hit .dim .filtered-out` and edge variants.

### `ProcessDiagram.jsx` (599 lines) — the interactive widget
- `cytoscape.use(dagre)`; `runLayout(cy, dfg)` — Dagre TB layout
  (`nodeSep 48, edgeSep 24, rankSep 68`), fit deferred to `layoutstop` + double-rAF,
  zoom capped at 1.15 after fit; on failure falls back to preset `levelPositions`.
- `Toggle` — accessible switch (`role="switch"`, `aria-checked`), iOS-pill styling.
- `DetailRow` — label/value line for the detail card.
- Component state: `selected` (node|edge|null), `search`, `minFreq` slider,
  `hideInfrequent`, `perfOn` (performance colouring), `freqLabels`, `tooltip`, `viewport` (minimap).
- Cytoscape instance created **once** (refs for cy/pulse/raf/dfg/state); destroyed on unmount.
  - `tap` node/edge/background → select/deselect; hover `mouseover/mousemove/mouseout`
    → tooltip (events + avg incoming wait, or transitions + avg/max); pan/zoom/drag/resize hides tooltip + schedules minimap.
  - Escape key clears selection.
  - Bottleneck edge **pulse**: width oscillation animation (750ms ease-in-out,
    cancellable via `pulseRef`); static highlight if animation unavailable.
  - `applyVisualState()` — batch-applies classes without rebuilding: edge
    filtering by `minFreq`/`hideInfrequent` (threshold `max(minFreq, hide?2:1)`),
    `perf-off`, selection neighbourhood highlight (predecessors+successors),
    search-hit dimming (all via `stateRef` to avoid stale closures).
  - Rebuild effect on `dfg` change: replace elements+stylesheet, relayout, clear
    selection, restart pulse, schedule minimap. Separate effects keep minimap
    in sync and update `nameLabel`s in place for the frequency-labels toggle.
- Toolbar: search input (Enter centres first hit), **Min frequency** range 1…maxCount
  with `N×` badge, toggles *Performance / Frequency labels / Hide infrequent paths*,
  zoom in/out (×1.25/×0.8 about container centre), Fit, Reset (clears search/filters/selection + relayout).
- Canvas `h-[560px]`, grab cursor, `wheelSensitivity 1.2`, zoom ∈ [0.15, 2.5], no box selection.
- **Minimap:** SVG (176×116, ≥sm) of node rects + viewport extent; click → `cy.center`; selected node in accent-2.
- **Detail card** (top-right overlay): node → events, avg incoming wait, start/end
  flags, *Centre activity*, incoming/outgoing edge lists; edge → transitions,
  avg/max wait, share of departures from source. Close button.
- Empty dfg → *"No process graph to display."*

---

## 16. Frontend — `Charts.jsx` (8 visualisations)

469 lines. Registers Chart.js (`CategoryScale, LinearScale, BarElement, Tooltip, Legend`).
`token(name)` reads CSS variables (canvas can't). `barDefinition(...)` builds a
TanStack `defineChart` bar spec (band x-scale padding 0.25, linear nice/grid y,
tooltip; when `yTickFormat` given, ticks + tooltip show durations).

| Export | Library | Data | Notes |
|---|---|---|---|
| `ActivityFrequencyChart({data})` | TanStack `barY` | `activity_frequency` | accent bars, h=260 |
| `CaseDurationChart({data})` | TanStack `barY` | `cases[].duration_hours` | **deterministically sample to ≤1000 bars** (stride) for huge logs; duration ticks/tooltips |
| `BottleneckChart({edges})` | **Chart.js** horizontal bar | top 8 edges by `avg_hours` | labels truncated to 26 chars (`source to target`); #1 bar accent, rest paper-3; tooltip: avg/max/count; duration-formatted x ticks |
| `IncomingWaitChart({dfg})` | TanStack `barY` | edges re-aggregated per target (count-weighted), top 10 | Note: duplicates backend `node_avg_incoming_hours` client-side |
| `CaseStartsChart({cases})` | TanStack `areaY` | count by `start` date (YYYY-MM-DD) | fill opacity 0.35, stroke 2 |
| `CasePathChart({activities, ariaLabel})` | **hand-rolled canvas** | one case's activity list | vertical flowchart in hover tooltip: ≤9 steps shown, else first 4 + dashed "… N more steps" pill + last 4; word-wrap by measured canvas text (single-word overflow trimmed with `…`); rounded nodes, accent first / accent-2 last borders, arrowheads; DPR-aware (≤2), re-renders on resize + `document.fonts.ready` |
| `DurationEventsChart({cases})` | TanStack `dot` | duration_hours × events | translucent dots r=3.5, no stroke (avoids black overplot on dense logs); duration tooltip |
| `DurationBoxChart({cases})` | TanStack `boxY` | duration by `is_variant` ("Main path"/"Variant") | tooltip ranges `lo–hi` from quartile channels |

All charts are h=260, `role`/ariaLabelled, recomputed with `useMemo` on their data prop.

---

## 17. Frontend — `duration.js` & CSS (tokens/themes)

### `duration.js` (57 lines)
API reports durations in **hours**; this renders them human-readably.
Units: `y`=365.25d, `mo`=365.25/12 d, `d`, `h`, `m`, `s`.
- `formatDuration(hours)` — two largest non-zero units: `5011.41 → "6mo 26d"`,
  `16515.98 → "1y 10mo"`, `1.5 → "1h 30m"`; null/non-finite → `—`; 0/invalid → `0s`.
- `formatDurationShort(hours)` — one unit, 1 decimal: `1.9y`, `6.8mo`, `12d` (≥2d), `3h`, else rounded minutes.

### `tokens.css` (69 lines) — design tokens (Tailwind v4 `@theme static`)
Dark slate/sky theme (Hallmark "brand" restored by request; stamp comment in `index.css`):
- Colours (oklch): `--color-paper 12.9%…264`, `paper-2`, `paper-3`, `ink 96.8%`,
  `ink-2`, `muted`, `rule`, `accent` (sky, 74.6% 0.16 232), `accent-2` (violet),
  `accent-ink`, `focus`, `error`, `success`.
- Type scale `--text-xs…3xl` + display/title/section sizes; fonts Inter (display/body),
  JetBrains Mono (outlier); tracking `-0.02em`; radii card 8px / pill; `--shadow-card: none`.
- `:root` spacing scale (`--space-3xs…4xl`), durations (120/220/420ms), easings,
  `--container: 1440px`, `--gutter: 64px` (→24px ≤60rem), section gaps (→shrinking
  at 60rem/40rem), z-index scale (base 1 → toast 500), `--rule-hair: 1px`.

Tailwind utilities used across JSX (`bg-paper`, `text-muted`, `border-rule`,
`rounded-card`, `font-outlier`, `text-accent`…) are generated from these tokens.

### `base.css` (23 lines) & `index.css` (49 lines)
- `base.css`: border-box reset, body typography/line-height 1.55, antialiasing,
  caret/selection/focus-visible styles, heading rules (balance, wrap), `.lead`,
  `.container` (max-width gutter), tabular-nums `.num`, `.visually-hidden`,
  `[data-slot]` image-overlay helpers, `prefers-reduced-motion` kill-switch.
- `index.css`: `@import "tailwindcss"`, `./tokens.css`, `./base.css` (layer base);
  `overflow-x: clip`; body bg/ink; button transitions + `:active` press (1px),
  disabled state; `label:focus-within` ring; custom scrollbar thumb. Header comments
  record the Hallmark stamp ("shape: app screen · genre: modern-minimal · theme: brand…")
  and pre-emit critique scores (P4 H4 E4 S3 R5 V4).

---

## 18. Data flow, end to end

**Sample path:** page load → `GET /api/health` (header pill) + `GET /api/sample`
(React Query, `staleTime: Infinity`) → Robyn memoises `analyze(sample_df)` →
dashboard renders. *"Load sample data"* just clears upload state + URL param.

**Upload path (wizard):**
1. Drop/browse → `previewUpload` (base64 via XHR with progress; browser cache by SHA-256)
   → `POST /api/import/preview` (server parse + store + dedupe by content hash) →
   preview replace-step shows first 50 rows, column types/missing/invalid,
   delimiter override re-previews.
2. Mapping step — ≥80%-confidence detections preselected; user adjusts; unmapped
   columns default to *keep as custom attribute*.
3. Validate — `POST /api/import/validate` (memoised server+client side; base
   validation cached per upload so row-level tweaks revalidate in ~50ms on 250k rows).
4. Review — fix activities / exclude rows / bulk-exclude / inspect ordering;
   each decision revalidates via the stored `upload_id` only.
5. `POST /api/import` — server re-checks blocking+unresolved (never imports
   silently-discarded rows), `normalize()` → `analyze()` → payload + history UUID;
   client closes wizard, URL gains `?upload=<uuid>`, history panel refreshes.

**History/bookmark path:** `GET /api/import/history` lists metadata; load copies
or `?upload=` restore fetch from server cache — **no re-parse, no re-discovery**.

**Legacy path:** `POST /api/analyze {csv|rows}` still works for pre-mapped logs
(kept for compatibility; `analyzeCsv` client helper exists but the UI no longer calls it).

---

## 19. Caching — every cache, where, and how big

| Layer | Structure | Key | Cap | Survives reload? |
|---|---|---|---|---|
| React Query (`sample`) | TanStack cache, `staleTime: Infinity` | `['sample']` | 1 | No (session) |
| Browser `api.js` | `previewCache` Map | file SHA-256 + delimiter | 5 | No |
| Browser `api.js` | `validateCache` Map | JSON of all validate options | 10 | No |
| Browser `api.js` | `importCache` Map | JSON of all import options | 5 | No |
| Robyn `_SAMPLE_ANALYSIS` | module global | — | 1 | No (per process) |
| Robyn `_ANALYSIS_CACHE` | `OrderedDict` LRU | content/mapping/decisions hash | **3** | No |
| Robyn `_UPLOADS` (+ `_UPLOAD_BY_CONTENT`, `_PREVIEW_CACHE`) | dict + LRU maps | `(sha256, ext, delimiter)` | **3** | No |
| Robyn per-upload `validate_cache` | dict | mapping+excluded+row-options hash | 8 | No |
| Robyn per-upload `validation_cache` (ingestion base) | dict LRU | `(case, activity, timestamp, cost)` | **2** | No |
| Robyn `_HISTORY` | `OrderedDict` LRU | history UUID (stable per import) | **5** | No |

Hashing is SHA-256 everywhere (`hashlib` server-side, `crypto.subtle` client-side).
Eviction is strict LRU (`popitem(last=False)` / delete-first-key).

---

## 20. Bundled datasets

Both live in `datasets/` and are **tracked in git** (~60 MB of the repo).

### `Incident_Management_CSV.csv` — 28,065,706 B, 242,901 data rows
- **Semicolon-delimited**, 11 logical columns: `Case ID;Variant;Priority;Reporter;
  Timestamp;Event;Issue Type;Resolver;Report Channel;Short Description;Customer Satisfaction`
  (first data row: `INC0001;Variant 4;Medium;Alice;17/11/2023 11:17;Ticket created;
  Performance Issue;;Website;Application crash;3` — note empty `Resolver`).
- Timestamps `DD/MM/YYYY HH:MM` (often single-digit hour, e.g. `7:08`) → day-first parsing is load-bearing.
- Intended mapping (exercised by tests): `case_id=Case ID`, `activity=Event`, `timestamp=Timestamp`.
- Known blemish (test-documented): exactly **one** genuinely invalid row in the full
  file — **INC0305 at file line 2336**, whose `Event` cell is a single space
  (`missing_kind: whitespace_only`, Resolver legitimately `Sam`). It must be fixed/excluded in the wizard.
- Detection expected: Case ID→case_id, Event→activity, Timestamp→timestamp via synonyms.

### `Insurance_claims_event_log (2).csv` — 32,513,346 B, 180,000 data rows
- Comma-delimited, 14 columns: `case_id, activity_name, timestamp, claimant_name,
  agent_name, adjuster_name, claim_amount, claimant_age, type_of_policy, car_make,
  car_model, car_year, type_of_accident, user_type`.
- First row: UUID case id, `First Notification of Loss (FNOL)`,
  `2020-09-24 14:08:42.423530` (microsecond ISO), names/amounts/age/policy/car/accident/user_type `RPA`.
- Intended mapping: `case_id`, `activity_name`→activity, `timestamp`; the other
  11 columns become preserved custom/case attributes (claimant/policy/car fields
  are case-constant; agent/adjuster/amount may vary per event).

Neither dataset is referenced by code at runtime (no path in `api.py`/`ingestion.py`) —
they are manual-test fixtures you upload through the wizard.

---

## 21. Tests

**File:** `tests/test_ingestion_validation.py` (419 lines) ·
**Runner:** `uv run python -m unittest discover -s tests -v` (stdlib `unittest`, `test_` classes below).
**Verified locally 2026-12-28: 21 tests ran OK in 7.64s** (see Appendix C).

| Class | Tests | Covers |
|---|---|---|
| `MissingActivityTest` | 5 | Exact row/case/original-values reporting (`row_index/source_row/file_row`, reasons, fixable flag); manual fix revalidates + imports in chronological place; explicit exclusion drops only that row; blank/token fixes (`""`, `NA`, `null`, `"  "`) never accepted; fix never overwrites a present activity |
| `OtherInvalidRowsTest` | 2 | Missing Case ID: reported, excludable, **not** fixable; invalid timestamps (incl. empty): reported + warning code, bulk-exclude path |
| `ChronologicalOrderingTest` | 4 | Out-of-order counts/examples/flags (`auto_sort`, not `deletes_events`), stable normalization loses/duplicates nothing, `source_row` tracking; identical timestamps keep source order; duplicate events preserved (warning count 2, both kept); custom attributes preserved + input frame untouched (deep-copy equality) |
| `CacheTest` | 1 | Cached base object identity reused across fix/exclude revalidations; counters adjusted per changed row; different timestamp column ⇒ new base (cache size 2) |
| `AnalyzeIntegrationTest` | 1 | `api.analyze` sorts chronologically, hides `source_row` from attributes, sets `source_rows_preserved` (imports `api.py`, hence Robyn route-registration log noise) |
| `LargeDatasetTest` | 1 | **250,000 events** (25k cases × 10, shuffled, 1 blank Activity at 123,456): validate 1.03s, cached revalidate 0.05s, normalize 0.68s (asserted revalidate < first, total < 60s); exact source-row set preserved; chronological after normalize (groupby diffs ≥ 0) |
| `IncidentCsvRegressionTest` | 6 | Supplied 4-row incident sample: `;` parse, mapping suggestions, empty Resolver valid, day-first (`05/08/2023` = 5 Aug), blank/whitespace/delimiter-only lines ignored without shifting later `source_row`/`file_row`, the real INC0305 whitespace-Event diagnostic (`raw_value=" "`, `missing_kind="whitespace_only"`), case/whitespace-tolerant mapping resolution |
| `MissingKindClassificationTest` | 1 | `null / NaN / empty_string / whitespace_only / missing_token` distinguished, raw values echoed faithfully, parsed always `None` |

No frontend tests, no API integration tests beyond the one `analyze()` test, no fixtures directory.

---

## 22. Configuration, ports, CORS

| Knob | Value | Where |
|---|---|---|
| API bind | `127.0.0.1:8080` | `api.py` `app.start(...)` |
| Frontend dev port | `5173` | `vite.config.js` `server.port` |
| Dev proxy | `/api` → `http://127.0.0.1:8080` | `vite.config.js` |
| CORS origins | `http://localhost:5173`, `http://127.0.0.1:5173`, headers `*` | `api.py` `ALLOW_CORS` |
| Python | `>=3.12`, pinned `3.12` | `pyproject.toml`, `.python-version` |
| Timestamp parsing | `format="mixed", dayfirst=True` everywhere | `ingestion._parse_timestamps`, `api.analyze` |
| URL state | `?upload=<history-uuid>` | `App.jsx` sync helpers |
| Env vars / `.env` | **none** | — |

---

## 23. Design decisions & invariants

1. **Never guess silently.** Detection leaves ambiguous roles unassigned;
   the wizard preselects only ≥0.8 confidence. Data signals boost header
   candidates but never assign required fields alone.
2. **Never invent data.** A missing Activity is never synthesised; fixes come
   only from the user, only for rows whose sole problem is that missing field,
   and blank/token "fixes" are rejected server-side too.
3. **Never silently drop.** Invalid rows block import until fixed or explicitly
   excluded (individually or via the visible bulk button); every exclusion is
   counted in `excluded_events`. Completely-empty *lines* are the sole exception
   (they are not events), and blank-line positions still count in row numbers.
4. **Sorting reorders only.** Stable mergesort by (Case ID, Timestamp) in both
   `normalize()` and `analyze()`; identical timestamps keep source order;
   duplicates are preserved and merely warned about; `source_row` makes every
   event traceable to its origin row.
5. **Raw fidelity.** Parse-time cleaning preserves whitespace-only cells verbatim
   so diagnostics can show exactly what was in the file vs. what was parsed.
6. **Cache everything repeatable** (browser → preview → validation-base →
   validation-report → analysis → history), each layer bounded LRU so memory
   stays predictable; revalidation after one row edit reuses the parsed base.
7. **Backend owns discovery; frontend owns presentation.** The browser never
   runs PM4Py; Cytoscape/Charts only render the §8 payload (with documented
   client-side fallbacks for older payloads in `processGraph.js`).
8. **Attributes are preserved, not dropped.** Unmapped columns flow through
   normalization → PM4Py event attributes → case table, classified case- vs
   event-level at ≥98% within-case constancy.
9. **Bounded rendering on big logs.** Case table batches of 100, case-duration
   chart strides to ≤1000 bars, preview caps at 50 rows, invalid-row detail
   caps at 100 (totals always exact).

---

## 24. Known limitations, quirks & risks

- **In-memory everything.** Restarting the API loses uploads, previews,
  analyses and history; bookmarked `?upload=` links then expire (the UI
  explains this). Single-process by design — no sharing/scaling.
- **Tiny cache caps.** 3 uploads / 3 analyses / 5 history entries: uploading a
  4th file evicts the oldest analysis context (history load still works while
  the history entry survives).
- **Whole-log transport.** Files travel as base64 JSON (preview) and analyses
  return *every case* in one payload — fine locally, costly at 250k rows
  (no server pagination; the UI batches rendering instead).
- **Inductive tree cost.** `discover_process_tree_inductive` on very large,
  highly-variant logs can be slow/memory-heavy; it runs synchronously in-request.
- **No auth / no input-size limits.** Localhost-only bind + CORS mitigate, but
  there is no upload-size cap, rate limit, or sanitisation beyond pandas parsing;
  XES parsing uses `ElementTree.iterparse` (no XXE protections/test coverage).
- **`README.md` is empty** and `pyproject.toml` description is the scaffold
  placeholder (*"Add your description here"*). This file is the documentation.
- **`main.py` is a stub**; the real entry is `api.py`. `process_mining.py`
  opens GUI viewers (needs graphviz/display) and runs at import time.
- **Dead/duplicate bits:** `analyzeCsv()` exported but unused by the UI;
  `@gsap/react` declared but unused; `IncomingWaitChart` recomputes what the
  API already sends as `node_avg_incoming_hours`; both `package-lock.json` and
  `bun.lock` tracked (choose one); `frontend/.hallmark/before.*` describe the
  superseded black/gold design (33 fails) — current slate/sky tokens postdate them.
- **Robyn quirks:** `request.json` accessed defensively (method vs property
  across versions); importing `api.py` (as the integration test does) registers
  routes and prints Robyn banners to stderr.
- **Frontend:** no router (URL state is just `?upload=`), no error boundary,
  `@tanstack/charts` is a pre-1.0 API used at face value, Chart.js only for one chart.
- **Datasets in git:** ~60 MB of CSVs committed to history; consider Git LFS or release attachments.
- **`frontend/dist/`** on disk is a stale local build (gitignored) — rebuild before serving statically.

---

## 25. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Header pill says **API offline** | Backend not running, or on a different port — start `uv run python api.py` (:8080) |
| History error *"404 — API server is running old code"* | Restart `api.py` to pick up current routes |
| *"Upload expired or not found"* | Upload evicted (cap 3) or API restarted — re-upload the file |
| *"Upload link expired"* banner | `?upload=` id no longer in the 5-entry server history (restart/eviction) — upload again for a fresh link |
| Wizard stuck with invalid rows | Each row needs an Activity (fixable rows only) or explicit exclusion; use *Exclude all* for bulk |
| CSV shows one giant column | Wrong delimiter — use the Preview step's delimiter selector (auto-detect reads the header) |
| Dates a month off (05/08 → May) | Should not happen: parsing is day-first everywhere; check you are importing through the wizard/`analyze` path, timestamps `DD/MM/YYYY` |
| Very large log feels slow | Discovery is synchronous PM4Py; rendering is batched/sampled, but the JSON payload contains all cases — expect seconds, not magic |
| `process_mining.py` crashes at the view step | Needs graphviz + a GUI; it is a demo script — use the web app instead |

---

## 26. Glossary

- **Event log** — table of events; each event belongs to a case and has an activity + timestamp (plus optional attributes).
- **Case** — one end-to-end instance (order, claim, incident) = value of the case-id column.
- **Activity** — a lifecycle step/event name (`Ticket created`, `Payment Processed`, …).
- **DFG (directly-follows graph)** — nodes = activities, edges = observed adjacencies with counts/wait times; the app's main diagram.
- **Variant** — a distinct activity sequence a case takes; the most frequent is the *main path*.
- **Inductive process tree** — PM4Py's structured process model, shown as text under the diagram.
- **Bottleneck** — transition with the highest average waiting time between its two activities.
- **XES** — the IEEE event-log XML format; canonical names `concept:name`, `time:timestamp`, `case:concept:name`, `org:resource`, `org:group`, `lifecycle:transition`.
- **Source row** — 1-based position of an event in the uploaded file (header excluded); *file row* = source row + 1.
- **Robyn** — Python web framework (Rust core) serving `api.py`.

---

## Appendix A — tracked files (git)

31 files (`git ls-files`): `.gitignore`, `.python-version`, `README.md`, `api.py`,
`datasets/Incident_Management_CSV.csv`, `datasets/Insurance_claims_event_log (2).csv`,
`frontend/.gitignore`, `frontend/.hallmark/.gitignore`, `frontend/.hallmark/preflight.json`,
`frontend/bun.lock`, `frontend/index.html`, `frontend/package-lock.json`,
`frontend/package.json`, `frontend/src/App.jsx`, `frontend/src/api.js`,
`frontend/src/base.css`, `frontend/src/components/Charts.jsx`,
`frontend/src/components/ImportWizard.jsx`, `frontend/src/components/ProcessDiagram.jsx`,
`frontend/src/components/processGraph.js`, `frontend/src/duration.js`,
`frontend/src/index.css`, `frontend/src/main.jsx`, `frontend/src/tokens.css`,
`frontend/vite.config.js`, `ingestion.py`, `main.py`, `process_mining.py`,
`pyproject.toml`, `tests/test_ingestion_validation.py`, `uv.lock`.

Ignored on disk: `.venv/`, `__pycache__/`, `tests/__pycache__/`, `frontend/node_modules/`,
`frontend/dist/`, `frontend/.hallmark/before.json`, `before.txt`, `shots/`, and (until now) `allinfo.md`.

## Appendix B — signatures index

**Python — `ingestion.py`:** `is_missing`, `_missing_mask`, `_clean_str_series`,
`_raw_str_series`, `_clean_str_frame`, `_parse_xes`, `_parse_timestamps`,
`detect_delimiter`, `parse_upload`, `_sample`, `_norm`, `_header_score`,
`_role_candidates`, `_assign_roles`, `_column_levels`, `detect_columns`,
`suggest_mappings`, `_orig_positions`, `_event_ref`, `_resolve_column`,
`_resolve_mapping`, `_missing_kind`, `_activity_diagnostic`, `_coerce_row_index`,
`_parse_row_fixes`, `_parse_excluded_rows`, `_empty_ordering`,
`_compute_base_validation`, `_get_base_validation`, `_ordering_examples`,
`validate`, `normalize`.

**Python — `api.py`:** `_num`, `_sha256`, `_cache_key`, `_cache_get`, `_cache_put`,
`analyze`, `health`, `sample`, `_request_json`, `analyze_upload`, `_evict_upload`,
`_store_upload`, `_validate_cached`, `_record_history`, `_get_upload`,
`import_preview`, `_row_options`, `import_validate`, `import_run`,
`import_history_list`, `import_history_load`, `import_history_clear`.

**JS — `api.js`:** `parse`, `setCache`, `fileCacheKey`, `optionsKey`, `fetchSample`,
`analyzeCsv`, `fetchHealth`, `fileToBase64`, `postJson`, `previewUpload`,
`validateUpload`, `importUpload`, `fetchHistory`, `loadHistoryItem`, `clearHistory`.

**JS — `App.jsx`:** `syncUploadParam`, `uploadLink`, `Panel`, `CasePathTooltip`,
`LegendChip`, `AnimatedFigure`, `Skeleton`, `App` (default).

**JS — `ImportWizard.jsx`:** `formatSize`, `InvalidRowCard`, `ProgressBar`,
default `ImportWizard` (inner: `startPreview`, `suggestionHint`, `usedElsewhere`,
`setRole`, `cleanMapping`, `rowFixList`, `refreshValidation`, `applyActivityFix`,
`undoActivityFix`, `excludeRow`, `undoExclusion`, `setExcludeAll`, `goToReview`, `doImport`).

**JS — `ProcessDiagram.jsx`:** `runLayout`, `Toggle`, `DetailRow`, default `ProcessDiagram`
(inner: `stopPulse`, `startPulse`, `scheduleViewport`, `applyVisualState`, `zoomBy`,
`centreNode`, `resetView`, `onSearchEnter`, `onMinimapClick`).

**JS — `processGraph.js`:** `token`, `tokenColor`, `lerpColor`, `nodeFrequency`,
`nodeAvgWait`, `graphStats`, `buildElements`, `levelPositions`, `buildStylesheet`.

**JS — `Charts.jsx`:** `token`, `barDefinition`, `ActivityFrequencyChart`,
`CaseDurationChart`, `BottleneckChart`, `IncomingWaitChart`, `CaseStartsChart`,
`wrapPathLabel`, `pathSteps`, `layoutCasePath`, `roundRectPath`, `drawCasePath`,
`CasePathChart`, `DurationEventsChart`, `DurationBoxChart`.

**JS — `duration.js`:** `toValidHours`, `formatDuration`, `trimDecimal`, `formatDurationShort`.

## Appendix C — verification performed

- Read **every** first-party file listed in §3 (all `.py`, `.jsx`, `.js`, `.css`,
  `.html`, `.toml`, `.json`, `.gitignore`, plus dataset headers/row counts and
  `uv.lock` package list) — this document is derived from that reading, not from the (empty) README.
- Counted dataset rows/sizes and confirmed headers/first rows.
- Ran the test suite: `python -m unittest discover -s tests -v` →
  **21 tests OK in 7.636s**; large-dataset timings printed by the suite:
  *250k rows — first validate 1.03s, cached revalidate 0.05s, normalize 0.68s*.
- Confirmed git state: one commit (`ac233d0`, "init", 2026-12-28), 31 tracked
  files, ignored artefacts as listed in Appendix A.
- Cross-checked frontend imports against `package.json` (hence the unused
  `@gsap/react` note) and endpoints in `api.py` against callers in `api.js`.

---

## 30. AI layer (Phases 1–5, added on `feature/agentic-ai`)

### Architecture

```
React (:5173)  →  api.py (:8080)  →  ai-service (127.0.0.1:8091, Bun)  →  OpenCode 2.6.7 embedded host  →  provider
```

- **`ai-service/`** (Bun, exact deps `@opencode/sdk@2.6.7`, `@opencode/plugin@2.6.7`):
  - `config.js` — repo/runtime paths (`data/ai/`), clean `XDG_CONFIG_HOME`
    (`data/ai/opencode-config`), empty sandbox (`data/ai/sandbox`), SQLite DB
    (`data/ai/opencode.db`), shared token (`AI_SIDECAR_TOKEN` env or
    `data/ai/token`, atomic exclusive create, mode 0600), `AI_SIDECAR_PORT`
    default 8091, host fixed `127.0.0.1`.
  - `plugin.js` — agent `pm-analyst` (steps 50, generic system prompt), explicit
    deny rules for every built-in tool (read/edit/write/glob/grep/list/shell/
    bash/subagent/task/question/webfetch/websearch/external_directory/
    apply_patch/patch/todowrite/skill/lsp/mcp/docs), permission evaluate hook
    force-allows only the 8 custom read-only tools and force-denies everything
    else; registers the tools via `ctx.tool.transform`.
  - `tools.js` — `list_facts`, `get_fact`, `get_edge_stats`, `get_variant`,
    `compare_variants`, `get_case_summary`, `segment`, `submit_plan` with strict
    JSON schemas, input validation, no-context errors, output caps (≤20 KB),
    live trace entries/step labels, `max_steps` enforcement, once-only
    `submit_plan`.
  - `opencode-host.js` — embedded host singleton/retry, catalog (chat models
    only, `tools` flag, safe credential metadata only — raw credential values
    never leave), `saveProviderApiKey`, `testConnection` (45 s cap, session
    removed in `finally`), `runPlan` (session create in sandbox, context bound,
    optional timeout only when positive `timeout_ms`, permission auto-reject
    watchdog, step-limit interrupt, transcript extraction, session removal in
    `finally`), `getPlanStatus`, `cancelPlan`, permission watcher, `closeHost`.
  - `server.js` — Bearer auth on every route, `GET /health`, `GET /providers`,
    `POST /providers/refresh`, `POST /providers/key`, `POST /test`,
    `POST /plan`, `GET /plan/status`, `POST /cancel`; 2 MB body cap;
    `idleTimeout:255` + whitespace keepalive for long/infinite plan calls;
    request log only method/path/status/duration; SIGINT/SIGTERM shutdown.
  - `tools.test.js` — 22 Bun tests for tools/permissions (no real model calls).
- **`ai/`** (Python, stdlib + pandas):
  - `settings.py` — gitignored `ai-settings.json`, atomic locked writes,
    defaults (enabled off, auto_generate off, timeout_seconds 0 = infinite,
    max_agent_steps 8, sharing_level 1, sample_rows 20, debug_logging off),
    strict validation, secret keys never stored/returned.
  - `client.py` — token handling, `SidecarError`/`SidecarUnavailable`, safe
    error redaction, endpoints: health/providers/refresh/save_provider_key/
    test_connection/plan_request (returns `/plan` result shapes even on error)/
    plan_status/cancel_plan.
  - `facts.py` — deterministic event-level facts (wait_edge + wait_overview,
    variants/tail/slow, rework repeat/self-loop/loop, endings start/end/
    unfinished, duration distribution/outliers, volume with date threshold,
    segments with minimum group size, resources without names, data_quality);
    `facts_digest`.
  - `plan.py` — 7-chart catalog + eligibility ("hide when" rules) and
    deterministic digit-free `build_rule_plan`.
  - `redact.py` — sharing levels 1–3, case aliases, PII/free-text/identifier
    detection, categories and sample rows, caps/truncation metadata,
    `payload_size_bytes`.
  - `schemas.py` — strict plan validation/sanitization (digits rejected, markup
    stripped, unknown/ineligible ids dropped, `min_frequency` clamped, caps).
  - `cache.py` — thread-safe bounded `PlanCache` and key helper (facts hash +
    provider + model + sharing + prompt version).
  - `jobs.py` — threaded job manager: `queued → running (step, trace) → done |
    failed | cancelled`, exclusive per `(kind, analysis_id)`, immediate cancel
    with cancel hook, bounded LRU (50).
  - `service.py` — `AnalysisStore` (bounded LRU 24, stable `analysis_id`),
    model payload builder (+ chart catalog/valid refs), redacted tool context,
    plan runner (prompt `plan_v2`, agent tools, cache, one validation retry,
    rule fallback, tokens/cost/latency/cached meta), Ask runner (prompt
    `ask_v1`, answer validation/citations/refs, fallback), preview, jobs API.
  - `fixes.py` — deterministic fix candidates (delimiter/role/exclude_column/
    fill_activity/exclude_row/merge_activities) and optional AI enrichment
    limited to rewriting `why`/confidence of existing candidate ids; model
    prompt strips case ids/raw cells; rule-based fallback. `auto=True`
    (wizard step auto-fetch) skips the model unless `auto_generate` is on;
    explicit Refresh sends `auto=False`. Accepted metadata records
    `ai_suggested`, `source` (`ai`/`rule_based`), `model`/`provider_id`/
    `model_id`; API response includes `upload_id`.
  - `prompts/` — `plan_v1.txt`, `plan_v2.txt` (agentic plan), `ask_v1.txt`,
    `fixes_v1.txt`, loaders/version constants (`PLAN_PROMPT_VERSION="v2"`,
    `ASK_PROMPT_VERSION="v1"`, `FIXES_PROMPT_VERSION="v1"`).
  - `ai/__init__.py` package marker.
- **`api.py`** additions:
  - Analysis responses include additive `analysis_id`; facts + sample rows are
    stored in `_AI.store` for `/api/sample`, `/api/analyze`, `/api/import`,
    history load, and cached-import rebuild (no re-discovery).
  - Upload entries store `delimiter`, `header_line`, `columns` for fix
    suggestions; `_row_options` includes cleaned `activity_aliases`;
    `_clean_ai_fixes` sanitizes accepted suggestion metadata; import meta gains
    `activity_aliases` and `ai_fixes`.
  - New endpoints: `GET /api/ai/status`, `GET /api/ai/providers`,
    `POST /api/ai/providers/refresh`, `GET/POST /api/ai/settings`,
    `POST /api/ai/test`, `POST /api/ai/provider-key`, `POST /api/ai/preview`,
    `POST /api/ai/plan`, `POST /api/ai/job`, `POST /api/ai/cancel`,
    `POST /api/ai/suggest-fixes`, `POST /api/ai/ask`.
  - `_origin_guard` before-request middleware returns JSON 403 for unexpected
    `Origin`; `_ai_post_guard` requires JSON Content-Type on AI POSTs; blocking
    sidecar calls run through `asyncio.to_thread` so `/api/health`/imports stay
    responsive.
- **`ingestion.py`**: `validate()`/`normalize()` accept `activity_aliases`
  (dict or list forms, cleaned, no blank/token targets, single pass, never
  mutates input df); base-validation cache key includes sorted alias items;
  report adds `activity_aliases`/`activity_aliases_applied`; `ai/fixes.py` and
  the import wizard reuse the existing `row_fixes`/`excluded_rows` paths.
- **Frontend**:
  - `components/Panel.jsx` shared Panel; `SettingsView.jsx` (AI toggle,
    providers/connection state, API key, CLI OAuth commands, refresh, chat model
    search with Tools badge, behaviour incl. infinite timeout default, sharing
    levels/columns/warnings, provider statement, exact payload preview, test &
    save, sidecar-down/unconfigured/saved-model-missing states).
  - `components/AiInsightsPanel.jsx`, `AiJobProgress.jsx`, `PlanCharts.jsx`,
    `AskPanel.jsx`, `aiFacts.js`, `chartCatalog.js` (mirrors backend chart ids),
    `ProcessDiagram.jsx`/`processGraph.js` (presets apply once, manual changes
    preserved, Reset to default, highlight refs → `n0…`/`e0…` elements using
    selection/`hl-path` styles, centring), `App.jsx` (AI/Classic view persisted
    in localStorage, ?view=settings preserving ?upload=, plan job polling/cancel/
    retry, stale result cancellation, highlight→diagram/variant/case rows,
    Ask panel, metadata & "AI-generated, check before acting" label).
  - `components/ImportWizard.jsx` + `FixSuggestions.jsx`: per-step suggestion
    cards, Accept/Dismiss/Accept all per type, Undo (aliases restore + revalidate),
    first-100 invalid-rows notice, accepted metadata sent as `ai_fixes` + aliases,
    manual wizard unchanged.
  - `api.js`: AI provider/settings/test/key helpers plus plan/job/cancel/preview/
    suggest-fixes/ask; `validateUpload`/`importUpload` carry `activityAliases`
    and `aiFixes` in bodies/cache keys; `getAi*` exports.
- **Other**: `scripts/dev.py` one-command launcher (Windows child tree kill,
  shared token env); `.gitignore` adds `/data/`, `/ai-settings.json`,
  `ai-service/node_modules/`; README rewritten with setup/AI/privacy/verification.
- **Tests (total now 255 Python + 22 Bun)**:
  - Phase 1: `test_ai_settings.py` (23), `test_ai_client.py` (24),
    `test_ai_api.py` (17: guard/Origin/Content-Type, settings, status, test/key
    proxy, no key echo), `test_ai_client_plan.py` (4).
  - Phase 2: `test_ai_facts.py` (20), `test_ai_rule_plan.py` (12),
    `test_ai_redaction.py`, `test_ai_validation.py`, `test_ai_cache.py` (64),
    `test_ai_jobs.py` (16 incl. live trace).
  - Phase 3–5: `test_ai_service.py` (29: rule/AI/fallback/retry/cache/cancel/
    duplicate/status trace/preview levels + resource blocking + injection
    handling/Ask validation/fallback/API slow-job non-blocking/suggest-fixes
    endpoint + accepted metadata source), `test_ai_fixes.py` (16 incl. AI
    enrichment-only constraints, auto-fetch vs auto_generate gating, INC-style
    blank fill, neighbour context, merge aliases + undo, AI-off no calls,
    fallback), `test_ingestion_aliases.py` (9).
  - All existing 21 ingestion tests still pass; `analysis_id` is additive.
  - Verified against real sidecar with `deepseek/deepseek-flash`: connection test
    OK in 2.2 s; real agentic sample plan via tools `get_variant`,
    `compare_variants`, `submit_plan` in 15.6 s; Ask answered with citations +
    diagram refs; Incident real plan valid in 22.3 s (payload 44,286 B); Insurance
    real plan valid in 29.2 s (payload 43,245 B); INC0305 blank Activity gets
    neighbour-based fill suggestion (row 2335, source file row 2336) with
    before/after + neighbours. Session tables (`session_v2`, `session_message`,
    `session_part`, `event`, `permission`) are empty after requests; the sidecar
    DB retains schema/projects/KV and imported credentials (no raw keys exposed).

*End of `allinfo.md`.*
