"""Event-log ingestion: parsing, schema detection, mapping, validation.

Deliberately separate from api.py (HTTP + PM4Py discovery) and from
analyze() (discovery + metrics). Every stage works on plain DataFrames
of strings and never guesses silently: problems are reported as
structured errors (blocking, e.g. a required column is unmapped),
row-level invalid events (each with its exact source row, Case ID and
original values), or warnings. An invalid row is imported only after
the user repairs it (manual Activity) or explicitly excludes it;
validate() reports it as unresolved until then and api.py refuses the
import. Chronological normalization stable-sorts by Case ID and
Timestamp -- it reorders, never drops, duplicates or invents events.

Column detection combines header semantics (exact / contained synonym,
then fuzzy) with data signals (datetime values, repetition patterns,
categorical shape). Data signals only boost a header-backed candidate;
they never assign a required field on their own when ambiguous.
"""

import csv
import io
import re
import xml.etree.ElementTree as ET
from collections import Counter
from difflib import SequenceMatcher

import numpy as np
import pandas as pd

MISSING_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-", "nil", "<na>"}
REQUIRED_ROLES = ["case_id", "activity", "timestamp"]
OPTIONAL_ROLES = ["resource", "cost", "department", "start_timestamp", "end_timestamp", "lifecycle"]
ALL_ROLES = REQUIRED_ROLES + OPTIONAL_ROLES

# XES/PM4Py canonical names produced by normalize().
CANONICAL = {
    "case_id": "case:concept:name",
    "activity": "concept:name",
    "timestamp": "time:timestamp",
    "resource": "org:resource",
    "cost": "cost",
    "department": "org:group",
    "start_timestamp": "start_timestamp",
    "end_timestamp": "end_timestamp",
    "lifecycle": "lifecycle:transition",
}

# Normalized (lowercase, alphanumeric only) synonyms per role, best first.
SYNONYMS = {
    "case_id": [
        "caseid", "case", "orderid", "processid", "processinstance", "instanceid",
        "traceid", "workitemid", "correlationid", "casename", "order", "ticketid", "incidentid",
    ],
    "activity": [
        "activity", "activityname", "event", "eventname", "operation", "action",
        "task", "step", "nodename", "statename", "status", "stage",
    ],
    "timestamp": [
        "timestamp", "eventtime", "time", "createdat", "eventdate", "datetime",
        "date", "completetime", "eventtimestamp", "activitytime",
    ],
    "resource": [
        "resource", "assigneduser", "assignedto", "assignee", "user", "employee",
        "originator", "responsible", "actor", "performedby", "username", "handler",
    ],
    "cost": ["cost", "amount", "price", "value", "fee", "totalcost", "costs", "charge"],
    "department": ["department", "dept", "team", "orgunit", "organization", "organisation", "group", "unit"],
    "start_timestamp": ["starttimestamp", "starttime", "startdate", "begintimestamp", "fromtimestamp", "start"],
    "end_timestamp": ["endtimestamp", "endtime", "enddate", "completiontimestamp", "totimestamp", "end"],
    "lifecycle": ["lifecycle", "eventtype", "lifecycletransition", "transition", "eventclass", "lifecycletype"],
}

BOOL_TOKENS = {"true", "false", "yes", "no", "y", "n"}

# Metadata column added by normalize(): the 1-based data-row position of
# the event in the uploaded file (first data row = 1, so its file row,
# counting the header, is source_row + 1). Preserved through sorting so
# every discovered event stays traceable to its source row.
SOURCE_ROW_COLUMN = "source_row"
MAX_INVALID_ROWS = 100       # rows detailed in a validation report
ORDERING_EXAMPLE_CASES = 5   # affected cases sampled for inspection
ORDERING_EXAMPLE_EVENTS = 20  # events shown per sampled case
MAX_CACHED_BASES = 2         # per upload; see _get_base_validation()
MAX_ALIAS_NAME_LENGTH = 200  # max chars for an activity alias key/target


def is_missing(value) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip().lower() in MISSING_TOKENS


def _missing_mask(series: pd.Series) -> pd.Series:
    """Vectorized is_missing(): one C-level pass instead of a Python
    call per cell (matters at ~250k rows). Falls back to the scalar
    check for exotic content the fast path cannot handle."""
    try:
        lowered = series.astype(str).str.strip().str.lower()
        return lowered.isin(MISSING_TOKENS) | series.isna().fillna(False)
    except (TypeError, ValueError, AttributeError):
        return series.map(is_missing)


def _clean_str_series(series: pd.Series) -> pd.Series:
    """Strings stripped, missing tokens as ''. Scalar-equivalent to
    ``series.map(lambda v: '' if is_missing(v) else str(v).strip())``."""
    try:
        cleaned = series.astype(str).str.strip()
        return cleaned.mask(_missing_mask(series), "")
    except (TypeError, ValueError, AttributeError):
        return series.map(lambda v: "" if is_missing(v) else str(v).strip())


def _raw_str_series(series: pd.Series) -> pd.Series:
    """Original cell text preserved verbatim (including a
    whitespace-only cell like ' '), with only true null/NaN objects
    becoming ''. Parse-time cleaning must not destroy the difference
    between raw and parsed values: validation diagnostics report the
    raw cell, and every downstream stage re-cleans via
    _clean_str_series (strip + missing-token mapping) as before."""
    try:
        return series.astype(str).mask(series.isna().fillna(False), "")
    except (TypeError, ValueError, AttributeError):
        return series.map(lambda v: "" if v is None else str(v))


def _clean_str_frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    # Duplicate headers ("Name", "Name.1" from pandas, raw repeats) stay
    # unique by appending an index so nothing is silently overwritten.
    seen, cols = {}, []
    for c in df.columns:
        if c in seen:
            seen[c] += 1
            cols.append(f"{c}_{seen[c]}")
        else:
            seen[c] = 0
            cols.append(c)
    df.columns = cols
    for col in df.columns:
        df[col] = _raw_str_series(df[col])
    return df


# ---------------------------------------------------------------- parsing

def _parse_xes(raw: bytes) -> pd.DataFrame:
    rows = []
    trace_attrs = {}
    event_attrs = None

    def local(tag):
        return tag.rsplit("}", 1)[-1]

    def clean_key(key):
        return re.sub(r"[^0-9A-Za-z_]+", "_", key).strip("_") or "attribute"

    for event, elem in ET.iterparse(io.BytesIO(raw), events=("start", "end")):
        name = local(elem.tag)
        if event == "start":
            if name == "trace":
                trace_attrs = {}
            elif name == "event":
                event_attrs = {}
            continue
        if name in {"string", "date", "int", "float", "boolean"} and elem.get("key"):
            key, value = elem.get("key"), elem.get("value", "")
            if event_attrs is not None:
                if key == "concept:name":
                    event_attrs["activity"] = value
                elif key == "time:timestamp":
                    event_attrs["timestamp"] = value
                else:
                    event_attrs.setdefault(clean_key(key), value)
            elif trace_attrs is not None:
                if key == "concept:name":
                    trace_attrs["case_id"] = value
                else:
                    trace_attrs.setdefault(f"trace_{clean_key(key)}", value)
            elem.clear()
        elif name == "event" and event_attrs is not None:
            row = dict(trace_attrs)
            row.update(event_attrs)
            rows.append(row)
            event_attrs = None
            elem.clear()
        elif name == "trace":
            trace_attrs = {}
            elem.clear()
    if not rows:
        raise ValueError("No events found in XES file (expected <trace>/<event> elements)")
    return pd.DataFrame(rows)


def _parse_timestamps(series, errors="coerce"):
    """Parse timestamps day-first, explicitly. Incident logs use
    DD/MM/YYYY HH:MM (e.g. 17/11/2023 11:17, 05/08/2023 = 5 Aug);
    without dayfirst=True pandas would read 05/08 as May 8. ISO
    timestamps are unaffected. Single place so detection, validation
    and normalization can never disagree."""
    return pd.to_datetime(series, errors=errors, format="mixed", dayfirst=True)


def detect_delimiter(text: str) -> str:
    """Detect the field delimiter (comma, semicolon, tab or pipe).

    Blank/whitespace-only lines are removed first (csv.Sniffer is
    thrown off by e.g. a trailing spaces-only line), and the header
    line decides when it contains a candidate: the most frequent
    candidate delimiter in the header wins. Sniffer is the fallback
    for header-less oddities."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if lines:
        candidates = [",", ";", "\t", "|"]
        counts = {d: lines[0].count(d) for d in candidates}
        best = max(candidates, key=lambda d: counts[d])
        if counts[best] > 0:
            return best
    sample = "\n".join(lines[:50])[:8192]
    try:
        return csv.Sniffer().sniff(sample, delimiters=[",", ";", "\t", "|"]).delimiter
    except csv.Error:
        return ","


def parse_upload(filename: str, raw: bytes, delimiter=None):
    """Return (raw string DataFrame, format label, delimiter or None)."""
    lower = filename.lower()
    detected = None
    if lower.endswith(".csv") or lower.endswith(".txt"):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        detected = detect_delimiter(text)
        sep = delimiter if delimiter and delimiter != "auto" else detected
        # skip_blank_lines=False so every physical line keeps its
        # original position in the index; completely empty lines are
        # dropped explicitly below (with their index positions
        # preserved, so source/file row numbers stay exact).
        df = pd.read_csv(
            io.StringIO(text), dtype=str, keep_default_na=False, sep=sep,
            skip_blank_lines=False,
        )
        fmt = "csv"
    elif lower.endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(raw), dtype=str, keep_default_na=False)
        fmt = "excel"
    elif lower.endswith(".xes"):
        df = _parse_xes(raw)
        fmt = "xes"
    else:
        raise ValueError(f"Unsupported file type '{filename}'. Use .csv, .xlsx or .xes")
    if df.shape[1] == 0:
        raise ValueError("No columns found in file")
    df = _clean_str_frame(df)
    if fmt in ("csv", "excel"):
        # Completely empty lines (blank, whitespace-only, or a line of
        # delimiters only, e.g. a trailing blank line at EOF) are not
        # events: drop them instead of letting them surface as a
        # phantom row with a missing Activity. The original index is
        # preserved so later rows keep their exact source row numbers.
        # A row with any real content -- e.g. empty optional Resolver
        # but a valid Event -- is untouched.
        if len(df):
            all_empty = pd.Series(True, index=df.index)
            for col in df.columns:
                all_empty &= df[col].astype(str).str.strip().eq("")
            df = df.loc[~all_empty]
    return df, fmt, detected


# --------------------------------------------------------------- detection

def _sample(series: pd.Series, limit=500, mask=None) -> pd.Series:
    values = series[~mask] if mask is not None else series[~_missing_mask(series)]
    if len(values) > limit:
        step = -(-len(values) // limit)
        values = values.iloc[::step]
    return values


def _norm(name) -> str:
    return re.sub(r"[^0-9a-z]", "", str(name).lower())


def _header_score(norm: str, role: str):
    best, method = 0.0, None
    for rank, syn in enumerate(SYNONYMS[role]):
        if norm == syn:
            score, how = 0.97 - rank * 0.015, "header"
        elif syn in norm or (len(norm) >= 4 and norm in syn):
            score, how = 0.72 - rank * 0.015, "header"
        else:
            ratio = SequenceMatcher(None, norm, syn).ratio()
            if ratio < 0.82:
                continue
            score, how = 0.55 + 0.2 * (ratio - 0.82) / 0.18, "fuzzy"
        if score > best:
            best, method = score, how
    return best, method


def _role_candidates(col: dict, rows: int) -> dict:
    """Score every role for one detected column: header score plus a
    data-pattern bonus. Returns {role: (score, method)}."""
    norm = _norm(col["name"])
    present = rows - col["missing"]
    unique_ratio = (col["unique"] / present) if present else 0
    repetition = 1 - unique_ratio if present else 0
    out = {}
    for role in ALL_ROLES:
        score, method = _header_score(norm, role)
        bonus = 0.0
        if role == "timestamp" and col["type"] == "datetime":
            bonus = 0.12
        elif role == "case_id" and col["unique"] >= 2 and repetition >= 0.25:
            bonus = 0.08
        elif role == "activity" and col["type"] == "string" and col["unique"] >= 2 and unique_ratio <= 0.4:
            bonus = 0.05
        elif role == "resource" and col["type"] == "string" and 2 <= col["unique"] <= 500 and unique_ratio <= 0.5:
            bonus = 0.06
        elif role == "cost" and col["type"] in {"integer", "decimal"}:
            bonus = 0.12
        elif role == "department" and col["type"] == "string" and 2 <= col["unique"] <= 50:
            bonus = 0.05
        elif role == "lifecycle" and col["type"] == "boolean":
            bonus = 0.08
        if role == "timestamp" and (norm.startswith("start") or norm.startswith("end")):
            bonus -= 0.25  # prefer a plain timestamp column over start/end
        if bonus and method:
            method = f"{method}+data"
        out[role] = (round(max(0.0, min(0.98, score + bonus)), 2), method)
    return out


def _assign_roles(candidates_by_col: dict, colnames: list):
    """Greedy best-score assignment. A role is only assigned when the best
    column clears 0.55 and (beats the runner-up by 0.06 or is high
    confidence); ambiguous roles stay unassigned for the user to decide."""
    flat = []
    for col in colnames:
        for role, (score, method) in candidates_by_col[col].items():
            if score >= 0.55:
                flat.append((score, role, col, method))
    role_ranking = {}
    for role in ALL_ROLES:
        ranked = sorted(
            ((candidates_by_col[c][role][0], c) for c in colnames), reverse=True
        )
        role_ranking[role] = ranked
    assigned_role, assigned_col = {}, {}
    for score, role, col, method in sorted(flat, reverse=True):
        if role in assigned_role or col in assigned_col:
            continue
        ranked = role_ranking[role]
        runner_up = next((s for s, c in ranked if c != col), 0.0)
        if score >= 0.85 or score - runner_up >= 0.06:
            assigned_role[role] = (col, score, method)
            assigned_col[col] = (role, score, method)
    return assigned_role, assigned_col


def _column_levels(df: pd.DataFrame, case_col) -> dict:
    if not case_col or case_col not in df.columns or len(df) == 0:
        return {str(c): "unknown" for c in df.columns}
    work = df.copy()
    for col in work.columns:
        cleaned = _clean_str_series(work[col])
        work[col] = cleaned.mask(cleaned == "", None)
    case_ids = pd.unique(work.loc[work[case_col].notna(), case_col])
    if len(case_ids) > 5000:  # keep level detection cheap on huge logs
        work = work[work[case_col].isin(case_ids[:5000])]
    per_case = work.groupby(case_col, dropna=True).nunique()
    levels = {}
    for col in df.columns:
        if str(col) == str(case_col):
            levels[str(col)] = "case"
            continue
        if col not in per_case.columns or not len(per_case):
            levels[str(col)] = "unknown"
            continue
        frac_single = float((per_case[col] <= 1).mean())
        levels[str(col)] = "case" if frac_single >= 0.98 else "event"
    return levels


def detect_columns(df: pd.DataFrame) -> list:
    rows = len(df)
    columns = []
    for col in df.columns:
        series = df[col]
        mask = _missing_mask(series)
        missing = int(mask.sum())
        present = series[~mask]
        sample = _sample(series, mask=mask)
        dtype = "unknown"
        invalid = 0
        if len(sample):
            lowered = {str(v).strip().lower() for v in sample}
            if lowered and lowered.issubset(BOOL_TOKENS) and lowered & {"true", "false", "yes", "no"}:
                dtype = "boolean"
            else:
                numeric = pd.to_numeric(sample, errors="coerce")
                if numeric.notna().all():
                    is_float = sample.astype(str).str.contains(r"[.eE]", regex=True).any()
                    dtype = "decimal" if is_float else "integer"
                else:
                    parsed = _parse_timestamps(sample)
                    if parsed.notna().mean() >= 0.9:
                        dtype = "datetime"
                        full = _parse_timestamps(present)
                        invalid = int(full.isna().sum())
                    else:
                        dtype = "string"
        columns.append(
            {
                "name": str(col),
                "type": dtype,
                "missing": missing,
                "unique": int(present.nunique()),
                "invalid": invalid,
                "samples": [str(v) for v in pd.unique(present)[:3]],
            }
        )

    candidates = {c["name"]: _role_candidates(c, rows) for c in columns}
    assigned_role, assigned_col = _assign_roles(candidates, [c["name"] for c in columns])

    case_col = assigned_role.get("case_id", (None,))[0]
    if not case_col:
        best_case = max(candidates.items(), key=lambda kv: kv[1]["case_id"][0], default=None)
        if best_case and best_case[1]["case_id"][0] >= 0.55:
            case_col = best_case[0]
    levels = _column_levels(df, case_col)

    for col in columns:
        name = col["name"]
        role, score, method = assigned_col.get(name, (None, 0.0, None))
        possible = [
            {"role": r, "confidence": s, "method": m}
            for r, (s, m) in sorted(
                candidates[name].items(), key=lambda kv: -kv[1][0]
            )
            if s >= 0.5
        ][:3]
        if role is None and possible:
            score = possible[0]["confidence"]
            method = possible[0]["method"]
        col["suggested_role"] = role
        col["confidence"] = round(score, 2)
        col["method"] = method
        col["possible_roles"] = possible
        col["level"] = levels.get(name, "unknown")
    return columns


def suggest_mappings(columns) -> dict:
    """Legacy role -> column dict. Accepts detection dicts (preferred,
    uses the scored assignment) or plain column name lists."""
    names = [c["name"] if isinstance(c, dict) else str(c) for c in columns]
    result = {role: None for role in ALL_ROLES}
    if columns and isinstance(columns[0], dict) and "suggested_role" in columns[0]:
        for col in columns:
            if col.get("suggested_role"):
                result[col["suggested_role"]] = col["name"]
        return result
    # Plain names: header-only greedy assignment.
    fake = [
        {"name": n, "type": "string", "missing": 0, "unique": 0}
        for n in names
    ]
    cands = {c["name"]: _role_candidates(c, 0) for c in fake}
    assigned_role, _ = _assign_roles(cands, names)
    for role, (col, _score, _method) in assigned_role.items():
        result[role] = col
    return result


# -------------------------------------------------------------- validation

def _orig_positions(df: pd.DataFrame) -> np.ndarray:
    """Original 0-based data-row position of each row in df.

    parse_upload() preserves the source index when it drops empty
    lines, so a monotonic integer index IS the original position
    (blank lines included in the numbering). Anything else (a
    filtered/reindexed caller frame) falls back to positional order."""
    try:
        idx = df.index
        arr = idx.to_numpy()
        if len(arr) and pd.api.types.is_integer_dtype(idx) \
                and idx.is_monotonic_increasing and int(arr[0]) >= 0:
            return arr.astype(int)
    except (TypeError, ValueError):
        pass
    return np.arange(len(df), dtype=int)


def _event_ref(idx: int, orig_pos=None) -> dict:
    """Row identifiers for one source row. ``row_index`` is the
    0-based position in the parsed frame (what row fixes/exclusions
    address); ``source_row`` is the 1-based data row in the original
    file including any ignored empty lines, and ``file_row`` counts
    the header row as row 1."""
    orig = int(idx) if orig_pos is None else int(orig_pos)
    return {
        "row_index": int(idx),
        "source_row": orig + 1,
        "row_number": orig + 1,
        "file_row": orig + 2,
    }


def _resolve_column(df: pd.DataFrame, name):
    """Exact column hit first; otherwise a unique case-insensitive,
    whitespace-trimmed match (headers/mappings typed by hand may
    differ in case or padding). Returns None when unresolved."""
    if name is None or name == "":
        return None
    if name in df.columns:
        return name
    target = str(name).strip().lower()
    matches = [c for c in df.columns if str(c).strip().lower() == target]
    return matches[0] if len(matches) == 1 else None


def _resolve_mapping(df: pd.DataFrame, mapping: dict) -> dict:
    """Resolve every mapped column name against df's actual headers.
    Unresolvable names are kept verbatim so the structural
    missing-mapping error still fires with the user's own name."""
    resolved = {}
    for role, col in (mapping or {}).items():
        found = _resolve_column(df, col)
        resolved[role] = found if found is not None else col
    return resolved


def _missing_kind(raw):
    """Why a raw cell counts as missing: null / NaN / empty_string /
    whitespace_only / missing_token, or None when a value is present."""
    if raw is None:
        return "null"
    try:
        if pd.isna(raw):
            return "NaN"
    except (TypeError, ValueError):
        pass  # array-like cell: not a plain missing scalar
    if isinstance(raw, str):
        if raw == "":
            return "empty_string"
        if raw.strip() == "":
            return "whitespace_only"
        if raw.strip().lower() in MISSING_TOKENS:
            return "missing_token"
    return None


def _activity_diagnostic(raw, parsed_value, mapped_column, case_id="") -> dict:
    """Diagnostics for one Activity cell: what was in the file versus
    what validation made of it."""
    raw_json = None if _missing_kind(raw) in ("null", "NaN") else str(raw)
    parsed = None if parsed_value in ("", None) else str(parsed_value)
    return {
        "mapped_column": str(mapped_column) if mapped_column is not None else None,
        "raw_value": raw_json,
        "raw_activity_value": raw_json,
        "parsed_value": parsed,
        "parsed_activity_value": parsed,
        "missing_kind": _missing_kind(raw),
        "value_type": type(raw).__name__,
        "case_id": str(case_id or ""),
    }


def _coerce_row_index(value, n: int):
    """Accept a 0-based row_index (preferred) or a dict carrying one."""
    if isinstance(value, dict):
        if value.get("row_index") is not None:
            value = value["row_index"]
        elif value.get("source_row") is not None:
            value = int(value["source_row"]) - 1
        else:
            return None
    try:
        idx = int(value)
    except (TypeError, ValueError):
        return None
    return idx if 0 <= idx < n else None


def _parse_row_fixes(row_fixes, n: int) -> dict:
    """{row_index: activity} from a list of {'row_index', 'activity'}
    dicts (or a plain {row_index: activity} dict). Values the user did
    not supply, blank or missing-token values are ignored -- an
    activity is never invented here."""
    fixes = {}
    if not row_fixes:
        return fixes
    if isinstance(row_fixes, dict):
        items = [
            (k, v.get("activity") if isinstance(v, dict) else v)
            for k, v in row_fixes.items()
        ]
    else:
        items = [
            (item, item.get("activity", item.get("value", "")) if isinstance(item, dict) else None)
            for item in row_fixes
        ]
    for raw_idx, value in items:
        idx = _coerce_row_index(raw_idx, n)
        if idx is None or is_missing(value):
            continue
        fixes[idx] = str(value).strip()
    return fixes


def _parse_excluded_rows(excluded_rows, n: int) -> set:
    out = set()
    for value in excluded_rows or []:
        idx = _coerce_row_index(value, n)
        if idx is not None:
            out.add(idx)
    return out


def _clean_alias_name(value) -> str:
    """One activity alias key/target: stripped, or '' when blank, a
    missing token, or over the length guard."""
    if is_missing(value):
        return ""
    text = str(value).strip()
    if not text or is_missing(text) or len(text) > MAX_ALIAS_NAME_LENGTH:
        return ""
    return text


def _clean_activity_aliases(activity_aliases) -> dict:
    """Normalize caller-supplied near-duplicate activity merges into a
    clean ``{alias: canonical}`` dict.

    Accepts a dict or a list/tuple of ``{"from": ..., "to": ...}``
    dicts or 2-item pairs. Names are stripped; blank/missing-token
    entries, no-ops (alias == canonical), over-long names and
    malformed entries (or a non-mapping input) are dropped silently.
    The canonical target is caller-supplied and need not occur in the
    file -- ingestion never invents activity names."""
    if isinstance(activity_aliases, dict):
        pairs = list(activity_aliases.items())
    elif isinstance(activity_aliases, (list, tuple)):
        pairs = []
        for item in activity_aliases:
            if isinstance(item, dict):
                if "from" in item and "to" in item:
                    pairs.append((item.get("from"), item.get("to")))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                pairs.append((item[0], item[1]))
    else:
        return {}
    cleaned = {}
    for raw_alias, raw_canonical in pairs:
        alias = _clean_alias_name(raw_alias)
        canonical = _clean_alias_name(raw_canonical)
        if not alias or not canonical or alias == canonical:
            continue
        cleaned[alias] = canonical
    return cleaned


def _apply_activity_aliases(values, aliases: dict):
    """Map cleaned activity strings through ``aliases`` (single pass).
    Missing values stay '' because cleaned alias keys/targets are
    never blank."""
    if not aliases:
        return values
    return np.array([aliases.get(v, v) for v in values], dtype=object)


def _empty_ordering() -> dict:
    return {
        "out_of_order_events": 0,
        "affected_cases": 0,
        "affected_case_ids_sample": [],
        "examples": [],
        "auto_sort": True,
        "will_sort": True,
        "deletes_events": False,
        "message": (
            "Events will be stable-sorted by Case ID and Timestamp before "
            "discovery. Sorting reorders events only; it does not delete, "
            "duplicate or add events."
        ),
    }


def _compute_base_validation(df: pd.DataFrame, mapping: dict,
                             activity_aliases=None) -> dict:
    """Everything expensive, computed once per (case, activity,
    timestamp, cost, aliases) mapping: cleaned columns, factorized
    codes, per-case chronological descents and the informational
    warnings.

    ``activity_aliases`` is the already-cleaned {alias: canonical}
    dict. Present activity values are canonicalized before missing
    checks, codes, counters, duplicates and ordering examples are
    derived; blank/missing activities stay blank. ``source_activities``
    counts unique cleaned activity values before alias merges;
    ``activities``/``unique_activities`` count canonical names. Row
    fixes/exclusions are applied on top of this in validate() without
    recomputing any of it."""
    case_col, act_col, ts_col = mapping["case_id"], mapping["activity"], mapping["timestamp"]
    n = len(df)
    case_arr = _clean_str_series(df[case_col]).to_numpy(dtype=object)
    raw_act_arr = _clean_str_series(df[act_col]).to_numpy(dtype=object)
    if activity_aliases:
        source_activities = int(len(set(raw_act_arr.tolist()) - {""}))
        act_arr = _apply_activity_aliases(raw_act_arr, activity_aliases)
    else:
        source_activities = None  # use the factorized original count below
        act_arr = raw_act_arr
    ts_raw_arr = df[ts_col].astype(str).to_numpy(dtype=object)
    parsed_ts = _parse_timestamps(df[ts_col])
    ts_ns = parsed_ts.to_numpy().astype("int64")
    missing_case = case_arr == ""
    missing_act = act_arr == ""
    invalid_ts = parsed_ts.isna().to_numpy(dtype=bool)
    base_valid = ~missing_case & ~missing_act & ~invalid_ts

    case_codes, case_uniques = pd.factorize(np.where(missing_case, None, case_arr), sort=False)
    act_codes, act_uniques = pd.factorize(np.where(missing_act, None, act_arr), sort=False)
    if source_activities is None:
        source_activities = int(len(act_uniques))
    base = {
        "n": n,
        "orig_pos": _orig_positions(df),
        "case_arr": case_arr,
        "act_arr": act_arr,
        "raw_act_arr": raw_act_arr,
        "ts_raw_arr": ts_raw_arr,
        "ts_ns": ts_ns,
        "missing_case": missing_case,
        "missing_act": missing_act,
        "invalid_ts": invalid_ts,
        "base_valid": base_valid,
        "case_codes": np.asarray(case_codes),
        "act_codes": np.asarray(act_codes),
        "case_code_by_value": {str(v): i for i, v in enumerate(case_uniques)},
        "act_code_by_value": {str(v): i for i, v in enumerate(act_uniques)},
        "source_cases": int(len(case_uniques)),
        "source_activities": source_activities,
        "valid_case_counter": Counter(int(c) for c in case_codes[base_valid]),
        "valid_act_counter": Counter(int(c) for c in act_codes[base_valid]),
        # Chronological descents on the base-valid rows, in source order.
        "per_case_descent": {},
        "first_descent_pos": {},
        "out_of_order_events": 0,
        "duplicate_events": 0,
        "identical_timestamps": 0,
        "single_event_cases": 0,
        "invalid_cost": 0,
    }

    valid_pos = np.flatnonzero(base_valid)
    if len(valid_pos):
        frame = pd.DataFrame({"case": case_arr[valid_pos], "ts": ts_ns[valid_pos]})
        prev_ts = frame.groupby("case", sort=False)["ts"].shift(1)
        descent = (frame["ts"] < prev_ts).fillna(False).to_numpy(dtype=bool)
        for pos in valid_pos[descent]:
            case_value = str(case_arr[pos])
            base["per_case_descent"][case_value] = base["per_case_descent"].get(case_value, 0) + 1
            base["first_descent_pos"].setdefault(case_value, int(pos))
        base["out_of_order_events"] = int(descent.sum())

        vframe = pd.DataFrame({
            "case": case_arr[valid_pos],
            "activity": act_arr[valid_pos],
            "timestamp": parsed_ts.to_numpy()[valid_pos],
        })
        base["duplicate_events"] = int(
            vframe.duplicated(["case", "activity", "timestamp"], keep=False).sum()
        )
        by_case_ts = vframe.groupby(["case", "timestamp"], sort=False)
        same_ts = by_case_ts["activity"].nunique()
        sizes = by_case_ts.size()
        base["identical_timestamps"] = int(sizes.loc[same_ts > 1].sum()) if len(same_ts) else 0
        base["single_event_cases"] = int((vframe.groupby("case").size() == 1).sum())

    cost_col = mapping.get("cost")
    if cost_col and cost_col in df.columns:
        series = df[cost_col]
        base["invalid_cost"] = int(
            (pd.to_numeric(series, errors="coerce").isna() & ~_missing_mask(series)).sum()
        )
    return base


def _get_base_validation(df: pd.DataFrame, mapping: dict, cache,
                         activity_aliases=None) -> dict:
    """Cached _compute_base_validation(). The cache lives on the upload
    (api.py), so changing one row fix/exclusion reuses the parsed
    timestamps, codes and ordering instead of reprocessing the file.
    A different column mapping or a different cleaned alias map is a
    different key:
    ``(case_id, activity, timestamp, cost, tuple(sorted(aliases.items())))``.
    The sorted tuple makes identical alias maps order-independent.
    Bounded (LRU)."""
    aliases = _clean_activity_aliases(activity_aliases)
    key = (
        mapping.get("case_id"), mapping.get("activity"),
        mapping.get("timestamp"), mapping.get("cost"),
        tuple(sorted(aliases.items())),
    )
    if cache is not None and key in cache:
        base = cache.pop(key)
        cache[key] = base  # mark most-recently used
        return base
    base = _compute_base_validation(df, mapping, aliases)
    if cache is not None:
        cache[key] = base
        while len(cache) > MAX_CACHED_BASES:
            cache.pop(next(iter(cache)))
    return base


def _ordering_examples(base: dict, eff_valid, fixes: dict, per_case: dict, first_pos: dict) -> dict:
    """Sample of affected cases with their events in original order."""
    ordering = _empty_ordering()
    ordering["out_of_order_events"] = int(sum(per_case.values()))
    ordering["affected_cases"] = int(len(per_case))
    sample = sorted(per_case, key=lambda c: first_pos.get(c, 0))[:ORDERING_EXAMPLE_CASES]
    ordering["affected_case_ids_sample"] = sample
    for case_value in sample:
        positions = [int(p) for p in np.flatnonzero(base["case_arr"] == case_value) if eff_valid[p]]
        events, prev_ts = [], None
        for pos in positions[:ORDERING_EXAMPLE_EVENTS]:
            ts_value = int(base["ts_ns"][pos])
            events.append({
                **_event_ref(pos, base.get("orig_pos", [pos])[pos] if "orig_pos" in base else pos),
                "case_id": case_value,
                "activity": fixes.get(pos, str(base["act_arr"][pos])),
                "timestamp": str(base["ts_raw_arr"][pos]),
                "out_of_order": bool(prev_ts is not None and ts_value < prev_ts),
            })
            prev_ts = ts_value
        ordering["examples"].append({
            "case_id": case_value,
            "out_of_order_events": int(per_case[case_value]),
            "total_events": int(len(positions)),
            "events_shown": int(len(events)),
            "truncated": bool(len(positions) > len(events)),
            "events": events,
        })
    return ordering


def validate(df: pd.DataFrame, mapping: dict, excluded=None, row_fixes=None,
             excluded_rows=None, exclude_all_invalid=False, cache=None,
             activity_aliases=None) -> dict:
    # Resolve mapped names against the actual headers (case/whitespace
    # tolerant) so validation always inspects the intended column --
    # e.g. Activity is read from the mapped 'Event' column only, never
    # from Resolver or any other column.
    mapping = _resolve_mapping(df, mapping or {})
    aliases = _clean_activity_aliases(activity_aliases)
    errors, warnings = [], []
    excluded = [str(c) for c in (excluded or []) if str(c) in df.columns]
    stats = {
        "rows": int(len(df)),
        "cases": 0,
        "activities": 0,
        "columns": int(df.shape[1]),
        "unmapped_columns": [],
        "excluded_columns": excluded,
    }
    mapped_cols = {c for c in mapping.values() if c}
    stats["unmapped_columns"] = [
        str(c) for c in df.columns if c not in mapped_cols and str(c) not in excluded
    ]

    for role in REQUIRED_ROLES:
        col = mapping.get(role)
        if not col or col not in df.columns:
            errors.append({
                "code": f"missing_mapping_{role}",
                "message": f"No column mapped to {role}",
                "count": 1,
            })

    invalid_rows = []
    ordering = _empty_ordering()
    stats.update({
        "total_source_rows": int(len(df)),
        "valid_events": 0,
        "invalid_events": 0,
        "excluded_events": 0,
        "fixed_rows": 0,
        "total_cases": 0,
        "source_cases": 0,
        "unique_activities": 0,
        "source_activities": 0,
        "out_of_order_events": 0,
        "affected_cases": 0,
        "preserved_custom_attributes": list(stats["unmapped_columns"]),
        "invalid_rows_total": 0,
        "invalid_rows_showing": 0,
        "activity_aliases_applied": 0,
    })

    if not errors:
        base = _get_base_validation(df, mapping, cache, aliases)
        n = base["n"]
        raw_fixes = _parse_row_fixes(row_fixes, n)
        fixes = (
            {idx: aliases.get(value, value) for idx, value in raw_fixes.items()}
            if aliases else raw_fixes
        )
        excluded_idx = _parse_excluded_rows(excluded_rows, n)
        # A user-supplied Activity can only repair a row whose sole
        # problems are the missing Activity; it never overwrites a
        # present value and never rescues a missing Case/timestamp.
        fixable = {
            idx for idx in fixes
            if base["missing_act"][idx] and not base["missing_case"][idx]
            and not base["invalid_ts"][idx] and idx not in excluded_idx
        }
        eff_valid = base["base_valid"].copy()
        for idx in fixable:
            eff_valid[idx] = True
        for idx in excluded_idx:
            eff_valid[idx] = False
        if exclude_all_invalid:
            # Explicit bulk action from the review step: every row that
            # is still invalid (after fixes) counts as excluded.
            excluded_idx.update(int(i) for i in np.flatnonzero(~eff_valid))
        excluded_mask = np.zeros(n, dtype=bool)
        if excluded_idx:
            excluded_mask[sorted(excluded_idx)] = True
        unresolved = np.flatnonzero(~eff_valid & ~excluded_mask)

        # Alias entries that actually merged at least one imported
        # event (base-valid row still in effect, or a manual fix whose
        # supplied value is an alias key).
        aliases_applied = 0
        if aliases:
            matched = set()
            raw_arr = base["raw_act_arr"]
            for value in set(raw_arr[eff_valid].tolist()):
                if value in aliases:
                    matched.add(value)
            for idx in fixable:
                raw_fix = raw_fixes.get(idx)
                if raw_fix in aliases:
                    matched.add(raw_fix)
            aliases_applied = len(matched)

        # Case/activity totals: adjust the cached counters by only the
        # rows whose validity changed, instead of rescanning the log.
        case_counter = dict(base["valid_case_counter"])
        act_counter = dict(base["valid_act_counter"])
        changed = np.flatnonzero(eff_valid != base["base_valid"])
        act_code_by_value = base["act_code_by_value"]
        for idx in changed:
            idx = int(idx)
            case_code = int(base["case_codes"][idx])
            if eff_valid[idx]:
                case_counter[case_code] = case_counter.get(case_code, 0) + 1
                if idx in fixable:
                    value = fixes[idx]
                    act_code = act_code_by_value.get(value)
                    if act_code is None:
                        act_code = len(act_code_by_value)
                        act_code_by_value[value] = act_code
                else:
                    act_code = int(base["act_codes"][idx])
                act_counter[act_code] = act_counter.get(act_code, 0) + 1
            else:
                for counter, code in (
                    (case_counter, case_code),
                    (act_counter, int(base["act_codes"][idx])),
                ):
                    if counter.get(code, 0) <= 1:
                        counter.pop(code, None)
                    else:
                        counter[code] -= 1

        # Ordering: only cases containing a changed row can change
        # their descent count; recompute just those sequences.
        per_case = dict(base["per_case_descent"])
        first_pos = dict(base["first_descent_pos"])
        if len(changed):
            affected = []
            seen = set()
            for idx in changed:
                case_value = str(base["case_arr"][int(idx)])
                if case_value and case_value not in seen:
                    seen.add(case_value)
                    affected.append(case_value)
            for case_value in affected:
                per_case.pop(case_value, None)
                first_pos.pop(case_value, None)
                prev_ts, count, first = None, 0, None
                for pos in np.flatnonzero(base["case_arr"] == case_value):
                    if not eff_valid[pos]:
                        continue
                    ts_value = int(base["ts_ns"][pos])
                    if prev_ts is not None and ts_value < prev_ts:
                        count += 1
                        if first is None:
                            first = int(pos)
                    prev_ts = ts_value
                if count:
                    per_case[case_value] = count
                    first_pos[case_value] = first
        ordering = _ordering_examples(base, eff_valid, fixes, per_case, first_pos)

        # Unresolved invalid rows, with their original values. Only the
        # first MAX_INVALID_ROWS are detailed; the count is exact.
        for idx in unresolved[:MAX_INVALID_ROWS]:
            idx = int(idx)
            reasons = []
            if base["missing_case"][idx]:
                reasons.append("missing_case_id")
            if base["missing_act"][idx]:
                reasons.append("missing_activity")
            if base["invalid_ts"][idx]:
                reasons.append("invalid_timestamp")
            original = df.iloc[idx]
            raw_activity = original[mapping["activity"]] if mapping.get("activity") in df.columns else None
            if isinstance(raw_activity, pd.Series):  # duplicate header label
                raw_activity = raw_activity.iloc[0]
            diagnostic = _activity_diagnostic(
                raw_activity, str(base["act_arr"][idx]),
                mapping.get("activity"), case_id=str(base["case_arr"][idx]),
            )
            invalid_rows.append({
                **_event_ref(idx, base["orig_pos"][idx] if "orig_pos" in base else idx),
                "error": {
                    "missing_activity": "Missing activity",
                    "missing_case_id": "Missing Case ID",
                    "invalid_timestamp": "Invalid timestamp",
                }[reasons[0]],
                **diagnostic,
                "case_id": str(base["case_arr"][idx]),
                "activity": str(base["act_arr"][idx]),
                "timestamp": str(original[mapping["timestamp"]]) if mapping["timestamp"] in df.columns else "",
                "reasons": reasons,
                "fixable_activity": bool(
                    base["missing_act"][idx] and not base["missing_case"][idx]
                    and not base["invalid_ts"][idx]
                ),
                "values": {
                    str(col): (
                        "" if original[col] is None
                        or (not isinstance(original[col], pd.Series)
                            and _missing_kind(original[col]) in ("null", "NaN"))
                        else str(original[col].iloc[0] if isinstance(original[col], pd.Series) else original[col])
                    )
                    for col in df.columns
                },
            })

        def _unresolved_count(mask) -> int:
            return int(mask[unresolved].sum()) if len(unresolved) else 0

        missing_case_n = _unresolved_count(base["missing_case"])
        if missing_case_n:
            warnings.append({
                "code": "missing_case_id",
                "message": (
                    f"{missing_case_n} rows have no Case ID value; exclude them "
                    "before import (they are listed individually below)"
                ),
                "count": missing_case_n,
            })
        missing_act_n = _unresolved_count(base["missing_act"])
        if missing_act_n:
            warning = {
                "code": "missing_activity",
                "message": (
                    f"{missing_act_n} rows have no Activity value; provide an "
                    "Activity for each or exclude it before import "
                    "(no activity name is ever invented)"
                ),
                "count": missing_act_n,
                "mapped_column": str(mapping.get("activity")),
            }
            first_missing = next(
                (int(i) for i in unresolved if base["missing_act"][i]), None
            )
            if first_missing is not None:
                raw_first = df.iloc[first_missing][mapping["activity"]] \
                    if mapping.get("activity") in df.columns else None
                if isinstance(raw_first, pd.Series):
                    raw_first = raw_first.iloc[0]
                warning["first_offending_row"] = {
                    **_event_ref(
                        first_missing,
                        base["orig_pos"][first_missing] if "orig_pos" in base else first_missing,
                    ),
                    "error": "Missing activity",
                    **_activity_diagnostic(
                        raw_first, str(base["act_arr"][first_missing]),
                        mapping.get("activity"),
                        case_id=str(base["case_arr"][first_missing]),
                    ),
                }
            warnings.append(warning)
        invalid_ts_n = _unresolved_count(base["invalid_ts"])
        if invalid_ts_n:
            warnings.append({
                "code": "invalid_timestamps",
                "message": (
                    f"{invalid_ts_n} timestamps could not be parsed; "
                    "exclude those rows before import"
                ),
                "count": invalid_ts_n,
            })
        # Informational warnings from the (cached) base-valid set.
        if base["duplicate_events"]:
            warnings.append({
                "code": "duplicate_events",
                "message": f"{base['duplicate_events']} rows belong to events repeated with the same case, activity and timestamp",
                "count": base["duplicate_events"],
            })
        if base["identical_timestamps"]:
            warnings.append({
                "code": "identical_timestamps",
                "message": f"{base['identical_timestamps']} events share a timestamp with another activity in the same case; their source order is kept",
                "count": base["identical_timestamps"],
            })
        if base["single_event_cases"]:
            warnings.append({
                "code": "single_event_cases",
                "message": f"{base['single_event_cases']} cases contain only one event",
                "count": base["single_event_cases"],
            })
        if ordering["out_of_order_events"]:
            warnings.append({
                "code": "out_of_order_events",
                "message": (
                    f"{ordering['out_of_order_events']} events in "
                    f"{ordering['affected_cases']} cases appear out of chronological "
                    "order in the source file; automatic stable sorting by Case ID "
                    "and Timestamp will be applied before discovery "
                    "(sorting reorders events only and deletes none)"
                ),
                "count": ordering["out_of_order_events"],
                "affected_cases": ordering["affected_cases"],
                "auto_sort": True,
            })
        if base["invalid_cost"]:
            warnings.append({
                "code": "invalid_cost",
                "message": f"{base['invalid_cost']} cost values are not numeric and will be kept as missing",
                "count": base["invalid_cost"],
            })

        preserved = list(stats["unmapped_columns"])
        stats.update({
            "cases": int(len(case_counter)),
            "total_cases": int(len(case_counter)),
            "source_cases": base["source_cases"],
            "activities": int(len(act_counter)),
            "unique_activities": int(len(act_counter)),
            "source_activities": base["source_activities"],
            "valid_events": int(eff_valid.sum()),
            "invalid_events": int(len(unresolved)),
            "excluded_events": int(len(excluded_idx)),
            "fixed_rows": int(len(fixable)),
            "out_of_order_events": ordering["out_of_order_events"],
            "affected_cases": ordering["affected_cases"],
            "preserved_custom_attributes": preserved,
            "invalid_rows_total": int(len(unresolved)),
            "invalid_rows_showing": int(len(invalid_rows)),
            "activity_aliases_applied": aliases_applied,
        })

    return {
        "errors": errors,
        "warnings": warnings,
        "stats": stats,
        "blocking": bool(errors),
        "invalid_rows": invalid_rows,
        "invalid_rows_total": int(stats["invalid_events"]),
        "invalid_rows_truncated": bool(stats["invalid_events"] > len(invalid_rows)),
        "ordering": ordering,
        "activity_aliases": dict(aliases),
        "import_summary": {
            "total_source_rows": stats["total_source_rows"],
            "valid_events": stats["valid_events"],
            "invalid_events": stats["invalid_events"],
            "excluded_events": stats["excluded_events"],
            "fixed_rows": stats["fixed_rows"],
            "total_cases": stats["total_cases"],
            "unique_activities": stats["unique_activities"],
            "out_of_order_events": stats["out_of_order_events"],
            "affected_cases": stats["affected_cases"],
            "preserved_custom_attributes": stats["preserved_custom_attributes"],
            "activity_aliases_applied": stats["activity_aliases_applied"],
        },
    }


# ------------------------------------------------------------ normalization

def normalize(df: pd.DataFrame, mapping: dict, excluded=None, row_fixes=None,
              excluded_rows=None, exclude_all_invalid=False,
              activity_aliases=None) -> pd.DataFrame:
    """Canonical XES columns, sorted by Case ID then Timestamp.

    Applies the user's row decisions (manual Activity fixes, explicit
    row exclusions) and keeps every remaining valid event exactly
    once: the stable sort only reorders. Accepted near-duplicate
    activity names (``activity_aliases``) are canonicalized in the
    emitted concept:name after row fixes; blank activities stay blank
    and are dropped as before. The original uploaded frame is never
    mutated. Each output row carries SOURCE_ROW_COLUMN, its 1-based
    data-row position in the source file. Rows that are still invalid
    (api.py blocks import in that state, so this is only a safety net
    for direct callers) and explicitly excluded rows are the only ones
    omitted."""
    mapping = _resolve_mapping(df, mapping or {})
    aliases = _clean_activity_aliases(activity_aliases)
    excluded = {str(c) for c in (excluded or [])}
    n = len(df)
    case_arr = _clean_str_series(df[mapping["case_id"]]).to_numpy(dtype=object)
    act_arr = _clean_str_series(df[mapping["activity"]]).to_numpy(dtype=object)
    parsed_ts = _parse_timestamps(df[mapping["timestamp"]])

    # Manual Activity repairs: only fill a genuinely missing Activity
    # on a row whose Case ID and timestamp are valid.
    for idx, value in _parse_row_fixes(row_fixes, n).items():
        if act_arr[idx] == "" and case_arr[idx] != "" and not pd.isna(parsed_ts.iat[idx]):
            act_arr[idx] = value

    # Apply aliases once across present values and repaired values
    # alike, before validity/exclusion filtering ('' stays '').
    act_arr = _apply_activity_aliases(act_arr, aliases)

    valid = (case_arr != "") & (act_arr != "") & parsed_ts.notna().to_numpy(dtype=bool)
    excluded_mask = np.zeros(n, dtype=bool)
    excluded_idx = _parse_excluded_rows(excluded_rows, n)
    if exclude_all_invalid:
        excluded_idx.update(int(i) for i in np.flatnonzero(~valid))
    if excluded_idx:
        excluded_mask[sorted(excluded_idx)] = True
    valid &= ~excluded_mask
    valid_pos = np.flatnonzero(valid)

    def _str_attr(series):
        arr = _clean_str_series(series).to_numpy(dtype=object)
        return np.where(arr[valid_pos] == "", None, arr[valid_pos])

    out = pd.DataFrame({
        CANONICAL["case_id"]: case_arr[valid_pos],
        CANONICAL["activity"]: act_arr[valid_pos],
        CANONICAL["timestamp"]: parsed_ts.to_numpy()[valid_pos],
    })
    out[SOURCE_ROW_COLUMN] = (_orig_positions(df)[valid_pos] + 1).astype(int)

    for role in ("resource", "department", "lifecycle"):
        col = mapping.get(role)
        if col and col in df.columns:
            out[CANONICAL[role]] = _str_attr(df[col])
    if mapping.get("cost") and mapping["cost"] in df.columns:
        out[CANONICAL["cost"]] = pd.to_numeric(df[mapping["cost"]], errors="coerce").to_numpy()[valid_pos]
    for role in ("start_timestamp", "end_timestamp"):
        col = mapping.get(role)
        if col and col in df.columns:
            out[CANONICAL[role]] = _parse_timestamps(df[col]).to_numpy()[valid_pos]

    # Preserve every unmapped column under its original name, unless the
    # user explicitly excluded it in the wizard. A source column that
    # happens to share the metadata name is kept as '<name>_attr'.
    used = {c for c in mapping.values() if c} | excluded
    for col in df.columns:
        if col in used:
            continue
        name = str(col)
        if name in out.columns:
            name = f"{name}_attr"
        out[name] = _str_attr(df[col])

    # Stable sort by Case ID and Timestamp: events with identical
    # timestamps keep their relative source order. Sorting reorders
    # rows only -- nothing is dropped, duplicated or invented here.
    return out.sort_values(
        [CANONICAL["case_id"], CANONICAL["timestamp"]], kind="mergesort"
    ).reset_index(drop=True)
