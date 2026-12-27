"""Privacy-preserving payload construction for remote AI analysis.

This module builds the exact, JSON-serializable payload that may leave the
machine for an analysis. It respects the selected sharing level and always
protects PII, free text, identifier-like columns and raw case ids.

Sharing levels:
  1  aggregates                 activity/edge/variant/fact aggregates only
  2  aggregates_plus_categories + low-cardinality, non-sensitive category values
  3  sample_rows                + explicitly ticked local sample rows

Nothing here imports ``ai.facts`` or ``ai.plan`` and nothing performs I/O.
"""

from __future__ import annotations

import json
import math
import numbers
import re
from typing import Any, Iterable

SHARING_LABELS = {
    1: "aggregates",
    2: "aggregates_plus_categories",
    3: "sample_rows",
}

# Columns that are always considered sensitive, regardless of header casing.
BUNDLED_SENSITIVE_COLUMNS = frozenset({
    "reporter",
    "resolver",
    "short description",
    "claimant_name",
    "agent_name",
    "adjuster_name",
})

MISSING_TOKENS = frozenset({
    "", "na", "n/a", "null", "none", "nan", "-", "nil", "<na>", "nat", "<nat>",
})

MAX_CATEGORY_VALUES = 200
MAX_CATEGORY_UNIQUE = 20
MAX_SAMPLE_VALUE_CHARS = 120

# ------------------------------------------------------------------ helpers

_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, numbers.Real):
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False
    return False


def _as_number(value: Any, default=None):
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        if not math.isfinite(number):
            return default
        return number
    if isinstance(value, str):
        text = value.strip()
        if text and _NUMBER_RE.match(text):
            try:
                number = float(text)
            except ValueError:
                return default
            if not math.isfinite(number):
                return default
            if re.match(r"^[+-]?\d+$", text):
                return int(text)
            return number
    return default


def _as_int(value: Any, default: int = 0) -> int:
    number = _as_number(value, None)
    if number is None:
        return int(default)
    try:
        return int(round(number))
    except (TypeError, ValueError, OverflowError):
        return int(default)


def _as_float(value: Any, default: float = 0.0) -> float:
    number = _as_number(value, None)
    if number is None:
        return float(default)
    try:
        return float(number)
    except (TypeError, ValueError, OverflowError):
        return float(default)


def _cap(value: Any, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return int(default)
    if isinstance(value, numbers.Real):
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            return int(default)
        if number < 0:
            return 0
        return number
    return int(default)


def _cell_to_str(value: Any) -> str:
    """Convert a cell to a stripped string, mapping null/missing to ''."""
    if value is None:
        return ""
    if isinstance(value, str):
        text = value.strip()
        return "" if text.lower() in MISSING_TOKENS else text
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        return str(value)
    if type(value).__name__ in ("NAType", "NaTType"):
        return ""
    try:
        if value != value:  # NaN-like objects
            return ""
    except Exception:  # noqa: BLE001 - exotic cell objects
        pass
    try:
        text = str(value).strip()
    except Exception:  # noqa: BLE001
        return ""
    return "" if text.lower() in MISSING_TOKENS else text


def _series_strings(series: Any) -> list[str]:
    """Extract non-missing stripped strings from a Series / iterable."""
    if series is None:
        return []
    if isinstance(series, str):
        raw = [series]
    elif isinstance(series, dict):
        raw = list(series.values())
    elif hasattr(series, "tolist"):
        try:
            raw = series.tolist()
        except Exception:  # noqa: BLE001
            raw = []
        if not isinstance(raw, list):
            raw = [raw]
    else:
        try:
            raw = list(series)
        except TypeError:
            raw = [series]
    out = []
    for value in raw:
        text = _cell_to_str(value)
        if text:
            out.append(text)
    return out


def _str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        items = [value]
    elif isinstance(value, dict):
        items = list(value.values())
    else:
        try:
            items = list(value)
        except TypeError:
            items = [value]
    out = []
    for item in items:
        if item is None or isinstance(item, (dict, list, tuple, set)):
            continue
        text = _cell_to_str(item)
        if text:
            out.append(text)
    return out


# ------------------------------------------------------------- case aliases

def case_alias(index_or_map):
    """Return ``case_001`` for a 1-based integer index, or a copy of a map.

    Aliases map back to real case ids only locally; they are never reversed
    into raw ids in the outgoing payload.
    """
    if isinstance(index_or_map, bool):
        raise TypeError("case_alias index must be an integer")
    if isinstance(index_or_map, numbers.Integral):
        return f"case_{int(index_or_map):03d}"
    if isinstance(index_or_map, dict):
        return {str(k): str(v) for k, v in index_or_map.items()}
    raise TypeError("case_alias expects a 1-based integer index or an alias map")


def build_case_alias_map(case_ids: Iterable[Any]) -> dict[str, str]:
    """Deterministically map sorted unique case ids to ``case_001``..."""
    unique = sorted({str(cid) for cid in case_ids if cid is not None})
    return {cid: case_alias(index) for index, cid in enumerate(unique, start=1)}


# ------------------------------------------------------- column classification

_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _name_tokens(name: Any) -> list[str]:
    if name is None:
        return []
    text = _CAMEL_RE.sub(" ", str(name))
    return [token for token in _NON_ALNUM_RE.split(text.lower()) if token]


_BUNDLED_NORMALIZED = frozenset(
    " ".join(_name_tokens(name)) for name in BUNDLED_SENSITIVE_COLUMNS
)
_BUNDLED_COMPACT = frozenset(
    "".join(_name_tokens(name)) for name in BUNDLED_SENSITIVE_COLUMNS
)

_SYSTEM_COMPACT = frozenset({
    "sourcerow",
    "caseid", "caseconceptname", "case",
    "conceptname", "activity", "activityname",
    "timetimestamp", "timestamp", "eventtime", "eventtimestamp",
    "eventdate", "datetime", "date", "time", "createdat", "completetime",
    "activitytime", "starttimestamp", "starttime", "startdate",
    "endtimestamp", "endtime", "enddate",
})

_ID_LAST_TOKENS = frozenset({"id", "uuid", "guid", "identifier"})
_ID_ANY_TOKENS = frozenset({"uuid", "guid"})
_ID_COMPACT = frozenset({
    "caseid", "ticketid", "recordid", "rowid", "eventid", "traceid",
    "uuid", "guid", "incidentid", "orderid", "processid",
    "processinstanceid", "instanceid", "correlationid", "workitemid",
    "customerid", "userid", "employeeid", "claimid", "invoiceno",
    "invoiceid", "claimno", "claimnumber", "caseno", "casenumber",
    "caseref", "casereference", "ticketno", "ticketnumber", "recordno",
    "recordnumber", "eventno", "eventnumber", "id",
})
_ID_ENTITY_TOKENS = frozenset({
    "case", "ticket", "record", "event", "row", "incident", "order",
    "claim", "invoice", "customer", "user", "employee", "process",
})
_ID_SUFFIX_TOKENS = frozenset({"no", "num", "number", "ref", "reference", "key"})

# Identity / person-name headers.
_PERSON_TOKENS = frozenset({
    "reporter", "resolver", "claimant", "agent", "adjuster", "customer",
    "employee", "manager", "assignee", "owner", "person", "contact", "user",
    "resource", "originator", "handler", "actor", "responsible",
    "assignedto", "assigneduser", "performedby", "username", "requester",
    "submitter", "author", "creator", "operator", "technician", "supervisor",
    "client", "patient", "applicant", "member", "staff", "worker", "seller",
    "buyer", "vendor", "supplier", "broker", "underwriter", "witness",
})
_HARD_IDENTITY_TOKENS = frozenset({
    "name", "fullname", "firstname", "lastname", "surname", "forename",
    "middlename", "email", "mail", "phone", "telephone", "mobile", "tel",
    "cell", "address", "street", "zip", "zipcode", "postal", "postcode",
    "contact", "username", "login", "handle", "signature", "ssn", "passport",
    "iban",
})
_SAFE_QUALIFIERS = frozenset({
    "type", "age", "category", "status", "segment", "tier", "group", "level",
    "class", "kind", "region", "country", "state", "city", "zone", "channel",
    "source", "count", "total", "rate", "ratio", "score", "flag", "band",
    "bucket", "range", "stage", "priority", "size", "volume", "frequency",
    "share", "pct", "percent", "percentage", "duration", "hours", "days",
    "avg", "average", "max", "min", "mean", "sum",
})

_FREE_TEXT_TOKENS = frozenset({
    "description", "comment", "comments", "note", "notes", "text",
    "message", "messages", "subject", "body", "feedback", "resolution",
    "address", "email", "phone", "url", "uri", "website", "link", "details",
    "detail", "content", "transcript", "narrative", "remarks", "remark",
    "freeform", "freetext", "summary",
})
_FREE_TEXT_COMPACT = frozenset({
    "shortdescription", "longdescription", "detaileddescription",
    "freetext", "freeform", "emailaddress", "phonenumber",
})

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
_PHONE_RE = re.compile(r"^\+?[0-9()\-.\s]{7,}$")


def is_system_column(name: Any) -> bool:
    """True for process/system columns (case id, activity, timestamp, row)."""
    tokens = _name_tokens(name)
    if not tokens:
        return False
    return "".join(tokens) in _SYSTEM_COMPACT


def _is_identifier(tokens: list[str], compact: str) -> bool:
    if not tokens:
        return False
    if tokens[-1] in _ID_LAST_TOKENS:
        return True
    if any(token in _ID_ANY_TOKENS for token in tokens):
        return True
    if compact in _ID_COMPACT:
        return True
    token_set = set(tokens)
    if token_set & _ID_ENTITY_TOKENS and token_set & _ID_SUFFIX_TOKENS:
        return True
    return False


def _is_personal(tokens: list[str]) -> bool:
    if not tokens:
        return False
    token_set = set(tokens)
    if token_set & _HARD_IDENTITY_TOKENS:
        return True
    if not (token_set & _PERSON_TOKENS):
        return False
    others = token_set - _PERSON_TOKENS
    if not others:
        return True
    # Allow non-identifying refinements such as claimant_age / user_type.
    return not (others <= _SAFE_QUALIFIERS)


def _content_is_sensitive(values: list[str]) -> bool:
    if not values:
        return False
    n = len(values)
    lengths = [len(value) for value in values]
    mean_length = sum(lengths) / n
    unique_ratio = len(set(values)) / n
    if mean_length > 40:
        return True
    if unique_ratio > 0.6 and mean_length > 25:
        return True
    if any(_EMAIL_RE.search(value) or _URL_RE.search(value) for value in values):
        return True
    space_ratio = sum(1 for value in values if any(ch.isspace() for ch in value)) / n
    if space_ratio >= 0.5 and mean_length > 20:
        return True
    multiword_ratio = sum(1 for value in values if len(value.split()) >= 3) / n
    if multiword_ratio >= 0.5:
        return True
    phone_like = sum(
        1
        for value in values
        if _PHONE_RE.match(value) and sum(1 for ch in value if ch.isdigit()) >= 7
    )
    if phone_like / n >= 0.5:
        return True
    return False


def classify_column(name: Any, series: Any = None) -> dict:
    """Classify a column as sensitive or safe using header and content.

    ``series`` may be a pandas Series or any iterable of local cell values.
    Returns ``{"name": str, "sensitive": bool, "reasons": [str, ...]}``.
    """
    col_name = "" if name is None else str(name)
    tokens = _name_tokens(col_name)
    compact = "".join(tokens)
    normalized = " ".join(tokens)
    reasons: list[str] = []
    if normalized in _BUNDLED_NORMALIZED or compact in _BUNDLED_COMPACT:
        reasons.append("bundled_sensitive")
    if _is_identifier(tokens, compact):
        reasons.append("identifier")
    if _is_personal(tokens):
        reasons.append("personal")
    if (set(tokens) & _FREE_TEXT_TOKENS) or compact in _FREE_TEXT_COMPACT:
        reasons.append("free_text")
    if series is not None:
        values = _series_strings(series)
        if _content_is_sensitive(values):
            reasons.append("content")
    return {"name": col_name, "sensitive": bool(reasons), "reasons": reasons}


def is_sensitive_column(name: Any, series: Any = None) -> bool:
    """True when the column header or its values must not leave the machine."""
    return classify_column(name, series)["sensitive"]


def low_cardinality_values(series: Any, max_unique: int = 20):
    """Return sorted distinct non-empty values, or None.

    Returns None when the column is sensitive, when there are more than
    ``max_unique`` distinct values, or when ``max_unique`` is invalid.
    An empty series yields ``[]``; a single distinct value is allowed.
    """
    if isinstance(max_unique, bool):
        return None
    try:
        limit = int(max_unique)
    except (TypeError, ValueError, OverflowError):
        return None
    if limit < 1:
        return None
    name = getattr(series, "name", None)
    if is_sensitive_column(name if name is not None else "", series):
        return None
    values = _series_strings(series)
    distinct = sorted(set(values))
    if len(distinct) > limit:
        return None
    return distinct


# ------------------------------------------------------------ sample source

class _SampleSourceView:
    """Read-only, defensive view over a DataFrame or list of row dicts."""

    def __init__(self, sample_source: Any):
        self.columns: list[str] = []
        self.row_count = 0
        self._col_values: dict[str, list] = {}
        self._rows: list[dict] | None = None
        self._kind: str | None = None
        if sample_source is None:
            return

        if hasattr(sample_source, "columns") and hasattr(sample_source, "iloc"):
            try:
                raw_cols = list(sample_source.columns)
                source_cols = list(sample_source.columns)
                seen: set[str] = set()
                for pos, raw_col in enumerate(raw_cols):
                    col = str(raw_col).strip()
                    if not col or col in seen:
                        continue
                    seen.add(col)
                    self.columns.append(col)
                    try:
                        values = sample_source.iloc[:, pos].tolist()
                    except Exception:  # noqa: BLE001
                        try:
                            values = sample_source[source_cols[pos]].tolist()
                        except Exception:  # noqa: BLE001
                            values = []
                    self._col_values[col] = values if isinstance(values, list) else list(values)
                try:
                    self.row_count = int(len(sample_source))
                except Exception:  # noqa: BLE001
                    self.row_count = 0
                self._kind = "frame"
                return
            except Exception:  # noqa: BLE001
                self.columns = []
                self._col_values = {}
                self.row_count = 0

        if isinstance(sample_source, dict):
            sample_source = [sample_source]
        if isinstance(sample_source, (str, bytes)):
            return
        try:
            iterable = list(sample_source)
        except TypeError:
            return
        rows = [row for row in iterable if isinstance(row, dict)]
        self._kind = "rows"
        self._rows = rows
        self.row_count = len(rows)
        cols: list[str] = []
        seen_cols: set[str] = set()
        for row in rows:
            for key in row.keys():
                col = str(key).strip()
                if col and col not in seen_cols:
                    seen_cols.add(col)
                    cols.append(col)
        self.columns = cols

    def has_column(self, column: str) -> bool:
        return column in self.columns

    def values(self, column: str) -> list:
        if column in self._col_values:
            return list(self._col_values[column])
        if self._rows is not None:
            return [row.get(column) for row in self._rows]
        return []

    def iter_rows(self, limit: int):
        if self._kind == "frame":
            count = max(0, min(int(limit), self.row_count))
            for i in range(count):
                row = {}
                for col in self.columns:
                    values = self._col_values.get(col, [])
                    row[col] = values[i] if i < len(values) else None
                yield row
        elif self._kind == "rows" and self._rows is not None:
            for row in self._rows[: max(0, int(limit))]:
                yield {str(key).strip(): value for key, value in row.items()}


class _ValueSource:
    """Column values from sample_source first, then analysis case attributes."""

    def __init__(self, analysis: dict, sample_source: Any):
        self._view = _SampleSourceView(sample_source)
        cases = analysis.get("cases") if isinstance(analysis.get("cases"), list) else []
        self._cases = cases

    @property
    def sample_view(self) -> _SampleSourceView:
        return self._view

    def _case_values(self, column: str) -> list:
        out = []
        for case in self._cases:
            if isinstance(case, dict) and isinstance(case.get("attributes"), dict):
                attrs = case["attributes"]
                if column in attrs:
                    out.append(attrs.get(column))
        return out

    def values_for(self, column: str) -> list:
        col = str(column).strip()
        values = self._view.values(col) if self._view.has_column(col) else []
        if _series_strings(values):
            return values
        case_values = self._case_values(col)
        if _series_strings(case_values):
            return case_values
        return values


def _low_card_distinct(values: Iterable[Any], max_unique: int = MAX_CATEGORY_UNIQUE):
    strings = _series_strings(list(values))
    distinct = sorted(set(strings))
    if len(distinct) > max_unique:
        return None
    return distinct


# ------------------------------------------------------------ facts scrubbing

def _clean_numeric_metrics(metrics: Any) -> dict:
    out: dict[str, Any] = {}
    if not isinstance(metrics, dict):
        return out
    for key, value in metrics.items():
        if key == "by_group":
            continue
        if not isinstance(key, str):
            key = str(key)
        if _is_number(value):
            number = _as_number(value)
            if number is not None:
                out[key] = number
    return out


def _scrub_ref_edges(value: Any) -> list:
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        if isinstance(item, dict):
            entry = {}
            for key in ("source", "target"):
                if key in item and item[key] is not None:
                    entry[key] = str(item[key])
            if "count" in item and _is_number(item["count"]):
                entry["count"] = _as_int(item["count"], 0)
            if entry:
                out.append(entry)
        elif isinstance(item, (list, tuple)):
            pair = [str(x) for x in item if x is not None and not isinstance(x, (dict, list, tuple))][:2]
            if pair:
                out.append(pair)
        elif isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


def _scrub_fact(ftype: str, refs: dict, metrics: dict, *, level: int,
                categories: dict, alias_map: dict[str, str]):
    """Return (refs, metrics) containing only whitelisted, safe content."""
    cleaned_metrics = _clean_numeric_metrics(metrics)
    out: dict[str, Any] = {}

    if ftype == "wait_edge":
        edge = refs.get("edge")
        if isinstance(edge, dict) and ("source" in edge or "target" in edge):
            out["edge"] = {
                "source": str(edge.get("source", "")),
                "target": str(edge.get("target", "")),
            }
        if "nodes" in refs:
            out["nodes"] = _str_list(refs.get("nodes"))
        return out, cleaned_metrics

    if ftype in ("wait_overview", "duration_distribution", "resource_handover"):
        return {}, cleaned_metrics

    if ftype in ("variant_summary", "variant", "variant_slow"):
        if "variant_index" in refs and _is_number(refs.get("variant_index")):
            out["variant_index"] = _as_int(refs.get("variant_index"), 0)
        if "activities" in refs:
            out["activities"] = _str_list(refs.get("activities"))
        return out, cleaned_metrics

    if ftype == "variant_tail":
        if "variant_indices" in refs:
            raw = refs.get("variant_indices")
            if isinstance(raw, (list, tuple)):
                out["variant_indices"] = [
                    _as_int(item, 0) for item in raw if _is_number(item)
                ]
        return out, cleaned_metrics

    if ftype in ("rework_repeat", "rework_loop", "ending_start", "ending_end"):
        if "nodes" in refs:
            out["nodes"] = _str_list(refs.get("nodes"))
        return out, cleaned_metrics

    if ftype == "rework_self_loop":
        if "nodes" in refs:
            out["nodes"] = _str_list(refs.get("nodes"))
        if "edges" in refs:
            out["edges"] = _scrub_ref_edges(refs.get("edges"))
        return out, cleaned_metrics

    if ftype in ("ending_unfinished", "duration_outliers"):
        raw_case_ids = refs.get("case_ids")
        if isinstance(raw_case_ids, (list, tuple)):
            aliases = []
            seen = set()
            for raw_id in raw_case_ids:
                if raw_id is None:
                    continue
                alias = alias_map.get(str(raw_id))
                if alias is None or alias in seen:
                    continue
                seen.add(alias)
                aliases.append(alias)
            out["case_aliases"] = aliases
        return out, cleaned_metrics

    if ftype == "volume_starts":
        if level >= 3:
            if "peak_dates" in refs:
                out["peak_dates"] = _str_list(refs.get("peak_dates"))
            if "gap_dates" in refs:
                out["gap_dates"] = _str_list(refs.get("gap_dates"))
        return out, cleaned_metrics

    if ftype == "segment":
        attribute = refs.get("attribute")
        if attribute is not None:
            out["attribute"] = str(attribute)
        allowed_values = None
        if level >= 2 and attribute is not None:
            allowed_values = categories.get(str(attribute))
        by_group = metrics.get("by_group") if isinstance(metrics, dict) else None
        if allowed_values is not None:
            allowed_set = set(allowed_values)
            if "groups" in refs:
                groups = [g for g in _str_list(refs.get("groups")) if g in allowed_set]
                out["groups"] = groups
            if isinstance(by_group, dict):
                cleaned_groups = {}
                for group, group_metrics in by_group.items():
                    group_name = str(group)
                    if group_name not in allowed_set:
                        continue
                    if isinstance(group_metrics, dict):
                        cleaned_groups[group_name] = _clean_numeric_metrics(group_metrics)
                if cleaned_groups:
                    cleaned_metrics["by_group"] = cleaned_groups
        else:
            if "by_group" in metrics or "groups" in refs:
                cleaned_metrics["groups_redacted"] = True
        return out, cleaned_metrics

    if ftype == "resource_workload":
        attribute = refs.get("attribute")
        if attribute is not None:
            out["attribute"] = str(attribute)
        return out, cleaned_metrics

    if ftype == "data_quality":
        if "columns_with_missing" in refs:
            out["columns_with_missing"] = _str_list(refs.get("columns_with_missing"))
        return out, cleaned_metrics

    # Unknown fact type: never pass through arbitrary refs.
    return {}, cleaned_metrics


# ---------------------------------------------------------------- main build

def build_ai_payload(
    analysis: dict,
    facts: list[dict],
    *,
    sharing_level: int = 1,
    category_columns=(),
    sample_columns=(),
    sample_rows: int = 20,
    sample_source=None,
    max_activities: int = 60,
    max_edges: int = 100,
    max_variants: int = 25,
    max_variant_steps: int = 30,
    max_attributes: int = 40,
    max_facts: int = 120,
    max_sample_rows: int = 50,
    max_sample_columns: int = 20,
) -> dict:
    """Build the redacted payload that may be sent to the model.

    The inputs are never mutated. Output is plain JSON-serializable data and
    deterministic for identical inputs.
    """
    if isinstance(sharing_level, bool):
        raise ValueError("sharing_level must be 1, 2 or 3")
    if isinstance(sharing_level, str) and sharing_level.strip() in {"1", "2", "3"}:
        level = int(sharing_level.strip())
    elif isinstance(sharing_level, numbers.Integral) and int(sharing_level) in (1, 2, 3):
        level = int(sharing_level)
    else:
        raise ValueError("sharing_level must be 1, 2 or 3")

    analysis = analysis if isinstance(analysis, dict) else {}
    facts = list(facts) if isinstance(facts, (list, tuple)) else []

    cap_activities = _cap(max_activities, 60)
    cap_edges = _cap(max_edges, 100)
    cap_variants = _cap(max_variants, 25)
    cap_variant_steps = _cap(max_variant_steps, 30)
    cap_attributes = _cap(max_attributes, 40)
    cap_facts = _cap(max_facts, 120)
    cap_sample_rows = _cap(max_sample_rows, 50)
    cap_sample_columns = _cap(max_sample_columns, 20)
    requested_sample_rows = _cap(20 if sample_rows is None else sample_rows, 20)

    def _ticked(values) -> list[str]:
        if values is None:
            return []
        if isinstance(values, str):
            values = [values]
        out: list[str] = []
        try:
            iterator = list(values)
        except TypeError:
            return []
        for value in iterator:
            if value is None:
                continue
            name = str(value).strip()
            if name and name not in out:
                out.append(name)
        return out

    cat_ticked = _ticked(category_columns)
    sample_ticked = _ticked(sample_columns)

    # ---- local alias map (never leaves the machine)
    cases = analysis.get("cases") if isinstance(analysis.get("cases"), list) else []
    raw_case_ids: set[str] = set()
    for case in cases:
        if isinstance(case, dict) and case.get("case_id") is not None:
            raw_case_ids.add(str(case.get("case_id")))
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        if fact.get("type") in ("ending_unfinished", "duration_outliers"):
            refs = fact.get("refs")
            if isinstance(refs, dict) and isinstance(refs.get("case_ids"), (list, tuple)):
                for cid in refs.get("case_ids"):
                    if cid is not None:
                        raw_case_ids.add(str(cid))
    alias_map = build_case_alias_map(sorted(raw_case_ids))

    # ---- attributes catalog metadata
    raw_attributes: list[str] = []
    if isinstance(analysis.get("attributes"), (list, tuple)):
        raw_attributes = [str(a) for a in analysis["attributes"] if a is not None]
    else:
        for key in ("case_attributes", "event_attributes"):
            if isinstance(analysis.get(key), (list, tuple)):
                raw_attributes.extend(str(a) for a in analysis[key] if a is not None)
    attribute_order: list[str] = []
    seen_attr: set[str] = set()
    for col in raw_attributes:
        if col not in seen_attr:
            seen_attr.add(col)
            attribute_order.append(col)
    case_attrs = set(
        str(a) for a in analysis.get("case_attributes", [])
        if a is not None
    ) if isinstance(analysis.get("case_attributes"), (list, tuple)) else set()
    event_attrs = set(
        str(a) for a in analysis.get("event_attributes", [])
        if a is not None
    ) if isinstance(analysis.get("event_attributes"), (list, tuple)) else set()
    attribute_set = (set(attribute_order) | case_attrs | event_attrs) - {"source_row"}
    case_attrs &= attribute_set
    event_attrs &= attribute_set

    value_source = _ValueSource(analysis, sample_source)
    sample_view = value_source.sample_view

    def _classify(col: str) -> dict:
        return classify_column(col, value_source.values_for(col))

    candidate_cols: list[str] = []
    for col in list(attribute_order) + cat_ticked + sample_ticked:
        if col not in candidate_cols:
            candidate_cols.append(col)
    classification = {col: _classify(col) for col in candidate_cols}

    denied_ticked: list[str] = []

    def _deny_ticked(col: str) -> None:
        if col not in denied_ticked:
            denied_ticked.append(col)

    # ---- categories (level 2+)
    categories: dict[str, list[str]] = {}
    category_columns_included: list[str] = []
    cat_total_values = 0
    cat_sent_values = 0
    if level >= 2:
        eligible_categories: list[tuple[str, list[str]]] = []
        for col in cat_ticked:
            if col not in attribute_set:
                continue
            if is_system_column(col):
                _deny_ticked(col)
                continue
            info = classification.get(col) or _classify(col)
            if info["sensitive"]:
                continue  # listed in blocked_columns below
            distinct = _low_card_distinct(value_source.values_for(col), MAX_CATEGORY_UNIQUE)
            if not distinct:
                continue
            eligible_categories.append((col, distinct))
        cat_total_values = sum(len(values) for _, values in eligible_categories)
        remaining = MAX_CATEGORY_VALUES
        for col, values in eligible_categories:
            if remaining <= 0:
                break
            take = values[:remaining]
            if not take:
                continue
            categories[col] = take
            category_columns_included.append(col)
            remaining -= len(take)
        cat_sent_values = sum(len(values) for values in categories.values())

    # ---- sample rows (level 3 only)
    sample_rows_out: list[dict[str, str]] = []
    sample_columns_included: list[str] = []
    sample_cols_total_valid = 0
    sample_rows_total_available = 0
    sample_denied: list[str] = []
    if level >= 3:
        selected: list[str] = []
        for col in sample_ticked:
            if not sample_view.has_column(col):
                continue
            if is_system_column(col):
                sample_denied.append(col)
                continue
            info = classification.get(col) or _classify(col)
            if "identifier" in info["reasons"]:
                sample_denied.append(col)
                continue
            if col not in selected:
                selected.append(col)
        sample_cols_total_valid = len(selected)
        selected = selected[:cap_sample_columns]
        sample_columns_included = list(selected)
        if selected:
            row_limit = min(requested_sample_rows, cap_sample_rows)
            sample_rows_total_available = sample_view.row_count
            if row_limit > 0 and sample_view.row_count > 0:
                for row in sample_view.iter_rows(row_limit):
                    sample_rows_out.append({
                        col: _cell_to_str(row.get(col))[:MAX_SAMPLE_VALUE_CHARS]
                        for col in selected
                    })

    # ---- blocked columns
    blocked_columns: list[str] = []

    def _add_blocked(col: str) -> None:
        if col not in blocked_columns:
            blocked_columns.append(col)

    for col in candidate_cols:
        info = classification.get(col)
        if info and info["sensitive"]:
            if level >= 3 and col in sample_columns_included:
                continue
            _add_blocked(col)
    for col in denied_ticked:
        if not (level >= 3 and col in sample_columns_included):
            _add_blocked(col)
    for col in sample_denied:
        _add_blocked(col)

    # ---- summary (numeric only)
    summary_in = analysis.get("summary") if isinstance(analysis.get("summary"), dict) else {}
    dfg = analysis.get("dfg") if isinstance(analysis.get("dfg"), dict) else {}
    raw_variants = analysis.get("variants") if isinstance(analysis.get("variants"), list) else []
    dfg_nodes_raw = dfg.get("nodes") if isinstance(dfg.get("nodes"), list) else []
    dfg_nodes = [str(node) for node in dfg_nodes_raw if node is not None]
    summary_out = {
        "cases": _as_int(summary_in.get("cases", len(cases)), len(cases)),
        "events": _as_int(summary_in.get("events", 0), 0),
        "activities": _as_int(summary_in.get("activities", len(dfg_nodes)), len(dfg_nodes)),
        "variants": _as_int(summary_in.get("variants", len(raw_variants)), len(raw_variants)),
        "avg_case_hours": _as_float(summary_in.get("avg_case_hours", 0.0), 0.0),
        "max_case_hours": _as_float(summary_in.get("max_case_hours", 0.0), 0.0),
    }

    # ---- activities
    counts: dict[str, int] = {}
    activity_frequency = analysis.get("activity_frequency")
    if isinstance(activity_frequency, list):
        for entry in activity_frequency:
            if isinstance(entry, dict) and entry.get("activity") is not None:
                counts[str(entry["activity"])] = _as_int(entry.get("count", 0), 0)
    node_frequency = dfg.get("node_frequency")
    if isinstance(node_frequency, dict):
        for name, count in node_frequency.items():
            counts[str(name)] = _as_int(count, 0)
    for node in dfg_nodes:
        counts.setdefault(node, 0)
    incoming_raw = dfg.get("node_avg_incoming_hours")
    incoming = (
        {str(k): v for k, v in incoming_raw.items()}
        if isinstance(incoming_raw, dict) else {}
    )
    activities_all = []
    for name, count in counts.items():
        entry = {"activity": name, "count": int(count)}
        if name in incoming and _is_number(incoming[name]):
            entry["avg_incoming_wait_hours"] = _as_float(incoming[name], 0.0)
        activities_all.append(entry)
    activities_all.sort(key=lambda item: (-item["count"], item["activity"]))
    total_activities = len(activities_all)
    activities_out = activities_all[:cap_activities]

    # ---- edges
    raw_edges = dfg.get("edges") if isinstance(dfg.get("edges"), list) else None
    if raw_edges is None:
        if isinstance(analysis.get("edges"), list):
            raw_edges = analysis.get("edges")
        elif isinstance(analysis.get("bottlenecks"), list):
            raw_edges = analysis.get("bottlenecks")
        else:
            raw_edges = []
    edges_all = []
    for edge in raw_edges:
        if not isinstance(edge, dict):
            continue
        if edge.get("source") is None or edge.get("target") is None:
            continue
        edges_all.append({
            "source": str(edge["source"]),
            "target": str(edge["target"]),
            "count": _as_int(edge.get("count", 0), 0),
            "avg_hours": _as_float(edge.get("avg_hours", 0.0), 0.0),
            "max_hours": _as_float(edge.get("max_hours", 0.0), 0.0),
        })
    edges_all.sort(
        key=lambda item: (-item["count"], -item["avg_hours"], item["source"], item["target"])
    )
    total_edges = len(edges_all)
    edges_out = edges_all[:cap_edges]

    # ---- variants
    total_cases_for_share = summary_out["cases"] or 1
    variants_all = []
    for index, variant in enumerate(raw_variants):
        if not isinstance(variant, dict):
            continue
        raw_activities = variant.get("activities")
        activities = [
            str(activity) for activity in raw_activities
            if activity is not None
        ] if isinstance(raw_activities, (list, tuple)) else []
        count = _as_int(variant.get("count", 0), 0)
        share = variant.get("share_pct") if "share_pct" in variant else variant.get("share")
        if not _is_number(share):
            share = round(count / total_cases_for_share * 100.0, 1)
        else:
            share = _as_float(share, 0.0)
        variants_all.append({
            "variant_index": index,
            "activities": activities[:cap_variant_steps],
            "count": count,
            "share_pct": share,
        })
    total_variants = len(variants_all)
    variants_out = variants_all[:cap_variants]

    # ---- attributes catalog
    attributes_eligible = []
    for col in attribute_order:
        if col == "source_row" or is_system_column(col):
            continue
        info = classification.get(col) or _classify(col)
        if info["sensitive"]:
            continue
        if col in case_attrs:
            col_level = "case"
        elif col in event_attrs:
            col_level = "event"
        else:
            col_level = "case"
        attributes_eligible.append({"name": col, "level": col_level})
    total_attributes = len(attributes_eligible)
    attributes_out = attributes_eligible[:cap_attributes]

    # ---- facts
    indexed_facts = [
        (index, fact) for index, fact in enumerate(facts) if isinstance(fact, dict)
    ]
    indexed_facts.sort(
        key=lambda item: (-_as_float(item[1].get("score", 0.0), 0.0), item[0])
    )
    total_facts = len(indexed_facts)
    facts_out = []
    for _, fact in indexed_facts[:cap_facts]:
        ftype = "" if fact.get("type") is None else str(fact.get("type"))
        refs_in = fact.get("refs") if isinstance(fact.get("refs"), dict) else {}
        metrics_in = fact.get("metrics") if isinstance(fact.get("metrics"), dict) else {}
        refs_out, metrics_out = _scrub_fact(
            ftype, refs_in, metrics_in,
            level=level, categories=categories, alias_map=alias_map,
        )
        facts_out.append({
            "id": "" if fact.get("id") is None else str(fact.get("id")),
            "type": ftype,
            "refs": refs_out,
            "metrics": metrics_out,
            "sample_size": _as_int(fact.get("sample_size", 0), 0),
            "score": _as_float(fact.get("score", 0.0), 0.0),
        })

    def _trunc(sent: int, total: int) -> dict:
        sent_i, total_i = int(sent), int(total)
        return {"sent": sent_i, "total": total_i, "truncated": sent_i < total_i}

    meta = {
        "sharing_level": level,
        "sharing_label": SHARING_LABELS[level],
        "truncated": {
            "activities": _trunc(len(activities_out), total_activities),
            "edges": _trunc(len(edges_out), total_edges),
            "variants": _trunc(len(variants_out), total_variants),
            "attributes": _trunc(len(attributes_out), total_attributes),
            "facts": _trunc(len(facts_out), total_facts),
            "categories": _trunc(cat_sent_values, cat_total_values),
            "sample_columns": _trunc(len(sample_columns_included), sample_cols_total_valid),
            "sample_rows": _trunc(len(sample_rows_out), sample_rows_total_available),
        },
        "blocked_columns": blocked_columns,
        "category_columns_included": category_columns_included,
        "sample_columns_included": sample_columns_included,
    }

    payload = {
        "meta": meta,
        "summary": summary_out,
        "activities": activities_out,
        "edges": edges_out,
        "variants": variants_out,
        "attributes": attributes_out,
        "facts": facts_out,
    }
    if level >= 2:
        payload["categories"] = categories
    if level >= 3:
        payload["sample_rows"] = sample_rows_out
    return payload


def payload_size_bytes(payload: dict) -> int:
    """UTF-8 byte length of the compact JSON representation."""
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
