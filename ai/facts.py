"""Deterministic, privacy-safe process-mining facts.

Facts are computed locally from the event-level DataFrame and are the only
structured evidence the rule-based planner (and, after redaction, an AI model)
sees.  They contain no prose in ``metrics`` (numeric values only, except the
nested ``by_group`` mapping on segment facts) and never include resource
names: activity names, edge references, variant activities, attribute names
and local case ids are allowed.

Every fact has the exact shape::

    {
        "id": str,          # readable prefix + 10 hex chars of sha1(key)
        "type": str,
        "refs": dict,       # structured references for UI / highlighting
        "metrics": dict,    # numeric metrics only
        "sample_size": int, # events/cases behind the fact
        "score": float,     # deterministic 0..1 importance score
    }

Waiting times are ``(next timestamp - timestamp)`` in hours between
consecutive events inside each case.  Percentiles (median, p90, ...) use
linear interpolation (``numpy.percentile(..., method="linear")``).  Durations
and rates are rounded to six decimal places.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd

# ------------------------------------------------------------------ constants

REQUIRED_COLUMNS = ("case_id", "activity", "timestamp")
COLUMN_ALIASES = {
    "case_id": ("case_id", "case:concept:name"),
    "activity": ("activity", "concept:name"),
    "timestamp": ("timestamp", "time:timestamp"),
}
SOURCE_ROW_COLUMN = "source_row"

MAX_WAIT_EDGES = 60
MAX_VARIANTS = 20
MAX_TAIL_VARIANT_INDICES = 50
MAX_SLOW_VARIANTS = 10
MAX_REWORK_NODES = 10
MAX_REWORK_LOOPS = 20
MAX_CASE_IDS = 50
MAX_SEGMENT_ATTRIBUTES = 12
MIN_SEGMENT_GROUP_SIZE = 5
SEGMENT_MIN_CASE_FRACTION = 0.02
SEGMENT_CASE_LEVEL_THRESHOLD = 0.98
MAX_VOLUME_DATES = 30
VOLUME_MIN_DISTINCT_DAYS = 7
VOLUME_MIN_SPAN_DAYS = 13

# Tokens treated as blank/missing in attribute values (aligned with ingestion).
MISSING_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-", "nil", "<na>"}


# ---------------------------------------------------------------- small utils


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _fact_id(prefix: str, key_obj: Any) -> str:
    """Deterministic readable id: prefix + 10 hex chars of sha1(key)."""
    digest = hashlib.sha1(_canonical_json(key_obj).encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def facts_digest(facts: list[dict]) -> str:
    """SHA-256 hex digest of the canonical JSON serialization of facts."""
    return hashlib.sha256(_canonical_json(facts).encode("utf-8")).hexdigest()


def fact_map(facts: list[dict]) -> dict[str, dict]:
    """Index facts by their id (malformed entries are ignored)."""
    return {
        f["id"]: f
        for f in (facts or [])
        if isinstance(f, dict) and isinstance(f.get("id"), str)
    }


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip().lower() in MISSING_TOKENS


def _missing_mask(series: pd.Series) -> pd.Series:
    try:
        lowered = series.astype(str).str.strip().str.lower()
        return series.isna().fillna(False) | lowered.isin(MISSING_TOKENS)
    except (TypeError, ValueError, AttributeError):
        return series.map(_is_missing)


def _clean_attr(value: Any) -> str:
    if _is_missing(value):
        return ""
    return str(value).strip()


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value)


def _round(value: Any, nd: int = 6) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(x):
        return 0.0
    x = round(x, nd)
    return 0.0 if x == 0 else float(x)


def _clamp01(value: Any) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(x):
        return 0.0
    return _round(min(1.0, max(0.0, x)))


def _percentile(values: list[float], q: float) -> float:
    """Percentile via linear interpolation; returns 0 for empty input."""
    if not values:
        return 0.0
    arr = np.asarray(values, dtype=float)
    if arr.size == 1:
        return float(arr[0])
    return float(np.percentile(arr, q, method="linear"))


def _sanitize_metric_value(value: Any) -> Any:
    """Keep metrics strictly numeric (nested dicts only for segment groups)."""
    if isinstance(value, dict):
        return {str(k): _sanitize_metric_value(v) for k, v in value.items()}
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    try:
        x = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(x):
        return 0.0
    x = round(x, 6)
    return 0.0 if x == 0 else float(x)


def _make_fact(
    fact_type: str,
    key_obj: Any,
    refs: dict,
    metrics: dict,
    sample_size: int,
    score: float,
    prefix: str | None = None,
) -> dict:
    return {
        "id": _fact_id(prefix or fact_type, key_obj),
        "type": fact_type,
        "refs": refs,
        "metrics": _sanitize_metric_value(metrics),
        "sample_size": int(max(0, int(sample_size))),
        "score": _clamp01(score),
    }


def _quality_int(quality: dict, key: str, default: int = 0) -> int:
    raw = quality.get(key, default) if isinstance(quality, dict) else default
    if isinstance(raw, bool):
        return int(raw)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return default


def _resolve_resource_column(
    columns: list[str], resource_column: str | None
) -> str | None:
    required = set(REQUIRED_COLUMNS)
    available = [c for c in columns if c not in required]
    if resource_column is not None:
        target = str(resource_column).strip().lower()
        for col in available:
            if col.lower() == target:
                return col
        return None
    for wanted in ("org:resource", "resource"):
        for col in available:
            if col.lower() == wanted:
                return col
    return None


# ------------------------------------------------------------------ main API


def compute_facts(
    df: pd.DataFrame,
    *,
    quality: dict | None = None,
    resource_column: str | None = None,
) -> list[dict]:
    """Compute deterministic facts from an event-level DataFrame.

    Never mutates ``df``.  Accepts legacy column names
    (``case_id``/``activity``/``timestamp``) or XES canonical names
    (``case:concept:name``/``concept:name``/``time:timestamp``).  The frame is
    stable-sorted by case and timestamp, mirroring ``api.analyze``.
    """
    if df is None or len(df) == 0:
        return []

    work = df.copy()
    work.columns = [str(c).strip() for c in work.columns]

    rename: dict[str, str] = {}
    for canonical, names in COLUMN_ALIASES.items():
        found = next((n for n in names if n in work.columns), None)
        if found:
            rename[found] = canonical
    work = work.rename(columns=rename)
    work = work.loc[:, ~work.columns.duplicated()]

    required = set(REQUIRED_COLUMNS)
    if not required.issubset(work.columns):
        raise ValueError(
            "Event log must contain case, activity and timestamp columns "
            f"(got {sorted(work.columns)})"
        )

    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="raise", dayfirst=True)
    work = work.sort_values(["case_id", "timestamp"], kind="mergesort").reset_index(drop=True)

    extra_columns = [
        c for c in work.columns if c not in required and c != SOURCE_ROW_COLUMN
    ]
    resource_col = _resolve_resource_column(list(work.columns), resource_column)

    # ---------------------------------------------------------- case records
    cases: list[dict[str, Any]] = []
    resource_counts: Counter[str] = Counter()
    for raw_case_id, group in work.groupby("case_id", sort=True):
        cid = _as_text(raw_case_id)
        acts = [_as_text(a) for a in group["activity"].tolist()]
        stamps = group["timestamp"].tolist()
        if len(stamps) >= 2:
            duration = (stamps[-1] - stamps[0]).total_seconds() / 3600.0
        else:
            duration = 0.0

        first_values: dict[str, str] = {}
        distinct_counts: dict[str, int] = {}
        for col in extra_columns:
            first = ""
            distinct: set[str] = set()
            for value in group[col].tolist():
                cleaned = _clean_attr(value)
                if not cleaned:
                    continue
                if not first:
                    first = cleaned
                distinct.add(cleaned)
            first_values[col] = first
            distinct_counts[col] = len(distinct)

        resources: list[str] = []
        if resource_col is not None:
            resources = [_clean_attr(v) for v in group[resource_col].tolist()]
            for res in resources:
                if res:
                    resource_counts[res] += 1

        cases.append(
            {
                "case_id": cid,
                "activities": acts,
                "timestamps": stamps,
                "duration": float(duration),
                "first_values": first_values,
                "distinct_counts": distinct_counts,
                "resources": resources,
                "seq": tuple(acts),
            }
        )

    total_cases = len(cases)
    total_events = len(work)
    durations = [c["duration"] for c in cases]
    avg_case_hours = sum(durations) / total_cases if total_cases else 0.0

    facts: list[dict] = []

    # -------------------------------------------------------------- variants
    variant_map: dict[tuple, list[int]] = {}
    for idx, case in enumerate(cases):
        variant_map.setdefault(case["seq"], []).append(idx)
    # Matches api.analyze ordering: count desc, then first (sorted) case id.
    variants: list[tuple[tuple, list[int]]] = sorted(
        variant_map.items(),
        key=lambda kv: (-len(kv[1]), cases[kv[1][0]]["case_id"]),
    )
    case_variant_index: dict[int, int] = {}
    for v_idx, (_seq, idxs) in enumerate(variants):
        for case_idx in idxs:
            case_variant_index[case_idx] = v_idx

    # --------------------------------------------------------------- waiting
    edge_waits: dict[tuple[str, str], list[float]] = defaultdict(list)
    for case in cases:
        acts = case["activities"]
        stamps = case["timestamps"]
        for i in range(len(acts) - 1):
            wait_h = (stamps[i + 1] - stamps[i]).total_seconds() / 3600.0
            edge_waits[(acts[i], acts[i + 1])].append(wait_h)

    total_wait_all = sum(sum(ws) for ws in edge_waits.values())
    edge_records: list[dict[str, Any]] = []
    for (source, target), waits in edge_waits.items():
        count = len(waits)
        total_raw = float(sum(waits))
        avg_raw = total_raw / count if count else 0.0
        edge_records.append(
            {
                "source": source,
                "target": target,
                "count": count,
                "total_raw": total_raw,
                "avg_raw": avg_raw,
                "max_raw": float(max(waits)) if waits else 0.0,
                "median_raw": _percentile(waits, 50),
                "p90_raw": _percentile(waits, 90),
            }
        )

    edges_with_wait = sum(1 for rec in edge_records if rec["total_raw"] > 0)
    facts.append(
        _make_fact(
            "wait_overview",
            {},
            {},
            {
                "edge_count": len(edge_records),
                "total_wait_hours": _round(total_wait_all),
                "max_avg_hours": _round(
                    max((r["avg_raw"] for r in edge_records), default=0.0)
                ),
                "max_total_wait_hours": _round(
                    max((r["total_raw"] for r in edge_records), default=0.0)
                ),
                "edges_with_wait": edges_with_wait,
            },
            total_events,
            0.05 if edge_records else 0.0,
        )
    )

    edge_records_sorted = sorted(
        edge_records,
        key=lambda r: (-r["total_raw"], -r["count"], r["source"], r["target"]),
    )
    for rec in edge_records_sorted[:MAX_WAIT_EDGES]:
        share = rec["total_raw"] / total_wait_all if total_wait_all > 0 else 0.0
        pct_of_avg_case = (
            rec["avg_raw"] / avg_case_hours if avg_case_hours > 0 else 0.0
        )
        score = 0.15 + 0.45 * share + 0.35 * min(pct_of_avg_case, 1.0)
        facts.append(
            _make_fact(
                "wait_edge",
                {"source": rec["source"], "target": rec["target"]},
                {
                    "edge": {"source": rec["source"], "target": rec["target"]},
                    "nodes": [rec["source"], rec["target"]],
                },
                {
                    "count": rec["count"],
                    "avg_hours": _round(rec["avg_raw"]),
                    "median_hours": _round(rec["median_raw"]),
                    "p90_hours": _round(rec["p90_raw"]),
                    "max_hours": _round(rec["max_raw"]),
                    "total_wait_hours": _round(rec["total_raw"]),
                    "share_of_total_wait": _round(share),
                    "pct_of_avg_case": _round(pct_of_avg_case),
                },
                rec["count"],
                score,
            )
        )

    # ------------------------------------------------------ variant facts
    def variant_metrics(idxs: list[int]) -> dict[str, Any]:
        ds = [cases[i]["duration"] for i in idxs]
        count = len(ds)
        avg = sum(ds) / count if count else 0.0
        return {
            "count": count,
            "share_pct": _round(count / total_cases * 100) if total_cases else 0.0,
            "avg_hours": _round(avg),
            "median_hours": _round(_percentile(ds, 50)),
            "p90_hours": _round(_percentile(ds, 90)),
        }, avg

    if variants:
        main_seq, main_idxs = variants[0]
        main_metrics, main_avg_raw = variant_metrics(main_idxs)
        main_share = main_metrics["count"] / total_cases if total_cases else 0.0
        facts.append(
            _make_fact(
                "variant_summary",
                {"index": 0},
                {"variant_index": 0, "activities": list(main_seq)},
                main_metrics,
                main_metrics["count"],
                0.15 + 0.35 * main_share,
            )
        )

        for v_idx, (seq, idxs) in enumerate(variants[:MAX_VARIANTS]):
            metrics, _avg = variant_metrics(idxs)
            share = metrics["count"] / total_cases if total_cases else 0.0
            facts.append(
                _make_fact(
                    "variant",
                    {"index": v_idx},
                    {"variant_index": v_idx, "activities": list(seq)},
                    metrics,
                    metrics["count"],
                    0.1 + 0.4 * share,
                )
            )

        if len(variants) > 1:
            tail_variants = variants[1:]
            tail_indices = list(range(1, len(variants)))
            tail_cases = sum(len(idxs) for _seq, idxs in tail_variants)
            single_case_variants = sum(1 for _s, idxs in tail_variants if len(idxs) == 1)
            tail_share = tail_cases / total_cases * 100 if total_cases else 0.0
            tail_count = len(tail_variants)
            score = (
                0.15
                + 0.5 * (tail_cases / total_cases if total_cases else 0.0)
                + 0.25 * (single_case_variants / tail_count if tail_count else 0.0)
            )
            facts.append(
                _make_fact(
                    "variant_tail",
                    {"after": 0},
                    {
                        "variant_indices": tail_indices[:MAX_TAIL_VARIANT_INDICES]
                    },
                    {
                        "variant_count": tail_count,
                        "case_count": tail_cases,
                        "share_pct": _round(tail_share),
                        "single_case_variants": single_case_variants,
                    },
                    tail_cases,
                    score,
                )
            )

        if main_avg_raw > 0:
            slow_candidates: list[dict[str, Any]] = []
            for v_idx, (seq, idxs) in enumerate(variants):
                if v_idx == 0 or not idxs:
                    continue
                metrics, avg_raw = variant_metrics(idxs)
                ratio = avg_raw / main_avg_raw
                if ratio > 1.5:
                    slow_candidates.append(
                        {
                            "index": v_idx,
                            "seq": list(seq),
                            "count": metrics["count"],
                            "share_pct": metrics["share_pct"],
                            "avg_raw": avg_raw,
                            "avg_hours": _round(avg_raw),
                            "ratio": ratio,
                        }
                    )
            slow_candidates.sort(
                key=lambda r: (-r["ratio"], -r["avg_raw"], r["index"])
            )
            for cand in slow_candidates[:MAX_SLOW_VARIANTS]:
                score = (
                    0.3
                    + 0.35 * min((cand["ratio"] - 1.5) / 2.5, 1.0)
                    + 0.25 * (cand["count"] / total_cases if total_cases else 0.0)
                )
                facts.append(
                    _make_fact(
                        "variant_slow",
                        {"index": cand["index"]},
                        {
                            "variant_index": cand["index"],
                            "activities": cand["seq"],
                        },
                        {
                            "avg_hours": cand["avg_hours"],
                            "main_avg_hours": _round(main_avg_raw),
                            "ratio": _round(cand["ratio"]),
                            "count": cand["count"],
                            "share_pct": cand["share_pct"],
                        },
                        cand["count"],
                        score,
                    )
                )

    # ---------------------------------------------------------------- rework
    repeat_case_count = 0
    extra_events_total = 0
    repeat_extra_by_activity: Counter[str] = Counter()
    self_counts: Counter[str] = Counter()
    self_cases: dict[str, set[int]] = defaultdict(set)
    loop_counts: Counter[tuple[str, str]] = Counter()
    loop_cases: dict[tuple[str, str], set[int]] = defaultdict(set)
    has_rework_list = [False] * total_cases

    for idx, case in enumerate(cases):
        acts = case["activities"]
        counts = Counter(acts)
        repeated = False
        for act, n in counts.items():
            if n > 1:
                repeated = True
                extra_events_total += n - 1
                repeat_extra_by_activity[act] += n - 1
        if repeated:
            repeat_case_count += 1
            has_rework_list[idx] = True
        for i in range(len(acts) - 1):
            if acts[i] == acts[i + 1]:
                act = acts[i]
                self_counts[act] += 1
                self_cases[act].add(idx)
        for i in range(len(acts) - 2):
            if acts[i] == acts[i + 2] and acts[i] != acts[i + 1]:
                a, b = acts[i], acts[i + 1]
                loop_counts[(a, b)] += 1
                loop_cases[(a, b)].add(idx)

    if repeat_case_count > 0:
        top_repeated = [
            act
            for act, _extra in sorted(
                repeat_extra_by_activity.items(), key=lambda kv: (-kv[1], kv[0])
            )[:MAX_REWORK_NODES]
        ]
        share_frac = repeat_case_count / total_cases if total_cases else 0.0
        score = (
            0.2
            + 0.5 * share_frac
            + 0.3 * min(extra_events_total / max(total_events, 1), 1.0)
        )
        facts.append(
            _make_fact(
                "rework_repeat",
                {},
                {"nodes": top_repeated},
                {
                    "case_count": repeat_case_count,
                    "share_pct": _round(share_frac * 100),
                    "extra_events": extra_events_total,
                    "total_cases": total_cases,
                },
                total_cases,
                score,
            )
        )

    for act, occurrences in sorted(
        self_counts.items(), key=lambda kv: (-kv[1], kv[0])
    ):
        case_count = len(self_cases[act])
        share_cases = case_count / total_cases * 100 if total_cases else 0.0
        score = (
            0.2
            + 0.4 * min(occurrences / max(total_events, 1), 1.0)
            + 0.3 * (case_count / total_cases if total_cases else 0.0)
        )
        facts.append(
            _make_fact(
                "rework_self_loop",
                {"activity": act},
                {
                    "nodes": [act],
                    "edges": [{"source": act, "target": act}],
                },
                {
                    "occurrences": occurrences,
                    "case_count": case_count,
                    "share_cases_pct": _round(share_cases),
                },
                occurrences,
                score,
            )
        )

    loop_items = sorted(
        loop_counts.items(),
        key=lambda kv: (
            -kv[1],
            -len(loop_cases[kv[0]]),
            kv[0][0],
            kv[0][1],
        ),
    )[:MAX_REWORK_LOOPS]
    for (a, b), occurrences in loop_items:
        case_count = len(loop_cases[(a, b)])
        share_cases = case_count / total_cases * 100 if total_cases else 0.0
        score = (
            0.2
            + 0.4 * min(occurrences / max(total_events, 1), 1.0)
            + 0.3 * (case_count / total_cases if total_cases else 0.0)
        )
        facts.append(
            _make_fact(
                "rework_loop",
                {"pair": [a, b]},
                {"nodes": [a, b]},
                {
                    "occurrences": occurrences,
                    "case_count": case_count,
                    "share_cases_pct": _round(share_cases),
                },
                occurrences,
                score,
            )
        )

    # -------------------------------------------------------------- endings
    start_counts: Counter[str] = Counter()
    end_counts: Counter[str] = Counter()
    for case in cases:
        acts = case["activities"]
        if acts:
            start_counts[acts[0]] += 1
            end_counts[acts[-1]] += 1

    sorted_starts = sorted(start_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    sorted_ends = sorted(end_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    dominant_start = sorted_starts[0][0] if sorted_starts else None
    dominant_end = sorted_ends[0][0] if sorted_ends else None

    for act, count in sorted_starts:
        share_frac = count / total_cases if total_cases else 0.0
        if act == dominant_start:
            score = 0.05 + 0.1 * share_frac
        else:
            score = 0.3 + 0.5 * share_frac
        facts.append(
            _make_fact(
                "ending_start",
                {"activity": act},
                {"nodes": [act]},
                {
                    "count": count,
                    "share_pct": _round(share_frac * 100),
                    "total_cases": total_cases,
                },
                count,
                score,
            )
        )

    for act, count in sorted_ends:
        share_frac = count / total_cases if total_cases else 0.0
        if act == dominant_end:
            score = 0.05 + 0.1 * share_frac
        else:
            score = 0.3 + 0.5 * share_frac
        facts.append(
            _make_fact(
                "ending_end",
                {"activity": act},
                {"nodes": [act]},
                {
                    "count": count,
                    "share_pct": _round(share_frac * 100),
                    "total_cases": total_cases,
                },
                count,
                score,
            )
        )

    if total_cases > 0:
        non_dominant_ids = sorted(
            case["case_id"]
            for case in cases
            if case["activities"] and case["activities"][-1] != dominant_end
        )
        single_event_ids = sorted(
            case["case_id"] for case in cases if len(case["activities"]) == 1
        )
        unfinished_ids = sorted(set(non_dominant_ids) | set(single_event_ids))
        unfinished_count = len(unfinished_ids)
        share_frac = unfinished_count / total_cases if total_cases else 0.0
        if unfinished_count > 0:
            score = (
                0.2
                + 0.45 * share_frac
                + 0.25 * min(len(single_event_ids) / unfinished_count, 1.0)
            )
        else:
            score = 0.0
        facts.append(
            _make_fact(
                "ending_unfinished",
                {},
                {"case_ids": unfinished_ids[:MAX_CASE_IDS]},
                {
                    "case_count": unfinished_count,
                    "share_pct": _round(share_frac * 100),
                    "single_event_cases": len(single_event_ids),
                    "non_dominant_end_cases": len(non_dominant_ids),
                    "total_cases": total_cases,
                },
                unfinished_count,
                score,
            )
        )

    # -------------------------------------------------------------- duration
    zero_duration_cases = sum(1 for d in durations if d == 0)
    if len(durations) >= 3:
        try:
            skew_val = pd.Series(durations, dtype="float64").skew()
            skew = (
                float(skew_val)
                if skew_val is not None and math.isfinite(float(skew_val))
                else 0.0
            )
        except (TypeError, ValueError):
            skew = 0.0
    else:
        skew = 0.0

    facts.append(
        _make_fact(
            "duration_distribution",
            {},
            {},
            {
                "case_count": total_cases,
                "avg_hours": _round(avg_case_hours),
                "median_hours": _round(_percentile(durations, 50)),
                "p90_hours": _round(_percentile(durations, 90)),
                "max_hours": _round(max(durations, default=0.0)),
                "min_hours": _round(min(durations, default=0.0)),
                "skew": _round(skew),
                "zero_duration_cases": zero_duration_cases,
            },
            total_cases,
            0.3 if max(durations, default=0.0) > 0 else 0.15,
        )
    )

    positive_durations = [d for d in durations if d > 0]
    outlier_indices: list[int] = []
    threshold = 0.0
    if positive_durations:
        q1 = _percentile(durations, 25)
        q3 = _percentile(durations, 75)
        iqr = q3 - q1
        if iqr > 0:
            threshold = q3 + 1.5 * iqr
            outlier_indices = [
                i for i, d in enumerate(durations) if d > 0 and d > threshold
            ]
        else:
            arr = np.asarray(durations, dtype=float)
            std = float(np.std(arr, ddof=1)) if arr.size > 1 else 0.0
            if std > 0:
                threshold = float(np.mean(arr)) + 2.0 * std
                outlier_indices = [
                    i for i, d in enumerate(durations) if d > 0 and d > threshold
                ]

    if outlier_indices:
        outlier_indices_sorted = sorted(
            outlier_indices, key=lambda i: (-durations[i], cases[i]["case_id"])
        )
        outlier_count = len(outlier_indices_sorted)
        share_pct = outlier_count / total_cases * 100 if total_cases else 0.0
        max_outlier = max(durations[i] for i in outlier_indices_sorted)
        ratio_above = (
            max_outlier / threshold if threshold > 0 else 0.0
        )
        score = (
            0.25
            + 0.4 * min(outlier_count / total_cases, 1.0)
            + 0.35 * min(max(ratio_above - 1.0, 0.0) / 2.0, 1.0)
        )
        facts.append(
            _make_fact(
                "duration_outliers",
                {},
                {
                    "case_ids": [
                        cases[i]["case_id"]
                        for i in outlier_indices_sorted[:MAX_CASE_IDS]
                    ]
                },
                {
                    "outlier_count": outlier_count,
                    "share_pct": _round(share_pct),
                    "threshold_hours": _round(threshold),
                    "max_outlier_hours": _round(max_outlier),
                    "total_cases": total_cases,
                },
                outlier_count,
                score,
            )
        )

    # ---------------------------------------------------------------- volume
    start_dates = [c["timestamps"][0].date() for c in cases if c["timestamps"]]
    distinct_days = len(set(start_dates))
    if start_dates:
        min_date = min(start_dates)
        max_date = max(start_dates)
        span_days = (max_date - min_date).days
    else:
        min_date = max_date = None
        span_days = 0

    if (
        start_dates
        and distinct_days >= VOLUME_MIN_DISTINCT_DAYS
        and span_days >= VOLUME_MIN_SPAN_DAYS
    ):
        counts_by_day = Counter(start_dates)
        calendar_days = span_days + 1
        daily_counts = [
            counts_by_day.get(min_date + timedelta(days=k), 0)
            for k in range(calendar_days)
        ]
        gap_day_dates = [
            min_date + timedelta(days=k)
            for k, n in enumerate(daily_counts)
            if n == 0
        ]
        gap_days = len(gap_day_dates)
        max_gap_days = 0
        current_gap = 0
        for n in daily_counts:
            if n == 0:
                current_gap += 1
                max_gap_days = max(max_gap_days, current_gap)
            else:
                current_gap = 0
        mean_per_day = total_cases / calendar_days
        variance = (
            sum((n - mean_per_day) ** 2 for n in daily_counts) / calendar_days
        )
        std = math.sqrt(variance)
        peak_cases = max(daily_counts)
        peak_zscore = (peak_cases - mean_per_day) / std if std > 0 else 0.0
        peak_dates = [
            (min_date + timedelta(days=k)).isoformat()
            for k, n in enumerate(daily_counts)
            if n == peak_cases
        ][:MAX_VOLUME_DATES]
        score = (
            0.15
            + 0.35 * min(max(peak_zscore, 0.0) / 2.0, 1.0)
            + 0.3 * min(gap_days / max(span_days, 1) * 2.0, 1.0)
            + 0.2 * min(max_gap_days / 7.0, 1.0)
        )
        facts.append(
            _make_fact(
                "volume_starts",
                {},
                {
                    "peak_dates": peak_dates,
                    "gap_dates": [
                        d.isoformat() for d in gap_day_dates[:MAX_VOLUME_DATES]
                    ],
                },
                {
                    "distinct_days": distinct_days,
                    "span_days": span_days,
                    "total_cases": total_cases,
                    "mean_per_day": _round(mean_per_day),
                    "peak_cases": peak_cases,
                    "peak_zscore": _round(peak_zscore),
                    "gap_days": gap_days,
                    "max_gap_days": max_gap_days,
                },
                total_cases,
                score,
            )
        )

    # -------------------------------------------------------------- segments
    segment_attrs: list[str] = []
    for col in extra_columns:
        if col == resource_col:
            continue
        frac_single = (
            sum(1 for c in cases if c["distinct_counts"].get(col, 0) <= 1)
            / total_cases
            if total_cases
            else 0.0
        )
        if frac_single < SEGMENT_CASE_LEVEL_THRESHOLD:
            continue
        if not any(c["first_values"].get(col) for c in cases):
            continue
        segment_attrs.append(col)
        if len(segment_attrs) >= MAX_SEGMENT_ATTRIBUTES:
            break

    min_group_size = max(
        MIN_SEGMENT_GROUP_SIZE,
        int(math.ceil(SEGMENT_MIN_CASE_FRACTION * total_cases)),
    )
    for col in segment_attrs:
        groups: dict[str, list[int]] = defaultdict(list)
        for idx, case in enumerate(cases):
            value = case["first_values"].get(col, "")
            if value:
                groups[value].append(idx)
        eligible = {
            group: idxs
            for group, idxs in groups.items()
            if len(idxs) >= min_group_size
        }
        if len(eligible) < 2:
            continue

        by_group: dict[str, dict[str, Any]] = {}
        eligible_cases = 0
        for group in sorted(eligible):
            idxs = eligible[group]
            n = len(idxs)
            eligible_cases += n
            avg_h = sum(cases[i]["duration"] for i in idxs) / n if n else 0.0
            rework_rate = sum(1 for i in idxs if has_rework_list[i]) / n if n else 0.0
            variant_share = (
                sum(1 for i in idxs if case_variant_index.get(i, -1) == 0) / n
                if n
                else 0.0
            )
            by_group[group] = {
                "cases": n,
                "avg_hours": _round(avg_h),
                "rework_rate": _round(rework_rate),
                "variant_share": _round(variant_share),
            }

        avg_values = [by_group[g]["avg_hours"] for g in sorted(eligible)]
        rework_values = [by_group[g]["rework_rate"] for g in sorted(eligible)]
        variant_values = [by_group[g]["variant_share"] for g in sorted(eligible)]
        avg_spread = max(avg_values) - min(avg_values) if avg_values else 0.0
        rework_spread = (
            max(rework_values) - min(rework_values) if rework_values else 0.0
        )
        variant_spread = (
            max(variant_values) - min(variant_values) if variant_values else 0.0
        )
        avg_spread_norm = (
            min(avg_spread / avg_case_hours, 1.0) if avg_case_hours > 0 else 0.0
        )
        score = (
            0.1
            + 0.45 * avg_spread_norm
            + 0.25 * rework_spread
            + 0.2 * variant_spread
        )
        facts.append(
            _make_fact(
                "segment",
                {"attribute": col},
                {"attribute": col, "groups": sorted(eligible)},
                {
                    "group_count": len(eligible),
                    "eligible_groups": len(eligible),
                    "min_group_size": min_group_size,
                    "sample_size": eligible_cases,
                    "avg_hours_spread": _round(avg_spread),
                    "rework_rate_spread": _round(rework_spread),
                    "variant_mix_spread": _round(variant_spread),
                    "by_group": by_group,
                },
                eligible_cases,
                score,
            )
        )

    # ------------------------------------------------------------- resources
    resource_event_count = sum(resource_counts.values())
    if resource_col is not None and resource_event_count > 0:
        resource_count = len(resource_counts)
        top_events = max(resource_counts.values())
        top_share_pct = top_events / resource_event_count * 100
        hhi = sum(
            (n / resource_event_count) ** 2 for n in resource_counts.values()
        )
        facts.append(
            _make_fact(
                "resource_workload",
                {"attribute": resource_col},
                {"attribute": resource_col},
                {
                    "resource_count": resource_count,
                    "event_count": resource_event_count,
                    "top_share_pct": _round(top_share_pct),
                    "hhi": _round(hhi),
                    "top_events": top_events,
                },
                resource_event_count,
                0.1 + 0.55 * hhi + 0.2 * (top_share_pct / 100),
            )
        )

        handover_cases = 0
        total_handovers = 0
        max_handovers = 0
        for case in cases:
            resources = case["resources"]
            handovers = 0
            for i in range(len(resources) - 1):
                prev_r, next_r = resources[i], resources[i + 1]
                if prev_r and next_r and prev_r != next_r:
                    handovers += 1
            if handovers > 0:
                handover_cases += 1
                total_handovers += handovers
                max_handovers = max(max_handovers, handovers)
        handover_share = (
            handover_cases / total_cases * 100 if total_cases else 0.0
        )
        avg_handovers = total_handovers / total_cases if total_cases else 0.0
        if handover_cases > 0:
            score = (
                0.15
                + 0.45 * (handover_cases / total_cases if total_cases else 0.0)
                + 0.2 * min(avg_handovers / 2.0, 1.0)
            )
        else:
            score = 0.0
        facts.append(
            _make_fact(
                "resource_handover",
                {},
                {},
                {
                    "case_count": total_cases,
                    "handover_cases": handover_cases,
                    "handover_share_pct": _round(handover_share),
                    "avg_handovers_per_case": _round(avg_handovers),
                    "max_handovers": max_handovers,
                },
                total_cases,
                score,
            )
        )

    # ---------------------------------------------------------- data quality
    if len(work) > 1:
        dup_mask = work.duplicated(
            subset=["case_id", "activity", "timestamp"], keep=False
        )
        duplicate_events = int(dup_mask.sum())
        try:
            acts_per_ts = work.groupby(
                ["case_id", "timestamp"], dropna=False
            )["activity"].transform("nunique")
            identical_timestamps = int((acts_per_ts > 1).sum())
        except (TypeError, ValueError):
            identical_timestamps = 0
    else:
        duplicate_events = 0
        identical_timestamps = 0

    missing_per_column: dict[str, int] = {}
    for col in extra_columns:
        cnt = int(_missing_mask(work[col]).sum())
        if cnt:
            missing_per_column[col] = cnt
    missing_values = sum(missing_per_column.values())
    columns_with_missing = sorted(missing_per_column)
    single_event_cases = sum(1 for c in cases if len(c["activities"]) == 1)

    q = quality if isinstance(quality, dict) else {}
    excluded_events = _quality_int(q, "excluded_events", 0)
    invalid_events = _quality_int(q, "invalid_events", 0)
    out_of_order_events = _quality_int(q, "out_of_order_events", 0)
    fixed_rows = _quality_int(q, "fixed_rows", 0)
    total_source_rows = _quality_int(q, "total_source_rows", 0)

    problems = (
        excluded_events
        + invalid_events
        + out_of_order_events
        + fixed_rows
        + duplicate_events
        + identical_timestamps
        + missing_values
        + single_event_cases
    )
    if problems <= 0:
        quality_score = 0.0
    else:
        ratio = min(problems / max(total_events, 1), 1.0)
        quality_score = 0.35 + 0.65 * ratio

    facts.append(
        _make_fact(
            "data_quality",
            {},
            {"columns_with_missing": columns_with_missing},
            {
                "total_events": total_events,
                "total_source_rows": total_source_rows,
                "excluded_events": excluded_events,
                "invalid_events": invalid_events,
                "out_of_order_events": out_of_order_events,
                "fixed_rows": fixed_rows,
                "duplicate_events": duplicate_events,
                "identical_timestamps": identical_timestamps,
                "missing_values": missing_values,
                "single_event_cases": single_event_cases,
            },
            total_events,
            quality_score,
        )
    )

    return facts
