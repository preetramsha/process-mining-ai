"""Strict validation and sanitization for AI-generated analysis plans.

Standard library only. The validator never trusts model output: it parses a
single JSON object, removes HTML markup, rejects digits in human-readable
text, drops unknown/ineligible/duplicate chart and fact references, clamps
diagram settings to the real data range, and returns either a clean plan or
a list of readable errors for a retry.
"""

from __future__ import annotations

import importlib
import json
import math
import numbers
import re
import unicodedata

# Fallback chart catalog (kept local so this module can be imported before
# ai.plan exists; the live catalog is looked up lazily during validation).
FALLBACK_CHART_IDS = (
    "activity_frequency",
    "case_duration",
    "bottleneck",
    "incoming_wait",
    "case_starts",
    "duration_vs_events",
    "duration_by_path",
)
CHART_IDS = FALLBACK_CHART_IDS

SIZES = ("full", "half", "third")
SEVERITIES = ("info", "warn", "critical")

MAX_CHARTS = 7
MAX_HIDDEN_CHARTS = 10
MAX_HIGHLIGHTS = 6
MAX_QUESTIONS = 4
MAX_CAVEATS = 4
MAX_FOCUS_REFS = 20

HEADLINE_MAX = 120
SUMMARY_MAX = 600
CHART_REASON_MAX = 200
HIDDEN_REASON_MAX = 200
HIGHLIGHT_TITLE_MAX = 120
HIGHLIGHT_EXPLANATION_MAX = 400
HIGHLIGHT_NEXT_STEP_MAX = 240
QUESTION_MAX = 200
CAVEAT_MAX = 300
DEFAULT_MAX_FREQUENCY = 1_000_000

_FENCE_RE = re.compile(
    r"```(?:json)?[ \t]*\r?\n?(.*?)\r?\n?[ \t]*```",
    re.DOTALL | re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]*>")
_WS_RE = re.compile(r"\s+")
_DIGIT_RE = re.compile(r"\d")


# ------------------------------------------------------------------- text

def text_has_digits(text) -> bool:
    """True if ``text`` contains any decimal digit (ASCII or Unicode)."""
    if text is None:
        return False
    return bool(_DIGIT_RE.search(text if isinstance(text, str) else str(text)))


def sanitize_text(value, max_len=600) -> str:
    """Coerce to text, strip HTML tags/control chars, collapse whitespace.

    The cleaned string is truncated to ``max_len`` characters (``None``
    disables truncation). Markup removal is silent; callers validate the
    cleaned text for emptiness/digits/length as needed.
    """
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    # Strip HTML-like tags; repeat a few times for nested fragments.
    previous = None
    for _ in range(3):
        if text == previous:
            break
        previous = text
        text = _HTML_TAG_RE.sub("", text)
    # Control characters (including newlines/tabs) become whitespace.
    text = "".join(
        " " if unicodedata.category(ch).startswith("C") else ch for ch in text
    )
    text = _WS_RE.sub(" ", text).strip()
    if max_len is not None:
        try:
            limit = int(max_len)
        except (TypeError, ValueError, OverflowError):
            limit = 600
        if limit < 0:
            limit = 0
        if len(text) > limit:
            text = text[:limit].rstrip()
    return text


def clean_text(value, max_len=600) -> str:
    """Alias for :func:`sanitize_text`."""
    return sanitize_text(value, max_len)


# ------------------------------------------------------------------- JSON

def extract_json(text):
    """Parse a model response into ``(dict, None)`` or ``(None, error)``.

    Accepts a raw JSON object or one wrapped entirely in a ```json ... ``` /
    ``` ... ``` code fence. Prose around the JSON is rejected, as is valid
    JSON that is not an object.
    """
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError:
            return None, "Response is not valid UTF-8 text: expected a JSON object"
    if not isinstance(text, str):
        return None, "Response must be a string containing a JSON object"
    stripped = text.strip()
    if not stripped:
        return None, "Empty response: expected a JSON object"

    candidate = stripped
    fence = _FENCE_RE.fullmatch(stripped)
    if fence:
        candidate = fence.group(1).strip()
    elif "```" in stripped:
        return None, (
            "JSON code fence must contain only a single JSON object "
            "with no surrounding prose"
        )
    if not candidate:
        return None, "Empty JSON code fence: expected a JSON object"

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        detail = f"{exc.msg} (line {exc.lineno}, column {exc.colno})"
        first = candidate.lstrip()[:1]
        if first and first != "{":
            return None, f"Response is not a JSON object: {detail}"
        return None, f"Invalid JSON: {detail}"
    if not isinstance(parsed, dict):
        return None, "Plan JSON must be a JSON object"
    return parsed, None


# -------------------------------------------------------------- chart catalog

def _load_chart_catalog():
    """Return (catalog_ids, eligibility_fn) using ai.plan when importable."""
    catalog_ids = list(FALLBACK_CHART_IDS)
    eligibility = None
    try:
        plan_mod = importlib.import_module("ai.plan")
    except Exception:  # noqa: BLE001 - optional module, fallback catalog
        plan_mod = None
    if plan_mod is None:
        return list(dict.fromkeys(catalog_ids)), None

    raw_ids = getattr(plan_mod, "CHART_IDS", None)
    if raw_ids is None:
        catalog = getattr(plan_mod, "CHART_CATALOG", None)
        if isinstance(catalog, dict):
            raw_ids = list(catalog.keys())
        elif isinstance(catalog, (list, tuple)):
            raw_ids = [
                entry.get("id") if isinstance(entry, dict) else entry
                for entry in catalog
            ]
    if raw_ids:
        ids = [str(cid) for cid in raw_ids if cid]
        if ids:
            catalog_ids = ids

    for name in ("chart_eligibility", "eligible_charts"):
        fn = getattr(plan_mod, name, None)
        if callable(fn):
            eligibility = fn
            break
    return list(dict.fromkeys(catalog_ids)), eligibility


def _normalize_eligibility(result, catalog_ids):
    """Normalize eligibility return shapes to a set, or None if unknown."""
    known = set(catalog_ids)
    if result is None:
        return set(known)
    if isinstance(result, bool):
        return set(known) if result else set()
    if isinstance(result, dict):
        if not any(cid in result for cid in known):
            for key in ("eligible", "eligible_ids", "eligible_charts", "charts"):
                if key in result:
                    nested = _normalize_eligibility(result[key], catalog_ids)
                    if nested is not None:
                        return nested
            return None  # unrecognized shape: fail open
        eligible = set()
        for cid in known:
            if cid not in result:
                continue
            value = result[cid]
            if isinstance(value, bool):
                if value:
                    eligible.add(cid)
            elif isinstance(value, dict):
                flag = None
                for key in ("eligible", "ok", "available", "enabled"):
                    if key in value:
                        flag = value[key]
                        break
                if flag is None:
                    if not value.get("reason"):
                        eligible.add(cid)
                elif isinstance(flag, bool) and flag:
                    eligible.add(cid)
            elif value is None:
                eligible.add(cid)
            elif isinstance(value, str):
                lowered = value.strip().lower()
                if lowered in {"", "eligible", "ok", "available", "yes", "true"}:
                    eligible.add(cid)
            elif isinstance(value, (list, tuple, set)):
                if len(value) == 0:
                    eligible.add(cid)
        return eligible
    if isinstance(result, (list, tuple, set, frozenset)):
        eligible = set()
        for item in result:
            if isinstance(item, str):
                eligible.add(item.strip())
            elif isinstance(item, dict):
                cid = item.get("id", item.get("chart_id"))
                if not isinstance(cid, str):
                    continue
                flag = item.get("eligible", item.get("ok", True))
                if isinstance(flag, bool) and flag:
                    eligible.add(cid.strip())
        return eligible & known
    return None


def _eligible_chart_ids(eligibility, analysis, catalog_ids):
    known = set(catalog_ids)
    if eligibility is None or analysis is None:
        return set(known)
    try:
        result = eligibility(analysis)
    except Exception:  # noqa: BLE001 - eligibility failure = allow known ids
        return set(known)
    normalized = _normalize_eligibility(result, catalog_ids)
    if normalized is None:
        return set(known)
    return normalized & known


def _max_edge_count(analysis) -> int:
    if not isinstance(analysis, dict):
        return 1
    dfg = analysis.get("dfg")
    edges = dfg.get("edges") if isinstance(dfg, dict) else None
    if not isinstance(edges, list):
        edges = analysis.get("edges") if isinstance(analysis.get("edges"), list) else []
    max_count = 0
    for edge in edges:
        if isinstance(edge, dict) and _is_numeric(edge.get("count")):
            try:
                max_count = max(max_count, int(edge["count"]))
            except (TypeError, ValueError, OverflowError):
                pass
    return max(1, max_count)


def _diagram_ref_sets(analysis):
    if not isinstance(analysis, dict):
        return set(), set()
    dfg = analysis.get("dfg") if isinstance(analysis.get("dfg"), dict) else {}
    raw_nodes = dfg.get("nodes") if isinstance(dfg.get("nodes"), list) else []
    node_set = {str(node) for node in raw_nodes if node is not None}
    if not node_set and isinstance(dfg.get("node_frequency"), dict):
        node_set = {str(key) for key in dfg["node_frequency"].keys()}
    edge_set = set()
    raw_edges = dfg.get("edges") if isinstance(dfg.get("edges"), list) else []
    for edge in raw_edges:
        if (
            isinstance(edge, dict)
            and edge.get("source") is not None
            and edge.get("target") is not None
        ):
            edge_set.add((str(edge["source"]), str(edge["target"])))
    return node_set, edge_set


def _valid_focus_ref(ref, analysis_provided: bool, node_set: set, edge_set: set):
    if not isinstance(ref, str):
        return None
    text = ref.strip()
    if not text:
        return None
    if text.startswith("node:"):
        activity = text[len("node:"):]
        if not activity:
            return None
        if analysis_provided and activity not in node_set:
            return None
        return text
    if text.startswith("edge:"):
        body = text[len("edge:"):]
        if " -> " not in body:
            return None
        source, target = body.split(" -> ", 1)
        if not source or not target:
            return None
        if analysis_provided and (source, target) not in edge_set:
            return None
        return text
    return None


# --------------------------------------------------------------- validation

def _is_numeric(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, numbers.Real):
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False
    return False


def _validate_text_field(value, field: str, max_len: int, errors: list):
    if value is None:
        errors.append(f"{field} is required and must be a string")
        return None
    if not isinstance(value, str):
        errors.append(f"{field} must be a string")
        return None
    cleaned = sanitize_text(value, None)
    if not cleaned:
        errors.append(f"{field} must not be empty")
        return None
    ok = True
    if text_has_digits(cleaned):
        errors.append(f"{field} must not contain digits")
        ok = False
    if len(cleaned) > max_len:
        errors.append(f"{field} must be at most {max_len} characters")
        ok = False
    return cleaned if ok else None


def _validate_text_list(raw_value, field: str, max_len: int, max_items: int, errors: list):
    if not isinstance(raw_value, list):
        errors.append(f"{field} must be a list")
        return []
    out: list[str] = []
    for index, item in enumerate(raw_value):
        if len(out) >= max_items:
            break
        if not isinstance(item, str):
            errors.append(f"{field}[{index}] must be a string")
            continue
        cleaned = sanitize_text(item, None)
        if not cleaned:
            continue  # empty entries are dropped silently
        ok = True
        if text_has_digits(cleaned):
            errors.append(f"{field}[{index}] must not contain digits")
            ok = False
        if len(cleaned) > max_len:
            errors.append(f"{field}[{index}] must be at most {max_len} characters")
            ok = False
        if ok:
            out.append(cleaned)
    return out


def validate_plan(raw, *, analysis=None, facts=None):
    """Validate and sanitize an AI plan.

    Returns ``(plan, [])`` on success or ``(None, errors)`` when the model
    output must be retried. Unknown/ineligible/duplicate chart ids and
    unknown/duplicate fact ids are dropped rather than treated as errors.
    """
    errors: list[str] = []

    if isinstance(raw, str):
        data, parse_error = extract_json(raw)
        if parse_error is not None or data is None:
            parse_error = parse_error or "plan could not be parsed"
            if parse_error.startswith("Invalid JSON"):
                return None, [parse_error]
            return None, [f"Invalid JSON: {parse_error}"]
    elif isinstance(raw, dict):
        data = raw
    else:
        return None, ["Invalid JSON: plan must be a JSON object"]

    # ---- version
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        errors.append("version must be the integer 1")

    # ---- headline / summary
    headline = _validate_text_field(data.get("headline"), "headline", HEADLINE_MAX, errors)
    summary = _validate_text_field(data.get("summary"), "summary", SUMMARY_MAX, errors)

    # ---- charts
    catalog_ids, eligibility = _load_chart_catalog()
    known_ids = set(catalog_ids)
    analysis_provided = isinstance(analysis, dict)
    eligible_ids = (
        _eligible_chart_ids(eligibility, analysis, catalog_ids)
        if analysis is not None else set(known_ids)
    )

    charts_raw = data.get("charts")
    if not isinstance(charts_raw, list):
        errors.append("charts must be a list")
        charts_raw = []
    candidate_charts = []
    seen_chart_ids = set()
    for index, item in enumerate(charts_raw):
        if not isinstance(item, dict):
            errors.append(f"charts[{index}] must be an object")
            continue
        chart_id = item.get("id")
        if not isinstance(chart_id, str) or not chart_id.strip():
            errors.append(f"charts[{index}].id must be a non-empty string")
            continue
        chart_id = chart_id.strip()
        if chart_id not in known_ids:
            continue  # unknown chart ids are silently dropped
        if analysis is not None and chart_id not in eligible_ids:
            continue  # ineligible charts are silently dropped
        if chart_id in seen_chart_ids:
            continue  # duplicate chart ids keep the first occurrence
        seen_chart_ids.add(chart_id)

        rank = item.get("rank")
        if not _is_numeric(rank):
            errors.append(f"charts[{index}].rank must be a number")
            rank_value = None
        else:
            rank_value = rank
        size = item.get("size")
        if not isinstance(size, str) or size not in SIZES:
            errors.append(f"charts[{index}].size must be one of full, half, third")
        reason = _validate_text_field(
            item.get("reason"), f"charts[{index}].reason", CHART_REASON_MAX, errors
        )
        if rank_value is None or size not in SIZES or reason is None:
            continue
        candidate_charts.append({
            "id": chart_id,
            "rank": rank_value,
            "size": size,
            "reason": reason,
            "_index": index,
        })
    candidate_charts.sort(key=lambda chart: (chart["rank"], chart["_index"]))
    charts_out = [
        {
            "id": chart["id"],
            "rank": chart["rank"],
            "size": chart["size"],
            "reason": chart["reason"],
        }
        for chart in candidate_charts[:MAX_CHARTS]
    ]
    included_chart_ids = {chart["id"] for chart in charts_out}

    # ---- hidden_charts
    hidden_raw = data.get("hidden_charts", [])
    if not isinstance(hidden_raw, list):
        errors.append("hidden_charts must be a list")
        hidden_raw = []
    hidden_out = []
    seen_hidden = set()
    for index, item in enumerate(hidden_raw):
        if len(hidden_out) >= MAX_HIDDEN_CHARTS:
            break
        if not isinstance(item, dict):
            errors.append(f"hidden_charts[{index}] must be an object")
            continue
        chart_id = item.get("id")
        if not isinstance(chart_id, str) or not chart_id.strip():
            errors.append(f"hidden_charts[{index}].id must be a non-empty string")
            continue
        chart_id = chart_id.strip()
        if chart_id not in known_ids:
            continue  # unknown chart ids are silently dropped
        if chart_id in included_chart_ids or chart_id in seen_hidden:
            continue
        reason = _validate_text_field(
            item.get("reason"),
            f"hidden_charts[{index}].reason",
            HIDDEN_REASON_MAX,
            errors,
        )
        if reason is None:
            continue
        seen_hidden.add(chart_id)
        hidden_out.append({"id": chart_id, "reason": reason})

    # ---- highlights
    known_fact_ids = None
    if facts is not None:
        known_fact_ids = set()
        try:
            for fact in facts:
                if isinstance(fact, dict) and fact.get("id") is not None:
                    known_fact_ids.add(str(fact["id"]))
                elif isinstance(fact, str):
                    known_fact_ids.add(fact)
        except TypeError:
            known_fact_ids = set()

    highlights_raw = data.get("highlights", [])
    if not isinstance(highlights_raw, list):
        errors.append("highlights must be a list")
        highlights_raw = []
    highlights_out = []
    seen_fact_ids = set()
    for index, item in enumerate(highlights_raw):
        if not isinstance(item, dict):
            errors.append(f"highlights[{index}] must be an object")
            continue
        fact_id = item.get("fact_id")
        if not isinstance(fact_id, str) or not fact_id.strip():
            errors.append(f"highlights[{index}].fact_id must be a non-empty string")
            continue
        fact_id = fact_id.strip()
        if known_fact_ids is not None and fact_id not in known_fact_ids:
            continue  # unknown fact ids are silently dropped
        if fact_id in seen_fact_ids:
            continue  # duplicate fact ids keep the first occurrence
        if len(highlights_out) >= MAX_HIGHLIGHTS:
            break  # extras beyond six are dropped, not errors

        severity = item.get("severity")
        if not isinstance(severity, str) or severity not in SEVERITIES:
            errors.append(
                f"highlights[{index}].severity must be one of info, warn, critical"
            )
        title = _validate_text_field(
            item.get("title"), f"highlights[{index}].title", HIGHLIGHT_TITLE_MAX, errors
        )
        explanation = _validate_text_field(
            item.get("explanation"),
            f"highlights[{index}].explanation",
            HIGHLIGHT_EXPLANATION_MAX,
            errors,
        )
        next_step = _validate_text_field(
            item.get("next_step"),
            f"highlights[{index}].next_step",
            HIGHLIGHT_NEXT_STEP_MAX,
            errors,
        )
        if (
            not isinstance(severity, str)
            or severity not in SEVERITIES
            or title is None
            or explanation is None
            or next_step is None
        ):
            continue
        seen_fact_ids.add(fact_id)
        highlights_out.append({
            "fact_id": fact_id,
            "severity": severity,
            "title": title,
            "explanation": explanation,
            "next_step": next_step,
        })

    # ---- diagram
    diagram_raw = data.get("diagram")
    diagram_out = {
        "performance": False,
        "frequency_labels": False,
        "hide_infrequent": False,
        "min_frequency": 1,
        "focus_refs": [],
    }
    if not isinstance(diagram_raw, dict):
        errors.append("diagram must be an object")
    else:
        for flag in ("performance", "frequency_labels", "hide_infrequent"):
            if flag not in diagram_raw:
                errors.append(f"diagram.{flag} is required and must be a boolean")
            elif not isinstance(diagram_raw[flag], bool):
                errors.append(f"diagram.{flag} must be a boolean")
            else:
                diagram_out[flag] = diagram_raw[flag]

        min_frequency = diagram_raw.get("min_frequency")
        if "min_frequency" not in diagram_raw:
            errors.append("diagram.min_frequency is required and must be a number")
        elif not _is_numeric(min_frequency):
            errors.append("diagram.min_frequency must be a number")
        else:
            if analysis_provided:
                upper = _max_edge_count(analysis)
            else:
                upper = DEFAULT_MAX_FREQUENCY
            try:
                value = int(round(float(min_frequency)))
            except (TypeError, ValueError, OverflowError):
                value = 1
            diagram_out["min_frequency"] = max(1, min(value, upper))

        refs_raw = diagram_raw.get("focus_refs", [])
        if not isinstance(refs_raw, list):
            errors.append("diagram.focus_refs must be a list")
            refs_raw = []
        node_set, edge_set = (
            _diagram_ref_sets(analysis) if analysis_provided else (set(), set())
        )
        refs_out: list[str] = []
        seen_refs = set()
        for ref in refs_raw:
            if len(refs_out) >= MAX_FOCUS_REFS:
                break
            valid = _valid_focus_ref(ref, analysis_provided, node_set, edge_set)
            if valid is None or valid in seen_refs:
                continue
            seen_refs.add(valid)
            refs_out.append(valid)
        diagram_out["focus_refs"] = refs_out

    # ---- questions / caveats
    questions_out = _validate_text_list(
        data.get("questions", []), "questions", QUESTION_MAX, MAX_QUESTIONS, errors
    )
    caveats_out = _validate_text_list(
        data.get("caveats", []), "caveats", CAVEAT_MAX, MAX_CAVEATS, errors
    )

    if errors:
        return None, errors
    plan = {
        "version": 1,
        "headline": headline,
        "summary": summary,
        "charts": charts_out,
        "hidden_charts": hidden_out,
        "highlights": highlights_out,
        "diagram": diagram_out,
        "questions": questions_out,
        "caveats": caveats_out,
    }
    return plan, []
