"""Robyn API for process-mining-ai.

Run:  uv run python api.py   (listens on http://127.0.0.1:8080)
"""

import asyncio
import base64
import hashlib
import io
import json
import uuid
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timezone

import pandas as pd
import pm4py
from robyn import ALLOW_CORS, Response, Robyn, jsonify

from appdb import get_db as _get_db
from ai import client as ai_client
from ai import facts as ai_facts
from ai import fixes as ai_fixes
from ai import service as ai_service
from ai import settings as ai_settings
from ingestion import (
    SOURCE_ROW_COLUMN,
    _clean_activity_aliases,
    detect_columns,
    normalize,
    parse_upload,
    suggest_mappings,
    validate,
)

app = Robyn(__file__)
ALLOWED_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


@app.before_request()
def _origin_guard(request):
    """Reject unexpected browser origins with a readable JSON error before
    the CORS middleware turns them into an empty 403 response."""
    origin = request.headers.get("Origin")
    if origin and origin not in ALLOWED_ORIGINS:
        return Response(
            status_code=403,
            headers={"Content-Type": "application/json"},
            description=json.dumps({"error": "Unexpected Origin header"}),
        )
    return request


ALLOW_CORS(app, origins=list(ALLOWED_ORIGINS), headers="*")

# Same sample e-commerce data as process_mining.py
SAMPLE_DATA = [
    ["Order 1", "Order Received", "2026-12-01 09:00:00"],
    ["Order 1", "Payment Processed", "2026-12-01 09:05:00"],
    ["Order 1", "Inventory Checked", "2026-12-01 09:10:00"],
    ["Order 1", "Product Shipped", "2026-12-01 10:00:00"],
    ["Order 1", "Order Delivered", "2026-12-02 12:00:00"],
    ["Order 2", "Order Received", "2026-12-01 10:00:00"],
    ["Order 2", "Payment Processed", "2026-12-01 10:10:00"],
    ["Order 2", "Inventory Checked", "2026-12-01 10:20:00"],
    ["Order 2", "Product Shipped", "2026-12-02 09:00:00"],
    ["Order 2", "Order Delivered", "2026-12-03 11:00:00"],
    ["Order 3", "Order Received", "2026-12-02 09:00:00"],
    ["Order 3", "Payment Processed", "2026-12-02 09:05:00"],
    ["Order 3", "Inventory Checked", "2026-12-02 09:15:00"],
    ["Order 3", "Product Shipped", "2026-12-02 11:00:00"],
    ["Order 3", "Order Delivered", "2026-12-03 10:00:00"],
    ["Order 4", "Order Received", "2026-12-03 09:00:00"],
    ["Order 4", "Payment Processed", "2026-12-03 09:10:00"],
    ["Order 4", "Inventory Checked", "2026-12-03 09:20:00"],
    ["Order 4", "Inventory Restocked", "2026-12-04 10:00:00"],
    ["Order 4", "Product Shipped", "2026-12-05 09:00:00"],
    ["Order 4", "Order Delivered", "2026-12-06 12:00:00"],
    ["Order 5", "Order Received", "2026-12-04 09:00:00"],
    ["Order 5", "Payment Processed", "2026-12-04 09:05:00"],
    ["Order 5", "Inventory Checked", "2026-12-04 09:15:00"],
    ["Order 5", "Product Shipped", "2026-12-04 12:00:00"],
    ["Order 5", "Order Delivered", "2026-12-05 10:00:00"],
]


def _num(x, nd=2):
    return round(float(x), nd)


# --------------------------------------------------------------- caching
# Processed results are cached by a hash of their inputs, so uploading
# the same file again (with the same mapping/row decisions) returns the
# stored analysis instead of re-parsing and re-running PM4Py discovery.
# Bounded LRU caches: an analysis can be large on big logs.
_ANALYSIS_CACHE = OrderedDict()
_MAX_CACHED_ANALYSES = 3
_SAMPLE_ANALYSIS = None

# AI orchestration (bounded analysis/facts lookup, plan cache, background jobs).
_AI = ai_service.AIService()


def _extract_sample_rows(df, attributes, limit=50) -> list[dict]:
    """Keep a small bounded local sample of attribute columns for level-3 sharing."""
    attrs = [
        str(a) for a in (attributes or [])
        if a is not None and str(a) != SOURCE_ROW_COLUMN
    ]
    if not attrs or df is None or len(df) == 0:
        return []
    present = {str(c): c for c in df.columns}
    columns = [(a, present[a]) for a in attrs if a in present]
    if not columns:
        return []
    rows = []
    for _, row in df.iloc[: max(1, int(limit))].iterrows():
        item = {}
        for name, column in columns:
            value = row[column]
            try:
                text = "" if value is None or pd.isna(value) else str(value)
            except (TypeError, ValueError):
                text = str(value)
            item[name] = text[:300]
        rows.append(item)
    return rows


def _register_analysis(analysis_id, analysis, facts, quality=None, sample_rows=None):
    return _AI.store.register(
        analysis_id,
        analysis=analysis,
        facts=facts,
        quality=quality,
        sample_rows=sample_rows,
    )


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _cache_key(payload) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return _sha256(canonical.encode("utf-8"))


def _cache_get(cache, key):
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    return None


def _cache_put(cache, key, value, maximum):
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > maximum:
        cache.popitem(last=False)


def analyze(df: pd.DataFrame) -> dict:
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    # Accept both the legacy names and the XES canonical names produced
    # by ingestion.normalize().
    aliases = {
        "case_id": ["case_id", "case:concept:name"],
        "activity": ["activity", "concept:name"],
        "timestamp": ["timestamp", "time:timestamp"],
    }
    rename = {}
    for canonical, names in aliases.items():
        found = next((n for n in names if n in df.columns), None)
        if found:
            rename[found] = canonical
    df = df.rename(columns=rename)
    required = {"case_id", "activity", "timestamp"}
    if not required.issubset(df.columns):
        raise ValueError(f"Event log must contain case, activity and timestamp columns (got {sorted(df.columns)})")
    # Keep optional and unmapped columns: they travel through PM4Py as
    # event attributes instead of being silently dropped.
    df = df.loc[:, ~df.columns.duplicated()]
    # Preserve each event's original source row as metadata (normalize()
    # already adds it; direct /api/analyze uploads get it here). It is
    # carried through PM4Py but excluded from the attribute lists
    # below, so it never shows up as a user attribute.
    if SOURCE_ROW_COLUMN not in df.columns:
        df[SOURCE_ROW_COLUMN] = range(1, len(df) + 1)
    extra_columns = [
        c for c in df.columns if c not in required and c != SOURCE_ROW_COLUMN
    ]
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="raise", dayfirst=True)
    # Stable chronological order per case before PM4Py normalization:
    # identical timestamps keep their relative source order, and no
    # event is dropped, duplicated or added by sorting.
    df = df.sort_values(["case_id", "timestamp"], kind="mergesort").reset_index(drop=True)

    event_log = pm4py.format_dataframe(
        df, case_id="case_id", activity_key="activity", timestamp_key="timestamp"
    )
    dfg, starts, ends = pm4py.discover_dfg(event_log)
    tree = pm4py.discover_process_tree_inductive(event_log)

    # Per-case sequences, durations, variants
    cases, variant_map = [], {}
    for case_id, group in df.groupby("case_id", sort=True):
        seq = tuple(group["activity"].tolist())
        dur_h = _num((group["timestamp"].max() - group["timestamp"].min()).total_seconds() / 3600)
        attributes = {}
        for col in extra_columns:
            present = [v for v in group[col].tolist() if v is not None and str(v) != ""]
            if present:
                attributes[str(col)] = str(present[0])
        cases.append(
            {
                "case_id": str(case_id),
                "duration_hours": dur_h,
                "events": int(len(group)),
                "activities": list(seq),
                "start": str(group["timestamp"].min()),
                "end": str(group["timestamp"].max()),
                "attributes": attributes,
            }
        )
        variant_map.setdefault(seq, []).append(str(case_id))
    variants = [
        {
            "activities": list(seq),
            "count": len(ids),
            "cases": ids,
            "share": _num(len(ids) / len(cases) * 100, 1),
        }
        for seq, ids in sorted(variant_map.items(), key=lambda kv: (-len(kv[1]), kv[1][0]))
    ]
    main_variant = variants[0]["activities"] if variants else []
    for c in cases:
        c["is_variant"] = c["activities"] != main_variant

    # Edge frequency (DFG) + edge waiting time (bottlenecks)
    waits = defaultdict(list)
    for _, group in df.groupby("case_id", sort=True):
        ts = group["timestamp"].tolist()
        acts = group["activity"].tolist()
        for i in range(len(acts) - 1):
            waits[(acts[i], acts[i + 1])].append((ts[i + 1] - ts[i]).total_seconds() / 3600)
    edges = [
        {
            "source": str(a),
            "target": str(b),
            "count": int(n),
            "avg_hours": _num(sum(waits.get((a, b), [0])) / max(len(waits.get((a, b), [])), 1)),
            "max_hours": _num(max(waits.get((a, b), [0]))),
        }
        for (a, b), n in sorted(dfg.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    bottlenecks = sorted(edges, key=lambda e: -e["avg_hours"])

    # Activity order = first appearance (stable left-to-right layout in the UI)
    seen = list(dict.fromkeys(df["activity"].tolist()))
    freq = Counter(df["activity"])

    # Per-activity metrics for the process diagram (additive: existing
    # fields are unchanged). Incoming wait is the mean wait over all
    # traversals into the activity, 0 for start activities.
    incoming = {}
    for activity in seen:
        waits_in = [w for (a, b), ws in waits.items() if b == activity for w in ws]
        incoming[str(activity)] = _num(sum(waits_in) / len(waits_in)) if waits_in else 0

    # Classify preserved attributes: case-level values stay constant
    # within a case, event-level values may change between events.
    case_attributes, event_attributes = [], []
    for col in extra_columns:
        per_case = df.groupby("case_id")[col].nunique(dropna=True)
        frac_single = float((per_case <= 1).mean()) if len(per_case) else 0.0
        (case_attributes if frac_single >= 0.98 else event_attributes).append(str(col))

    return {
        "summary": {
            "cases": int(df["case_id"].nunique()),
            "events": int(len(df)),
            "activities": int(df["activity"].nunique()),
            "variants": len(variants),
            "avg_case_hours": _num(sum(c["duration_hours"] for c in cases) / max(len(cases), 1)),
            "max_case_hours": _num(max((c["duration_hours"] for c in cases), default=0)),
            "source_rows_preserved": True,
        },
        "process_tree": str(tree),
        "dfg": {
            "nodes": [str(a) for a in seen],
            "edges": edges,
            "start_activities": {str(k): int(v) for k, v in starts.items()},
            "end_activities": {str(k): int(v) for k, v in ends.items()},
            "node_frequency": {str(a): int(freq[a]) for a in seen},
            "node_avg_incoming_hours": incoming,
        },
        "variants": variants,
        "cases": cases,
        "bottlenecks": bottlenecks,
        "activity_frequency": [
            {"activity": str(a), "count": int(freq[a])} for a in seen
        ],
        "attributes": [str(c) for c in extra_columns],
        "case_attributes": case_attributes,
        "event_attributes": event_attributes,
    }


@app.get("/api/health")
async def health():
    return jsonify({"status": "ok", "framework": "robyn"})


@app.get("/api/sample")
async def sample():
    global _SAMPLE_ANALYSIS
    analysis_id = ai_service.SAMPLE_ANALYSIS_ID
    if _SAMPLE_ANALYSIS is None:
        df = pd.DataFrame(SAMPLE_DATA, columns=["case_id", "activity", "timestamp"])
        analysis = analyze(df)
        analysis["analysis_id"] = analysis_id
        try:
            facts = ai_facts.compute_facts(df)
        except Exception:  # noqa: BLE001 - keep the dashboard working regardless
            facts = []
        _register_analysis(analysis_id, analysis, facts, sample_rows=[])
        _SAMPLE_ANALYSIS = analysis
    elif analysis_id not in _AI.store:
        # The bounded analysis lookup may have evicted the sample entry:
        # re-register facts without re-running PM4Py discovery.
        try:
            df = pd.DataFrame(SAMPLE_DATA, columns=["case_id", "activity", "timestamp"])
            facts = ai_facts.compute_facts(df)
        except Exception:  # noqa: BLE001
            facts = []
        _register_analysis(analysis_id, _SAMPLE_ANALYSIS, facts, sample_rows=[])
    else:
        _AI.store.get(analysis_id)
    return jsonify(_SAMPLE_ANALYSIS)


def _request_json(request) -> dict:
    # Robyn 0.88: request.json is a method; fall back to parsing the raw body.
    parsed = request.json() if callable(request.json) else request.json
    if isinstance(parsed, dict) and parsed:
        return parsed
    raw = request.body or "{}"
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw)


@app.post("/api/analyze")
async def analyze_upload(request):
    try:
        body = _request_json(request)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"Invalid JSON body: {exc}"})
    try:
        if body.get("csv"):
            cache_key = _cache_key({"csv_sha": _sha256(body["csv"].encode("utf-8"))})
            cached = _cache_get(_ANALYSIS_CACHE, cache_key)
            if cached is not None:
                return jsonify(cached)
            df, _fmt, _delim = parse_upload("upload.csv", body["csv"].encode("utf-8"))
        elif body.get("rows"):
            cache_key = _cache_key({"rows": body["rows"]})
            cached = _cache_get(_ANALYSIS_CACHE, cache_key)
            if cached is not None:
                return jsonify(cached)
            df = pd.DataFrame(body["rows"])
        else:
            return jsonify({"error": "Send JSON with either 'csv' (string) or 'rows' (list of objects)"})
        result = analyze(df)
        analysis_id = ai_service.make_analysis_id({"kind": "analyze", "cache_key": cache_key})
        result["analysis_id"] = analysis_id
        try:
            facts = ai_facts.compute_facts(df)
            sample_rows = _extract_sample_rows(df, result.get("attributes"))
        except Exception:  # noqa: BLE001 - analysis stays usable even if facts fail
            facts, sample_rows = [], []
        _register_analysis(analysis_id, result, facts, sample_rows=sample_rows)
        _cache_put(_ANALYSIS_CACHE, cache_key, result, _MAX_CACHED_ANALYSES)
        return jsonify(result)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


# ------------------------------------------------- import wizard endpoints
# Parsed uploads are kept in memory (bounded) so the validate/import steps
# do not re-upload or re-parse the file. Small, single-process by design.
# Re-uploading identical file bytes (same parser + delimiter) reuses the
# stored upload and its preview instead of parsing/detecting again, and
# successful imports are recorded in SQLite (appdb.py) so recent files can be
# reopened from cache via the history button.

_UPLOADS = {}
_UPLOAD_BY_CONTENT = OrderedDict()  # (sha256, extension, delimiter) -> upload_id
_PREVIEW_CACHE = OrderedDict()      # same content key -> preview payload
_MAX_UPLOADS = 3
# Import history itself is persisted in SQLite (db/app.db via appdb.py) so
# recent uploads — and their ?upload=<uuid> links — survive an API restart.
# Parsed uploads above stay in memory (bounded): only the resulting
# analysis JSON + metadata are stored.


def _evict_upload(upload_id):
    _UPLOADS.pop(upload_id, None)
    for key in [k for k, v in _UPLOAD_BY_CONTENT.items() if v == upload_id]:
        _UPLOAD_BY_CONTENT.pop(key, None)
    for key in [k for k, v in _PREVIEW_CACHE.items() if v.get("upload_id") == upload_id]:
        _PREVIEW_CACHE.pop(key, None)


def _store_upload(df, filename, fmt, content_key=None, delimiter=None, header_line=None):
    if content_key is not None:
        existing_id = _UPLOAD_BY_CONTENT.get(content_key)
        if existing_id is not None and existing_id in _UPLOADS:
            entry = _UPLOADS.pop(existing_id)
            entry["filename"], entry["format"] = filename, fmt
            entry["delimiter"] = delimiter
            entry["header_line"] = header_line
            _UPLOADS[existing_id] = entry  # most-recently used
            _UPLOAD_BY_CONTENT.move_to_end(content_key)
            return existing_id
    upload_id = uuid.uuid4().hex
    # validation_cache: parsed timestamps/codes/ordering per mapping,
    # so revalidating after one row fix or exclusion does not
    # reprocess the whole file (see ingestion._get_base_validation).
    _UPLOADS[upload_id] = {
        "df": df, "filename": filename, "format": fmt, "validation_cache": {},
        "validate_cache": {}, "content_key": content_key,
        "delimiter": delimiter, "header_line": header_line, "columns": None,
    }
    if content_key is not None:
        _UPLOAD_BY_CONTENT[content_key] = upload_id
    while len(_UPLOADS) > _MAX_UPLOADS:
        _evict_upload(next(iter(_UPLOADS)))
    return upload_id


def _validate_cached(entry, mapping, excluded, row_options):
    """validate() memoised per upload: identical mapping + row decisions
    return the stored report instead of revalidating the whole file."""
    key = _cache_key({
        "mapping": mapping, "excluded": sorted(excluded or []), "row_options": row_options,
    })
    cache = entry.setdefault("validate_cache", {})
    if key in cache:
        report = cache.pop(key)
        cache[key] = report  # most-recently used
        return report
    report = validate(
        entry["df"], mapping, excluded=excluded,
        cache=entry["validation_cache"], **row_options,
    )
    cache[key] = report
    while len(cache) > 8:
        cache.pop(next(iter(cache)))
    return report


def _record_history(cache_key, payload):
    """Remember a successful import so it can be reopened from the
    history list without re-processing the file.

    Each distinct import (file content + mapping + row decisions) gets
    a stable UUID: the frontend puts it in the page URL (?upload=<uuid>)
    so the session can be bookmarked/shared and reopened from cache.
    Re-importing the same thing reuses the same UUID."""
    meta, analysis = payload["import"], payload["analysis"]
    summary = analysis.get("summary", {})
    db = _get_db()
    existing_id = db.find_history_id_by_cache_key(cache_key)
    history_id = existing_id or str(uuid.uuid4())
    meta["history_id"] = history_id
    analysis_id = analysis.get("analysis_id")
    if analysis_id:
        meta["analysis_id"] = analysis_id
    db.record_history({
        "id": history_id,
        "cache_key": cache_key,
        "analysis_id": analysis_id,
        "imported_at": datetime.now(timezone.utc).isoformat(),
        "filename": meta.get("filename", ""),
        "format": meta.get("format", ""),
        "rows": meta.get("rows", 0),
        "valid_events": meta.get("valid_events", 0),
        "excluded_events": meta.get("excluded_events", 0),
        "cases": summary.get("cases", 0),
        "events": summary.get("events", 0),
        "activities": summary.get("activities", 0),
        "analysis": analysis,
        "import": meta,
    })
    return history_id


def _get_upload(body):
    entry = _UPLOADS.get(body.get("upload_id", ""))
    if entry is None:
        raise ValueError("Upload expired or not found. Please upload the file again.")
    return entry


def _header_line_from_raw(raw: bytes, extension: str):
    """First non-empty line of a delimited text upload (header suggestion only)."""
    if extension not in ("csv", "txt"):
        return None
    sample = raw[:65536]
    try:
        text = sample.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = sample.decode("latin-1", errors="replace")
    for line in text.splitlines():
        if line.strip():
            return line[:4096]
    return None


@app.post("/api/import/preview")
async def import_preview(request):
    try:
        body = _request_json(request)
        filename = body.get("filename", "upload.csv")
        raw = base64.b64decode(body.get("content_base64", ""))
        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        content_key = (_sha256(raw), extension, body.get("delimiter") or "auto")
        cached = _cache_get(_PREVIEW_CACHE, content_key)
        if cached is not None and cached.get("upload_id") in _UPLOADS:
            return jsonify({**cached, "filename": filename, "cached": True})
        df, fmt, delimiter = parse_upload(
            filename, raw, delimiter=body.get("delimiter") or None
        )
        header_line = _header_line_from_raw(raw, extension)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})
    upload_id = _store_upload(
        df, filename, fmt, content_key=content_key,
        delimiter=delimiter, header_line=header_line,
    )
    columns = detect_columns(df)
    entry = _UPLOADS.get(upload_id)
    if entry is not None:
        entry["columns"] = columns
    payload = {
        "upload_id": upload_id,
        "filename": filename,
        "format": fmt,
        "rows": int(len(df)),
        "delimiter": delimiter,
        "columns": columns,
        "preview_rows": df.head(50).fillna("").astype(str).to_dict("records"),
        "suggestions": suggest_mappings(columns),
    }
    _cache_put(_PREVIEW_CACHE, content_key, payload, _MAX_UPLOADS)
    return jsonify(payload)


def _row_options(body) -> dict:
    """Per-row decisions from the review step: manual Activity fixes
    ([{'row_index': int, 'activity': str}]), individually excluded row
    indexes, accepted activity merges, or the explicit bulk 'exclude every
    invalid row'."""
    return {
        "row_fixes": body.get("row_fixes"),
        "excluded_rows": body.get("excluded_rows"),
        "exclude_all_invalid": bool(body.get("exclude_all_invalid")),
        "activity_aliases": _clean_activity_aliases(body.get("activity_aliases")),
    }


_AI_FIX_TYPES = {
    "delimiter", "role", "exclude_column", "fill_activity", "exclude_row",
    "merge_activities",
}
_AI_FIX_TEXT_FIELDS = {
    "title", "reason", "column", "from", "to", "delimiter", "role",
    "activity", "model", "provider_id", "model_id",
}


def _clean_ai_fixes(value) -> list:
    """Keep only safe metadata for accepted AI suggestions (never secrets)."""
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value[:100]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "").strip()
        if kind not in _AI_FIX_TYPES:
            continue
        model_name = item.get("model")
        model_present = isinstance(model_name, str) and bool(model_name.strip())
        raw_flag = item.get("ai_suggested")
        if isinstance(raw_flag, bool):
            is_ai = raw_flag
        else:
            is_ai = model_present or item.get("source") == "ai"
        source = item.get("source")
        if source not in ("ai", "rule_based"):
            source = "ai" if is_ai else "rule_based"
        entry = {
            "type": kind,
            "ai_suggested": bool(is_ai) if source != "rule_based" else False,
            "source": source,
        }
        for key in _AI_FIX_TEXT_FIELDS:
            raw = item.get(key)
            if isinstance(raw, str) and raw.strip():
                entry[key] = raw.strip()[:300]
        for key in ("row_index", "source_row"):
            raw = item.get(key)
            if isinstance(raw, int) and not isinstance(raw, bool):
                entry[key] = raw
        raw_conf = item.get("confidence")
        if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool):
            entry["confidence"] = max(0.0, min(1.0, float(raw_conf)))
        cleaned.append(entry)
    return cleaned


@app.post("/api/import/validate")
async def import_validate(request):
    try:
        body = _request_json(request)
        entry = _get_upload(body)
        return jsonify(_validate_cached(
            entry, body.get("mapping") or {},
            excluded=body.get("excluded_columns") or [],
            row_options=_row_options(body),
        ))
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/import")
async def import_run(request):
    try:
        body = _request_json(request)
        entry = _get_upload(body)
        mapping = body.get("mapping") or {}
        excluded = body.get("excluded_columns") or []
        row_options = _row_options(body)
        ai_fixes = _clean_ai_fixes(body.get("ai_fixes"))
        # Same file + mapping + row decisions already imported: serve the
        # cached analysis (and refresh its history entry) instead of
        # re-validating, normalizing and re-running PM4Py discovery.
        analysis_key = _cache_key({
            "content": entry.get("content_key"),
            "upload_id": None if entry.get("content_key") else id(entry["df"]),
            "mapping": mapping, "excluded": sorted(excluded),
            "row_options": row_options,
        })
        cached_import = _cache_get(_ANALYSIS_CACHE, analysis_key)
        if cached_import is not None:
            fresh = {
                **cached_import,
                "import": {
                    **cached_import["import"],
                    "activity_aliases": row_options["activity_aliases"],
                    "ai_fixes": ai_fixes,
                },
            }
            analysis_id = fresh["analysis"].get("analysis_id")
            if analysis_id and analysis_id not in _AI.store:
                # The bounded analysis lookup may have evicted this entry:
                # rebuild facts from the still-parsed upload (no re-discovery).
                try:
                    normalized = normalize(
                        entry["df"], mapping, excluded=excluded, **row_options
                    )
                    facts = ai_facts.compute_facts(normalized)
                    sample_rows = _extract_sample_rows(
                        normalized, fresh["analysis"].get("attributes")
                    )
                    _register_analysis(
                        analysis_id, fresh["analysis"], facts, sample_rows=sample_rows
                    )
                except Exception:  # noqa: BLE001
                    pass
            history_id = _record_history(analysis_key, fresh)
            return jsonify({
                **fresh,
                "analysis_id": analysis_id,
                "cached": True,
                "history_id": history_id,
            })
        report = _validate_cached(entry, mapping, excluded, row_options)
        if report["blocking"]:
            return jsonify({
                "error": report["errors"][0]["message"] if report["errors"] else "Validation failed",
                "errors": report["errors"],
                "warnings": report["warnings"],
                "stats": report["stats"],
                "invalid_rows": report["invalid_rows"],
                "ordering": report["ordering"],
            })
        if report["stats"]["invalid_events"] > 0:
            # Never silently discard a row: every invalid event must be
            # repaired (manual Activity) or explicitly excluded first.
            first = report["invalid_rows"][0] if report["invalid_rows"] else None
            where = f" (first at source row {first['source_row']}" + (
                f", Case ID '{first['case_id']}'" if first and first["case_id"] else ""
            ) + (
                f", mapped column '{first['mapped_column']}', "
                f"raw value {first.get('raw_value')!r} ({first.get('missing_kind')})"
                if first and "missing_activity" in first.get("reasons", [])
                else ""
            ) + ")" if first else ""
            return jsonify({
                "error": (
                    f"{report['stats']['invalid_events']} invalid event(s) must be "
                    f"given a valid Activity or explicitly excluded before import{where}"
                ),
                "errors": report["errors"],
                "warnings": report["warnings"],
                "stats": report["stats"],
                "invalid_rows": report["invalid_rows"],
                "ordering": report["ordering"],
                "blocking": True,
            })
        normalized = normalize(entry["df"], mapping, excluded=excluded, **row_options)
        analysis = analyze(normalized)
        analysis_id = ai_service.make_analysis_id({
            "kind": "import", "analysis_key": analysis_key,
        })
        analysis["analysis_id"] = analysis_id
        summary = report["import_summary"]
        stats = report["stats"]
        quality = {
            "excluded_events": int(stats.get("excluded_events") or 0),
            "invalid_events": int(stats.get("invalid_events") or 0),
            "out_of_order_events": int(stats.get("out_of_order_events") or 0),
            "fixed_rows": int(stats.get("fixed_rows") or 0),
            "total_source_rows": int(stats.get("total_source_rows") or 0),
        }
        try:
            facts = ai_facts.compute_facts(normalized, quality=quality)
            sample_rows = _extract_sample_rows(normalized, analysis.get("attributes"))
        except Exception:  # noqa: BLE001 - import still succeeds without facts
            facts, sample_rows = [], []
        _register_analysis(analysis_id, analysis, facts, quality=quality, sample_rows=sample_rows)
        payload = {
            "analysis": analysis,
            "analysis_id": analysis_id,
            "import": {
                "filename": entry["filename"],
                "format": entry["format"],
                "rows": int(len(entry["df"])),
                "total_source_rows": summary["total_source_rows"],
                "valid_events": summary["valid_events"],
                "excluded_events": summary["excluded_events"],
                "invalid_events": summary["invalid_events"],
                "fixed_rows": summary["fixed_rows"],
                "total_cases": analysis["summary"]["cases"],
                "unique_activities": analysis["summary"]["activities"],
                "out_of_order_events": summary["out_of_order_events"],
                "affected_cases": summary["affected_cases"],
                "preserved_custom_attributes": summary["preserved_custom_attributes"],
                "source_rows_preserved": True,
                "attributes": analysis.get("attributes", []),
                "case_attributes": analysis.get("case_attributes", []),
                "event_attributes": analysis.get("event_attributes", []),
                "excluded_columns": excluded,
                "mapped": mapping,
                "warnings": report["warnings"],
                "activity_aliases": row_options["activity_aliases"],
                "ai_fixes": ai_fixes,
            },
        }
        _cache_put(_ANALYSIS_CACHE, analysis_key, payload, _MAX_CACHED_ANALYSES)
        history_id = _record_history(analysis_key, payload)
        return jsonify({**payload, "history_id": history_id})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


# ------------------------------------------------------- import history
# Recent successful imports, newest first. Loading one returns its
# cached analysis — the file is not parsed or discovered again.

@app.get("/api/import/history")
async def import_history_list():
    return jsonify({"history": _get_db().list_history()})


@app.post("/api/import/history/load")
async def import_history_load(request):
    try:
        body = _request_json(request)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"Invalid JSON body: {exc}"})
    entry = _get_db().get_history(body.get("history_id") or body.get("id", ""))
    if entry is None:
        return jsonify({"error": "That upload is no longer in history. Please upload the file again."})
    analysis_id = entry["analysis"].get("analysis_id") or entry.get("analysis_id")
    if analysis_id:
        _AI.store.get(analysis_id)
    return jsonify({
        "analysis": entry["analysis"],
        "analysis_id": analysis_id,
        "import": entry["import"],
        "history_id": entry["id"],
        "cached": True,
    })


@app.post("/api/import/history/clear")
async def import_history_clear(request):
    _get_db().clear_history()
    return jsonify({"history": []})


# --------------------------------------------------------------- AI layer
# The browser only talks to this API. AI requests are proxied to the local
# Bun sidecar (127.0.0.1) with a shared token; the sidecar is the only code
# that imports OpenCode. A missing sidecar must never break the app: every
# endpoint degrades to a readable error / status flag instead of crashing.


def _header(request, name: str) -> str:
    """Case-insensitive header lookup that works across Robyn versions."""
    try:
        headers = request.headers.to_dict()
    except Exception:  # noqa: BLE001
        headers = getattr(request, "headers", None) or {}
    if isinstance(headers, dict):
        items = headers.items()
    else:
        try:
            items = dict(headers).items()
        except Exception:  # noqa: BLE001
            return ""
    target = name.lower()
    for key, value in items:
        if str(key).lower() == target:
            return str(value or "")
    return ""


def _ai_post_guard(request):
    """State-changing AI endpoints have no auth, so require a JSON body and
    reject cross-origin browser requests (CORS alone does not stop simple
    text/plain form posts or requests from other local origins)."""
    content_type = _header(request, "content-type").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return {"error": "Content-Type must be application/json"}
    origin = _header(request, "origin").strip()
    if origin and origin not in ALLOWED_ORIGINS:
        return {"error": "Unexpected Origin header"}
    return None


def _ai_error(exc):
    payload = {"error": str(exc) or exc.__class__.__name__}
    if isinstance(exc, ai_client.SidecarUnavailable):
        payload["sidecar_reachable"] = False
    elif isinstance(exc, ai_client.SidecarError):
        payload["sidecar_reachable"] = True
    return payload


@app.get("/api/ai/status")
async def ai_status():
    try:
        settings = ai_settings.load_settings()
    except Exception:  # noqa: BLE001
        settings = ai_settings.default_settings()
    reachable = False
    ready = False
    sidecar_error = None
    try:
        health = await asyncio.to_thread(lambda: ai_client.health(timeout=2.0))
        reachable = True
        host = health.get("host") if isinstance(health, dict) else None
        if isinstance(host, dict):
            ready = bool(host.get("ready"))
            sidecar_error = host.get("error")
    except Exception as exc:  # noqa: BLE001
        sidecar_error = str(exc)
    return jsonify({
        "enabled": bool(settings.get("enabled")),
        "sidecar_reachable": reachable,
        "sidecar_ready": ready,
        "sidecar_error": sidecar_error,
        "provider_id": settings.get("provider_id", ""),
        "model_id": settings.get("model_id", ""),
        "timeout_seconds": settings.get("timeout_seconds", 0),
    })


@app.get("/api/ai/providers")
async def ai_providers():
    try:
        catalog = await asyncio.to_thread(lambda: ai_client.providers(timeout=60.0))
        return jsonify(catalog)
    except Exception as exc:  # noqa: BLE001
        payload = _ai_error(exc)
        payload.setdefault("providers", [])
        payload.setdefault("totalModels", 0)
        return jsonify(payload)


@app.post("/api/ai/providers/refresh")
async def ai_providers_refresh(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        _request_json(request)
        catalog = await asyncio.to_thread(lambda: ai_client.refresh_providers(timeout=60.0))
        return jsonify(catalog)
    except Exception as exc:  # noqa: BLE001
        return jsonify(_ai_error(exc))


@app.get("/api/ai/settings")
async def ai_settings_get():
    try:
        return jsonify({"settings": ai_settings.load_settings()})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/ai/settings")
async def ai_settings_save(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Settings body must be a JSON object")
        saved = ai_settings.save_settings(body)
        return jsonify({"settings": saved})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/ai/test")
async def ai_test(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            body = {}
        settings = ai_settings.load_settings()
        provider_id = str(body.get("provider_id") or settings.get("provider_id") or "").strip()
        model_id = str(body.get("model_id") or settings.get("model_id") or "").strip()
        if not provider_id or not model_id:
            return jsonify({
                "ok": False,
                "kind": "config",
                "message": "Choose a provider and model first.",
                "latencyMs": 0,
            })
        result = await asyncio.to_thread(
            lambda: ai_client.test_connection(provider_id, model_id, timeout=90.0)
        )
        if isinstance(result, dict):
            result.setdefault("testedAt", datetime.now(timezone.utc).isoformat())
        return jsonify(result)
    except Exception as exc:  # noqa: BLE001
        return jsonify(_ai_error(exc))


@app.post("/api/ai/provider-key")
async def ai_provider_key(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object")
        provider_id = str(body.get("provider_id") or "").strip()
        api_key = body.get("api_key")
        if not provider_id:
            raise ValueError("provider_id is required")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Paste an API key before saving")
        result = await asyncio.to_thread(
            lambda: ai_client.save_provider_key(provider_id, api_key, timeout=60.0)
        )
        return jsonify(result)
    except Exception as exc:  # noqa: BLE001
        return jsonify(_ai_error(exc))


# ---- analysis ids, facts, plans, jobs, preview, asks, fix suggestions ------


@app.post("/api/ai/preview")
async def ai_preview(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object")
        analysis_id = str(body.get("analysis_id") or "").strip()
        if not analysis_id:
            raise ValueError("analysis_id is required")
        overrides = {
            key: body[key]
            for key in ("sharing_level", "category_columns", "sample_columns", "sample_rows")
            if key in body
        }
        result = await asyncio.to_thread(_AI.preview, analysis_id, overrides)
        return jsonify(result)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/ai/plan")
async def ai_plan_start(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object")
        analysis_id = str(body.get("analysis_id") or "").strip()
        if not analysis_id:
            raise ValueError("analysis_id is required")
        snapshot = _AI.start_plan(
            analysis_id,
            force=bool(body.get("force")),
            auto=bool(body.get("auto")),
        )
        return jsonify(snapshot)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/ai/job")
async def ai_job(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object")
        job_id = str(body.get("job_id") or "").strip()
        if not job_id:
            raise ValueError("job_id is required")
        snapshot = _AI.get_job(job_id)
        if snapshot is None:
            return jsonify({"error": "Job not found or expired."})
        return jsonify(snapshot)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/ai/cancel")
async def ai_cancel(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object")
        job_id = str(body.get("job_id") or "").strip()
        if not job_id:
            raise ValueError("job_id is required")
        snapshot = _AI.cancel_job(job_id)
        if snapshot is None:
            return jsonify({"error": "Job not found or expired."})
        return jsonify(snapshot)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/ai/ask")
async def ai_ask(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object")
        analysis_id = str(body.get("analysis_id") or "").strip()
        if not analysis_id:
            raise ValueError("analysis_id is required")
        snapshot = _AI.start_ask(analysis_id, body.get("question"))
        return jsonify(snapshot)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/ai/chat")
async def ai_chat(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object")
        analysis_id = str(body.get("analysis_id") or "").strip()
        if not analysis_id:
            raise ValueError("analysis_id is required")
        snapshot = _AI.start_chat(analysis_id, body.get("messages"))
        return jsonify(snapshot)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


# ------------------------------------------------------- chat conversations
# Conversations + messages persist in SQLite (db/app.db via appdb.py).
# Sending a message appends the user turn, starts the chat job (history is
# read back from SQLite), and the job runner appends the assistant reply
# with its tool calls when it finishes. Bodies follow the codebase's
# POST-with-JSON style instead of path/query parameters.

@app.post("/api/chat/conversations")
async def chat_conversations_list(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        analysis_id = str(body.get("analysis_id") or "").strip()
        if not analysis_id:
            raise ValueError("analysis_id is required")
        return jsonify({"conversations": _get_db().list_conversations(analysis_id)})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/chat/conversations/create")
async def chat_conversation_create(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        analysis_id = str(body.get("analysis_id") or "").strip()
        if not analysis_id:
            raise ValueError("analysis_id is required")
        title = body.get("title") if isinstance(body.get("title"), str) else "New conversation"
        conversation = _get_db().create_conversation(analysis_id, title)
        return jsonify({"conversation": conversation})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/chat/conversations/get")
async def chat_conversation_get(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        conversation_id = str(body.get("id") or body.get("conversation_id") or "").strip()
        conversation = _get_db().get_conversation(conversation_id)
        if conversation is None:
            raise ValueError("Conversation not found.")
        return jsonify({"conversation": conversation})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/chat/conversations/delete")
async def chat_conversation_delete(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        conversation_id = str(body.get("id") or body.get("conversation_id") or "").strip()
        deleted = _get_db().delete_conversation(conversation_id)
        return jsonify({"ok": True, "deleted": deleted})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/chat/send")
async def chat_send(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        conversation_id = str(body.get("conversation_id") or "").strip()
        content = body.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("content is required")
        content = content.strip()
        if len(content) > ai_service.MAX_CHAT_MESSAGE_CHARS:
            raise ValueError(f"Message is too long (maximum {ai_service.MAX_CHAT_MESSAGE_CHARS} characters)")
        db = _get_db()
        conversation = db.get_conversation(conversation_id)
        if conversation is None:
            raise ValueError("Conversation not found.")
        # Validate before appending so a rejected turn (AI off, expired
        # analysis) leaves no half-written thread in SQLite.
        _AI.ensure_chat_ready(conversation["analysisId"])
        user_message = db.append_message(conversation_id, "user", content)
        snapshot = _AI.start_chat(conversation["analysisId"], conversation_id=conversation_id)
        return jsonify({"user_message": user_message, "job": snapshot})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


@app.post("/api/ai/suggest-fixes")
async def ai_suggest_fixes(request):
    guard = _ai_post_guard(request)
    if guard:
        return jsonify(guard)
    try:
        body = _request_json(request)
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object")
        entry = _get_upload(body)
        mapping = body.get("mapping") or {}
        excluded = body.get("excluded_columns") or []
        row_options = _row_options(body)
        settings = ai_settings.load_settings()

        def _compute():
            report = _validate_cached(entry, mapping, excluded, row_options)
            return ai_fixes.suggest_fixes(
                df=entry["df"],
                report=report,
                mapping=mapping,
                excluded_columns=excluded,
                options=row_options,
                current_delimiter=body.get("current_delimiter") or entry.get("delimiter"),
                header_line=entry.get("header_line"),
                columns=entry.get("columns"),
                settings=settings,
                auto=bool(body.get("auto")),
            )

        result = await asyncio.to_thread(_compute)
        if isinstance(result, dict):
            result["upload_id"] = body.get("upload_id")
        return jsonify(result)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


if __name__ == "__main__":
    app.start(host="127.0.0.1", port=8080)
