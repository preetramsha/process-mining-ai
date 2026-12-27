"""Robyn API for process-mining-ai.

Run:  uv run python api.py   (listens on http://127.0.0.1:8080)
"""

import base64
import hashlib
import io
import json
import uuid
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timezone

import pandas as pd
import pm4py
from robyn import ALLOW_CORS, Robyn, jsonify

from ingestion import (
    SOURCE_ROW_COLUMN,
    detect_columns,
    normalize,
    parse_upload,
    suggest_mappings,
    validate,
)

app = Robyn(__file__)
ALLOW_CORS(app, origins=["http://localhost:5173", "http://127.0.0.1:5173"], headers="*")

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
    if _SAMPLE_ANALYSIS is None:
        df = pd.DataFrame(SAMPLE_DATA, columns=["case_id", "activity", "timestamp"])
        _SAMPLE_ANALYSIS = analyze(df)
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
        _cache_put(_ANALYSIS_CACHE, cache_key, result, _MAX_CACHED_ANALYSES)
        return jsonify(result)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})


# ------------------------------------------------- import wizard endpoints
# Parsed uploads are kept in memory (bounded) so the validate/import steps
# do not re-upload or re-parse the file. Small, single-process by design.
# Re-uploading identical file bytes (same parser + delimiter) reuses the
# stored upload and its preview instead of parsing/detecting again, and
# successful imports are recorded in _HISTORY so recent files can be
# reopened from cache via the history button.

_UPLOADS = {}
_UPLOAD_BY_CONTENT = OrderedDict()  # (sha256, extension, delimiter) -> upload_id
_PREVIEW_CACHE = OrderedDict()      # same content key -> preview payload
_HISTORY = OrderedDict()            # history_id -> {metadata..., analysis, import}
_MAX_UPLOADS = 3
_MAX_HISTORY = 5


def _evict_upload(upload_id):
    _UPLOADS.pop(upload_id, None)
    for key in [k for k, v in _UPLOAD_BY_CONTENT.items() if v == upload_id]:
        _UPLOAD_BY_CONTENT.pop(key, None)
    for key in [k for k, v in _PREVIEW_CACHE.items() if v.get("upload_id") == upload_id]:
        _PREVIEW_CACHE.pop(key, None)


def _store_upload(df, filename, fmt, content_key=None):
    if content_key is not None:
        existing_id = _UPLOAD_BY_CONTENT.get(content_key)
        if existing_id is not None and existing_id in _UPLOADS:
            entry = _UPLOADS.pop(existing_id)
            entry["filename"], entry["format"] = filename, fmt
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
    entry = next((e for e in _HISTORY.values() if e.get("cache_key") == cache_key), None)
    history_id = entry["id"] if entry else str(uuid.uuid4())
    meta["history_id"] = history_id
    _HISTORY[history_id] = {
        "id": history_id,
        "cache_key": cache_key,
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
    }
    _HISTORY.move_to_end(history_id)
    while len(_HISTORY) > _MAX_HISTORY:
        _HISTORY.popitem(last=False)
    return history_id


def _get_upload(body):
    entry = _UPLOADS.get(body.get("upload_id", ""))
    if entry is None:
        raise ValueError("Upload expired or not found. Please upload the file again.")
    return entry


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
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": str(exc)})
    upload_id = _store_upload(df, filename, fmt, content_key=content_key)
    columns = detect_columns(df)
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
    indexes, or the explicit bulk 'exclude every invalid row'."""
    return {
        "row_fixes": body.get("row_fixes"),
        "excluded_rows": body.get("excluded_rows"),
        "exclude_all_invalid": bool(body.get("exclude_all_invalid")),
    }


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
            history_id = _record_history(analysis_key, cached_import)
            return jsonify({**cached_import, "cached": True, "history_id": history_id})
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
        summary = report["import_summary"]
        payload = {
            "analysis": analysis,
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
    items = [
        {k: v for k, v in entry.items() if k not in ("analysis", "import", "cache_key")}
        for entry in reversed(list(_HISTORY.values()))
    ]
    return jsonify({"history": items})


@app.post("/api/import/history/load")
async def import_history_load(request):
    try:
        body = _request_json(request)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"Invalid JSON body: {exc}"})
    entry = _HISTORY.get(body.get("history_id") or body.get("id", ""))
    if entry is None:
        return jsonify({"error": "That upload is no longer in history. Please upload the file again."})
    _HISTORY.move_to_end(entry["id"])
    return jsonify({
        "analysis": entry["analysis"],
        "import": entry["import"],
        "history_id": entry["id"],
        "cached": True,
    })


@app.post("/api/import/history/clear")
async def import_history_clear(request):
    _HISTORY.clear()
    return jsonify({"history": []})


if __name__ == "__main__":
    app.start(host="127.0.0.1", port=8080)
