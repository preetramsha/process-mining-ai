"""Rule-based chart selection and narrative plan from deterministic facts.

The planner is deterministic and template-driven: it never calls a model and
never embeds numbers or resource names in prose.  Fact values are rendered by
the UI from ``fact_id``; the plan only supplies fixed, digit-free narrative
copy plus explicit chart and diagram decisions.

Output schema (version 1)::

    {
        "version": 1,
        "headline": str,          # <= 120 chars, no digits
        "summary": str,           # <= 600 chars, no digits
        "charts": [{"id", "rank", "size", "reason"}],
        "hidden_charts": [{"id", "reason"}],
        "highlights": [{"fact_id", "severity", "title", "explanation", "next_step"}],
        "diagram": {
            "performance": bool, "frequency_labels": bool,
            "hide_infrequent": False, "min_frequency": int,
            "focus_refs": [str],
        },
        "questions": [str],
        "caveats": [str],
    }
"""

from __future__ import annotations

import re
from typing import Any

from .facts import fact_map

# ------------------------------------------------------------------- catalog

CHART_CATALOG = [
    {
        "id": "activity_frequency",
        "component": "ActivityFrequencyChart",
        "useful_when": "activities differ clearly in how often they occur",
        "useless_when": "all counts nearly equal",
        "requires": ["activity_frequency"],
    },
    {
        "id": "case_duration",
        "component": "CaseDurationChart",
        "useful_when": "case durations vary across cases",
        "useless_when": "all durations zero or identical",
        "requires": ["cases"],
    },
    {
        "id": "bottleneck",
        "component": "BottleneckChart",
        "useful_when": "transitions differ in average waiting time",
        "useless_when": "no transitions with waiting time",
        "requires": ["dfg.edges"],
    },
    {
        "id": "incoming_wait",
        "component": "IncomingWaitChart",
        "useful_when": "some activities accumulate longer incoming waits",
        "useless_when": "no transitions with waiting time",
        "requires": ["dfg.edges"],
    },
    {
        "id": "case_starts",
        "component": "CaseStartsChart",
        "useful_when": "cases start across many dates with possible spikes or gaps",
        "useless_when": "fewer than 3 distinct start dates",
        "requires": ["cases.start"],
    },
    {
        "id": "duration_vs_events",
        "component": "DurationEventsChart",
        "useful_when": "case duration changes with the number of events",
        "useless_when": "no variation in event count",
        "requires": ["cases.events"],
    },
    {
        "id": "duration_by_path",
        "component": "DurationBoxChart",
        "useful_when": "variants have clearly different duration distributions",
        "useless_when": "only one variant",
        "requires": ["cases.is_variant"],
    },
]

CHART_IDS = [chart["id"] for chart in CHART_CATALOG]
CATALOG_BY_ID = {chart["id"]: chart for chart in CHART_CATALOG}

# Deterministic chart importance order (highest first).
CHART_PRIORITY = [
    "bottleneck",
    "duration_by_path",
    "activity_frequency",
    "case_duration",
    "incoming_wait",
    "duration_vs_events",
    "case_starts",
]

CHART_REASONS = {
    "bottleneck": "Shows which transitions carry the longest waiting time.",
    "duration_by_path": "Compares case durations across process variants.",
    "activity_frequency": "Shows where event volume concentrates across activities.",
    "case_duration": "Shows the spread of case durations across the log.",
    "incoming_wait": "Shows how much incoming waiting time each activity accumulates.",
    "duration_vs_events": "Shows how case duration changes with the number of events.",
    "case_starts": "Shows when cases start over time, including spikes and gaps.",
}

_HIDDEN_FALLBACK_REASON = "This chart is not useful for the current log."
_START_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Chart priority order plus the primary chart hidden list uses catalog order.

# ------------------------------------------------------------------ helpers


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if isinstance(value, bool):
            return float(int(value))
        x = float(value)
    except (TypeError, ValueError):
        return default
    if x != x or x in (float("inf"), float("-inf")):
        return default
    return x


def _metrics(fact: Any) -> dict:
    return _as_dict(_as_dict(fact).get("metrics"))


def _analysis_cases(analysis: dict) -> list[dict]:
    return [c for c in _as_list(analysis.get("cases")) if isinstance(c, dict)]


def _analysis_edges(analysis: dict) -> list[dict]:
    dfg = _as_dict(analysis.get("dfg"))
    return [e for e in _as_list(dfg.get("edges")) if isinstance(e, dict)]


def _activity_counts(analysis: dict) -> list[float]:
    """Extract activity counts from activity_frequency or dfg.node_frequency."""
    counts: list[float] = []
    raw = analysis.get("activity_frequency")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and "count" in item:
                counts.append(_safe_float(item.get("count")))
    elif isinstance(raw, dict):
        for value in raw.values():
            counts.append(_safe_float(value))
    if not counts:
        dfg = _as_dict(analysis.get("dfg"))
        node_freq = dfg.get("node_frequency")
        if isinstance(node_freq, dict):
            for value in node_freq.values():
                counts.append(_safe_float(value))
    return counts


# ----------------------------------------------------------- chart eligibility


def chart_eligibility(analysis: dict) -> dict[str, dict]:
    """Return ``{chart_id: {"eligible": bool, "reason": str}}`` for all charts."""
    analysis = _as_dict(analysis)
    cases = _analysis_cases(analysis)
    edges = _analysis_edges(analysis)
    variants = _as_list(analysis.get("variants"))

    eligibility: dict[str, dict] = {}

    # activity_frequency
    counts = _activity_counts(analysis)
    if not counts:
        eligibility["activity_frequency"] = {
            "eligible": False,
            "reason": "No activity counts are available.",
        }
    else:
        max_count = max(counts)
        min_count = min(counts)
        if max_count <= 0:
            eligibility["activity_frequency"] = {
                "eligible": False,
                "reason": "No activity counts are available.",
            }
        elif max_count == min_count or (max_count - min_count) / max_count < 0.1:
            eligibility["activity_frequency"] = {
                "eligible": False,
                "reason": "All activities occur about equally often, so frequencies add little.",
            }
        else:
            eligibility["activity_frequency"] = {
                "eligible": True,
                "reason": "Activity counts differ enough to show where work concentrates.",
            }

    # case_duration
    if not cases:
        eligibility["case_duration"] = {
            "eligible": False,
            "reason": "No cases are available.",
        }
    else:
        durations = [_safe_float(c.get("duration_hours")) for c in cases]
        if all(d == 0 for d in durations):
            eligibility["case_duration"] = {
                "eligible": False,
                "reason": "All case durations are zero.",
            }
        elif max(durations) == min(durations):
            eligibility["case_duration"] = {
                "eligible": False,
                "reason": "All case durations are identical.",
            }
        else:
            eligibility["case_duration"] = {
                "eligible": True,
                "reason": "Case durations vary enough to compare their distribution.",
            }

    # bottleneck + incoming_wait
    has_wait = False
    if edges:
        has_wait = any(
            _safe_float(e.get("avg_hours")) > 0 or _safe_float(e.get("max_hours")) > 0
            for e in edges
        )
    if not edges:
        eligibility["bottleneck"] = {
            "eligible": False,
            "reason": "No transitions are available.",
        }
        eligibility["incoming_wait"] = {
            "eligible": False,
            "reason": "No transitions are available.",
        }
    elif not has_wait:
        eligibility["bottleneck"] = {
            "eligible": False,
            "reason": "No transitions show a waiting time.",
        }
        eligibility["incoming_wait"] = {
            "eligible": False,
            "reason": "No transitions show a waiting time.",
        }
    else:
        eligibility["bottleneck"] = {
            "eligible": True,
            "reason": "Transitions differ in waiting time, so bottlenecks can be compared.",
        }
        eligibility["incoming_wait"] = {
            "eligible": True,
            "reason": "Incoming waiting time can be compared across activities.",
        }

    # case_starts
    start_dates: set[str] = set()
    for case in cases:
        raw_start = case.get("start")
        if raw_start is None:
            continue
        prefix = str(raw_start)[:10]
        if _START_DATE_RE.match(prefix):
            start_dates.add(prefix)
    if len(start_dates) >= 3:
        eligibility["case_starts"] = {
            "eligible": True,
            "reason": "Cases start on several dates, so a timeline can reveal spikes or gaps.",
        }
    else:
        eligibility["case_starts"] = {
            "eligible": False,
            "reason": "Cases start on too few distinct dates for a meaningful timeline.",
        }

    # duration_vs_events
    if len(cases) <= 1:
        eligibility["duration_vs_events"] = {
            "eligible": False,
            "reason": "There are too few cases to compare duration with event count.",
        }
    else:
        event_counts = []
        for case in cases:
            raw_events = case.get("events")
            if raw_events is None:
                raw_events = len(_as_list(case.get("activities")))
            event_counts.append(_safe_float(raw_events))
        if max(event_counts) == min(event_counts):
            eligibility["duration_vs_events"] = {
                "eligible": False,
                "reason": "Every case has the same number of events.",
            }
        else:
            eligibility["duration_vs_events"] = {
                "eligible": True,
                "reason": "Cases differ in event count, so duration can be compared against path length.",
            }

    # duration_by_path
    variant_flags = {
        bool(c.get("is_variant")) for c in cases if "is_variant" in c
    }
    if len(variants) > 1 or (True in variant_flags and False in variant_flags):
        eligibility["duration_by_path"] = {
            "eligible": True,
            "reason": "Multiple variants exist, so their duration distributions can be compared.",
        }
    else:
        eligibility["duration_by_path"] = {
            "eligible": False,
            "reason": "Only one variant exists, so there is nothing to compare across paths.",
        }

    # Return in catalog order for deterministic consumers.
    return {chart_id: eligibility[chart_id] for chart_id in CHART_IDS}


# --------------------------------------------------------------- highlights

_HIGHLIGHT_LIMIT = 6

_QUALITY_METRIC_KEYS = (
    "excluded_events",
    "invalid_events",
    "out_of_order_events",
    "fixed_rows",
    "duplicate_events",
    "identical_timestamps",
    "missing_values",
    "single_event_cases",
)


def _quality_problems(fact: Any) -> float:
    metrics = _metrics(fact)
    total = 0.0
    for key in _QUALITY_METRIC_KEYS:
        total += max(0.0, _safe_float(metrics.get(key)))
    return total


_TEMPLATES: dict[str, tuple[str, str, str]] = {
    "wait_both": (
        "A slow hand-off dominates waiting time",
        "This transition has both the highest average wait and the largest total waiting time, so it is the clearest delay hotspot in the log.",
        "Inspect the cases behind this transition to see whether delay comes from queueing, batching, or missing capacity.",
    ),
    "wait_total": (
        "The biggest total wait sits on a single transition",
        "This transition contributes the largest share of total waiting time across all cases, so improving it would remove the most aggregate delay.",
        "Inspect the cases behind this transition and check where the waiting time accumulates.",
    ),
    "wait_avg": (
        "The slowest transition carries the longest average wait",
        "Each traversal of this transition waits longer on average than any other, so it is costly for the cases that pass through it.",
        "Inspect the cases behind this transition to understand what causes the long wait.",
    ),
    "variant_slow": (
        "A slow variant trails the main path",
        "This variant takes noticeably longer on average than the main path, so cases that follow it pull up overall cycle time.",
        "Compare this variant with the main path to find which extra or slower steps add the delay.",
    ),
    "variant_tail": (
        "A long tail of less common variants",
        "Some cases fall outside the main path across less common variants, which can fragment how work is handled.",
        "Review the tail variants to see whether they are legitimate exceptions or unwanted deviations.",
    ),
    "rework_repeat": (
        "Some cases repeat activities",
        "Part of the log revisits at least one activity within the same case, adding extra events beyond the straight-through path.",
        "Inspect the cases with repeated activities to see whether the repeats are corrections, checks, or avoidable rework.",
    ),
    "rework_loop": (
        "Back-and-forth loops appear in some cases",
        "Some cases cycle between the same pair of activities before moving on, adding extra steps and delay.",
        "Inspect the cases behind this loop to see why work returns to an earlier step.",
    ),
    "rework_self_loop": (
        "Consecutive identical steps appear in some cases",
        "Some cases record the same activity twice in a row, which may point to duplicate events or repeated work.",
        "Check the consecutive identical steps for duplicate records or genuine repeats.",
    ),
    "duration_outliers": (
        "A few cases run much longer than the rest",
        "Outlier cases sit far above the typical duration and can distort average cycle time.",
        "Inspect the longest cases to see whether delay comes from a specific transition, rework, or waiting.",
    ),
    "ending_unfinished": (
        "Some cases stop on a less common ending",
        "Part of the log ends on an activity other than the most common ending, including cases with a single event, which can indicate unfinished or alternative paths.",
        "Inspect the cases with uncommon endings to check whether they were cancelled, still open, or legitimately different.",
    ),
    "data_quality": (
        "The log has data quality issues to review",
        "Import adjustments, duplicates, timestamp collisions, missing values, or single-event cases affect this dataset, so some totals may need interpretation.",
        "Review the flagged rows and attribute gaps before relying on the process metrics.",
    ),
    "segment": (
        "Case outcomes differ across a case attribute",
        "Groups formed by this case attribute differ in average duration, rework rate, or variant mix, so the process is not uniform across segments.",
        "Compare the groups side by side and check whether the difference reflects workload, policy, or data capture.",
    ),
    "resource_workload": (
        "Workload is concentrated on a few resources",
        "A small share of resources handles most of the recorded events, which can create delays when those resources are busy or unavailable.",
        "Check whether the busiest resources are a real capacity constraint or a recording artifact.",
    ),
    "resource_handover": (
        "Cases pass between multiple resources",
        "Many cases move between different resources, adding coordination and handover points across the process.",
        "Inspect the handovers between resources for avoidable transfers or missing ownership.",
    ),
    "volume_starts": (
        "Case starts show peaks and quiet gaps",
        "Case arrivals are uneven across the calendar, with peak days or days without new cases.",
        "Check whether staffing and intake capacity match the peaks and gaps in case starts.",
    ),
}

_VOLUME_PEAK_ONLY_TEMPLATE = (
    "Case starts cluster on peak dates",
    "Case arrivals are uneven across the calendar, concentrating on a few peak days.",
    "Check whether staffing and intake capacity match the peaks in case starts.",
)


def _severity_for(fact: dict, role: str) -> str:
    score = _safe_float(fact.get("score"))
    metrics = _metrics(fact)

    def pick(critical: bool, warn: bool) -> str:
        if critical:
            return "critical"
        if warn:
            return "warn"
        return "info"

    if role in ("wait_both", "wait_total", "wait_avg"):
        return pick(
            score >= 0.75,
            score >= 0.4 or _safe_float(metrics.get("total_wait_hours")) > 0,
        )
    if role == "variant_slow":
        ratio = _safe_float(metrics.get("ratio"))
        return pick(ratio >= 3.0 or score >= 0.8, ratio >= 2.0 or score >= 0.45)
    if role == "variant_tail":
        share = _safe_float(metrics.get("share_pct"))
        return pick(
            share >= 50.0,
            share >= 20.0 or _safe_float(metrics.get("single_case_variants")) >= 5,
        )
    if role in ("rework_repeat", "rework_loop", "rework_self_loop"):
        share = _safe_float(
            metrics.get("share_pct", metrics.get("share_cases_pct"))
        )
        return pick(share >= 40.0 or score >= 0.85, share >= 10.0 or score >= 0.45)
    if role == "duration_outliers":
        share = _safe_float(metrics.get("share_pct"))
        return pick(share >= 25.0, share >= 5.0 or score >= 0.45)
    if role == "ending_unfinished":
        share = _safe_float(metrics.get("share_pct"))
        return pick(share >= 50.0, share >= 20.0 or score >= 0.45)
    if role == "data_quality":
        return "critical" if score >= 0.8 else "warn"
    if role == "segment":
        return pick(score >= 0.85, score >= 0.5)
    if role == "resource_workload":
        hhi = _safe_float(metrics.get("hhi"))
        top_share = _safe_float(metrics.get("top_share_pct"))
        return pick(hhi >= 0.8, hhi >= 0.4 or top_share >= 50.0)
    if role == "resource_handover":
        share = _safe_float(metrics.get("handover_share_pct"))
        return pick(share >= 80.0, share >= 40.0 or score >= 0.45)
    if role == "volume_starts":
        return pick(
            _safe_float(metrics.get("max_gap_days")) >= 7
            or _safe_float(metrics.get("peak_zscore")) >= 3.0,
            _safe_float(metrics.get("max_gap_days")) >= 3
            or _safe_float(metrics.get("gap_days")) > 0
            or _safe_float(metrics.get("peak_zscore")) >= 1.5,
        )
    return pick(score >= 0.75, score >= 0.45)


def _render_highlight(fact: dict, role: str) -> dict:
    if role == "volume_starts":
        metrics = _metrics(fact)
        if (
            _safe_float(metrics.get("gap_days")) > 0
            or _safe_float(metrics.get("max_gap_days")) > 0
        ):
            title, explanation, next_step = _TEMPLATES["volume_starts"]
        else:
            title, explanation, next_step = _VOLUME_PEAK_ONLY_TEMPLATE
    else:
        title, explanation, next_step = _TEMPLATES[role]
    return {
        "fact_id": fact["id"],
        "severity": _severity_for(fact, role),
        "title": title,
        "explanation": explanation,
        "next_step": next_step,
    }


def _select_highlights(grouped: dict[str, list[dict]], fmap: dict[str, dict]) -> list[dict]:
    candidates: list[tuple[dict, str]] = []
    candidate_ids: set[str] = set()

    def add_candidate(fact: Any, role: str) -> None:
        if not isinstance(fact, dict):
            return
        fid = fact.get("id")
        if not isinstance(fid, str) or fid in candidate_ids or fid not in fmap:
            return
        candidate_ids.add(fid)
        candidates.append((fact, role))

    # 1. wait edges: largest total wait, then slowest average wait.
    wait_edges = [
        f
        for f in grouped.get("wait_edge", [])
        if _metrics(f).get("total_wait_hours", 0) > 0
        or _metrics(f).get("avg_hours", 0) > 0
    ]
    if wait_edges:
        top_total = max(
            wait_edges,
            key=lambda f: (
                _safe_float(_metrics(f).get("total_wait_hours")),
                _safe_float(_metrics(f).get("avg_hours")),
                f.get("id", ""),
            ),
        )
        top_avg = max(
            wait_edges,
            key=lambda f: (
                _safe_float(_metrics(f).get("avg_hours")),
                _safe_float(_metrics(f).get("total_wait_hours")),
                f.get("id", ""),
            ),
        )
        if top_total["id"] == top_avg["id"]:
            add_candidate(top_total, "wait_both")
        else:
            if _safe_float(_metrics(top_total).get("total_wait_hours")) > 0:
                add_candidate(top_total, "wait_total")
            elif _safe_float(_metrics(top_total).get("avg_hours")) > 0:
                add_candidate(top_total, "wait_avg")
            if _safe_float(_metrics(top_avg).get("avg_hours")) > 0:
                add_candidate(top_avg, "wait_avg")

    # 2. slow variants, then variant tail.
    slow_variants = [
        f for f in grouped.get("variant_slow", []) if isinstance(f, dict)
    ]
    if slow_variants:
        top_slow = max(
            slow_variants,
            key=lambda f: (
                _safe_float(_metrics(f).get("ratio")),
                _safe_float(_metrics(f).get("avg_hours")),
                f.get("id", ""),
            ),
        )
        add_candidate(top_slow, "variant_slow")

    tail = next(
        (
            f
            for f in grouped.get("variant_tail", [])
            if _safe_float(_metrics(f).get("case_count")) > 0
        ),
        None,
    )
    if tail is not None:
        add_candidate(tail, "variant_tail")

    # 3. rework: overall repeats plus the strongest loop/self-loop.
    repeat = next(
        (
            f
            for f in grouped.get("rework_repeat", [])
            if _safe_float(_metrics(f).get("case_count")) > 0
        ),
        None,
    )
    if repeat is not None:
        add_candidate(repeat, "rework_repeat")

    structural: list[tuple[dict, str]] = []
    for f in grouped.get("rework_loop", []):
        if _safe_float(_metrics(f).get("occurrences")) > 0:
            structural.append((f, "rework_loop"))
    for f in grouped.get("rework_self_loop", []):
        if _safe_float(_metrics(f).get("occurrences")) > 0:
            structural.append((f, "rework_self_loop"))
    if structural:
        best_fact, best_role = max(
            structural,
            key=lambda item: (
                _safe_float(_metrics(item[0]).get("occurrences")),
                _safe_float(_metrics(item[0]).get("case_count")),
                1 if item[1] == "rework_loop" else 0,
                item[0].get("id", ""),
            ),
        )
        add_candidate(best_fact, best_role)

    # 4. duration outliers.
    outliers = [
        f
        for f in grouped.get("duration_outliers", [])
        if _safe_float(_metrics(f).get("outlier_count")) > 0
    ]
    if outliers:
        add_candidate(outliers[0], "duration_outliers")

    # 5. unfinished endings.
    unfinished = [
        f
        for f in grouped.get("ending_unfinished", [])
        if _safe_float(_metrics(f).get("case_count")) > 0
    ]
    if unfinished:
        add_candidate(unfinished[0], "ending_unfinished")

    # 6. data quality (only when problems exist).
    data_quality = None
    for f in grouped.get("data_quality", []):
        if _quality_problems(f) > 0:
            data_quality = f
            add_candidate(f, "data_quality")
            break

    # 7. segments, resources, volume.
    segments = sorted(
        [f for f in grouped.get("segment", []) if isinstance(f, dict)],
        key=lambda f: (-_safe_float(f.get("score")), f.get("id", "")),
    )
    if segments:
        add_candidate(segments[0], "segment")

    workloads = [f for f in grouped.get("resource_workload", []) if isinstance(f, dict)]
    if workloads:
        top_workload = max(
            workloads,
            key=lambda f: (_safe_float(f.get("score")), f.get("id", "")),
        )
        wm = _metrics(top_workload)
        resource_count = _safe_float(wm.get("resource_count"))
        hhi = _safe_float(wm.get("hhi"))
        top_share = _safe_float(wm.get("top_share_pct"))
        uniform_hhi = 1.0 / resource_count if resource_count > 0 else 1.0
        if resource_count >= 2 and (
            hhi >= uniform_hhi * 1.25 or top_share >= 50.0
        ):
            add_candidate(top_workload, "resource_workload")

    handovers = [
        f
        for f in grouped.get("resource_handover", [])
        if _safe_float(_metrics(f).get("handover_cases")) > 0
    ]
    if handovers:
        top_handover = max(
            handovers,
            key=lambda f: (_safe_float(f.get("score")), f.get("id", "")),
        )
        add_candidate(top_handover, "resource_handover")

    for volume in grouped.get("volume_starts", []):
        vm = _metrics(volume)
        if (
            _safe_float(vm.get("gap_days")) > 0
            or _safe_float(vm.get("max_gap_days")) > 0
            or _safe_float(vm.get("peak_zscore")) >= 1.5
        ):
            add_candidate(volume, "volume_starts")
            break

    chosen = candidates[:_HIGHLIGHT_LIMIT]
    # Guarantee a data-quality highlight when issues exist by reserving a slot.
    if data_quality is not None and not any(
        fact.get("id") == data_quality.get("id") for fact, _role in chosen
    ):
        chosen = candidates[: _HIGHLIGHT_LIMIT - 1] + [(data_quality, "data_quality")]

    return [_render_highlight(fact, role) for fact, role in chosen]


# ------------------------------------------------------------ narrative copy


def _log_signals(grouped: dict[str, list[dict]], eligibility: dict[str, dict]) -> dict:
    def has_wait() -> bool:
        return any(
            _safe_float(_metrics(f).get("total_wait_hours")) > 0
            or _safe_float(_metrics(f).get("avg_hours")) > 0
            for f in grouped.get("wait_edge", [])
        )

    has_rework = any(
        _safe_float(_metrics(f).get("case_count")) > 0
        for f in grouped.get("rework_repeat", [])
    ) or any(
        _safe_float(_metrics(f).get("occurrences")) > 0
        for f in grouped.get("rework_loop", [])
        + grouped.get("rework_self_loop", [])
    )
    has_dq = any(_quality_problems(f) > 0 for f in grouped.get("data_quality", []))
    has_unfinished = any(
        _safe_float(_metrics(f).get("case_count")) > 0
        for f in grouped.get("ending_unfinished", [])
    )
    has_handover = any(
        _safe_float(_metrics(f).get("handover_cases")) > 0
        for f in grouped.get("resource_handover", [])
    )
    return {
        "wait": has_wait(),
        "slow_variant": bool(grouped.get("variant_slow")),
        "tail": any(
            _safe_float(_metrics(f).get("case_count")) > 0
            for f in grouped.get("variant_tail", [])
        ),
        "rework": has_rework,
        "outliers": any(
            _safe_float(_metrics(f).get("outlier_count")) > 0
            for f in grouped.get("duration_outliers", [])
        ),
        "unfinished": has_unfinished,
        "dq": has_dq,
        "segment": bool(grouped.get("segment")),
        "workload": bool(grouped.get("resource_workload")),
        "handover": has_handover,
        "volume": bool(grouped.get("volume_starts")),
    }


def _headline_and_summary(
    grouped: dict[str, list[dict]], signals: dict
) -> tuple[str, str]:
    wait = signals["wait"]
    tail = signals["tail"]
    rework = signals["rework"]
    slow_variant = signals["slow_variant"]
    outliers = signals["outliers"]
    unfinished = signals["unfinished"]
    dq = signals["dq"]
    segment = signals["segment"]
    workload = signals["workload"]
    handover = signals["handover"]
    volume = signals["volume"]

    if wait and tail and rework:
        headline = "Waiting concentrates on a slow hand-off, variants branch widely, and rework adds extra steps."
    elif wait and tail:
        headline = "Work concentrates around a slow hand-off and a long variant tail."
    elif wait and rework:
        headline = "A slow transition and rework loops add delay across otherwise similar cases."
    elif slow_variant and tail:
        headline = "A slower variant and a long tail of exceptions stand out."
    elif wait:
        headline = "A slow hand-off stands out as the main source of delay across cases."
    elif tail and rework:
        headline = "Cases branch into many variants, and rework loops add extra steps across the log."
    elif tail:
        headline = "Cases follow a main path with a long tail of less common variants."
    elif rework:
        headline = "Rework loops and repeated activities add extra steps across the log."
    elif outliers:
        headline = "Most cases finish at a steady pace, with a few unusually long outliers."
    elif unfinished:
        headline = "Cases mostly share a common ending, though some stop on a different activity."
    elif dq:
        headline = "The log has data quality issues that should be reviewed before deeper analysis."
    elif handover:
        headline = "Workload concentrates on a few resources, with handovers between them."
    elif workload:
        headline = "Workload is concentrated on a small set of resources."
    elif volume:
        headline = "Case starts are uneven over time, with peaks and quiet gaps."
    elif segment:
        headline = "Case outcomes vary across case attributes in the log."
    else:
        headline = "The process looks consistent with no major delays or rework."
    if len(headline) > 120:
        headline = headline[:120].rstrip()
    if not headline:
        headline = "Process overview ready for review."

    sentences: list[str] = []
    if wait:
        sentences.append(
            "Waiting time is concentrated on a few transitions, with the slowest hand-off and the largest total wait standing out."
        )
    if slow_variant:
        sentences.append(
            "At least one variant runs noticeably slower than the main path."
        )
    if tail:
        sentences.append(
            "Beyond the main path, a tail of less common variants covers part of the caseload."
        )
    if rework:
        sentences.append(
            "Rework appears as repeated activities, consecutive identical steps, or loops in some cases."
        )
    if outliers:
        sentences.append(
            "A small group of cases takes unusually long compared with the rest."
        )
    if unfinished:
        sentences.append(
            "Some cases end on a less common activity or contain only a single event."
        )
    if segment:
        sentences.append(
            "Average duration, rework, or variant mix differs across segments of the log."
        )
    if workload:
        sentences.append(
            "Recorded events concentrate on a small share of resources."
        )
    if handover:
        sentences.append(
            "Some cases pass between different resources, adding handover points."
        )
    if volume:
        sentences.append(
            "Case starts show uneven volume with peak dates or quiet gaps."
        )
    if dq:
        sentences.append(
            "Data quality checks found import adjustments, duplicate events, timestamp collisions, missing values, or single-event cases to review."
        )
    if not sentences:
        sentences.append(
            "The log shows a stable process with few delays, little rework, and consistent case durations."
        )

    summary = ""
    for sentence in sentences:
        candidate = f"{summary} {sentence}".strip()
        if len(candidate) <= 600:
            summary = candidate
        else:
            break
    if not summary:
        summary = "The log shows a stable process with few delays, little rework, and consistent case durations."
    if len(summary) > 600:
        summary = summary[:600].rstrip()
    return headline, summary


def _build_questions(signals: dict) -> list[str]:
    questions: list[str] = []

    def add(question: str) -> None:
        if question not in questions:
            questions.append(question)

    if signals["wait"]:
        add("Which cases spend the longest waiting between these activities?")
        add("What causes the delay on the slowest transition?")
    if signals["slow_variant"] or signals["tail"]:
        add("How do the slower variants differ from the main path?")
    if signals["rework"]:
        add("What drives repeated activities or loops in affected cases?")
    if signals["outliers"]:
        add("What do the longest cases have in common?")
    if signals["unfinished"]:
        add("Why do some cases end on a less common activity?")
    if signals["dq"]:
        add("Which data quality issues could change these findings?")
    if signals["segment"]:
        add("Do the differences between case groups hold across the whole log?")
    if signals["workload"] or signals["handover"]:
        add("How does work move between resources across cases?")
    if signals["volume"]:
        add("What explains the peaks and gaps in case starts?")

    for fallback in (
        "Which activities or transitions matter most in this process?",
        "What would you like to investigate next?",
    ):
        if len(questions) < 2:
            add(fallback)
    return questions[:4]


def _build_caveats(analysis: dict, grouped: dict[str, list[dict]]) -> list[str]:
    summary = _as_dict(analysis.get("summary"))
    cases_count = _safe_float(summary.get("cases"))
    events_count = _safe_float(summary.get("events"))
    if not summary:
        for f in grouped.get("data_quality", []):
            metrics = _metrics(f)
            events_count = _safe_float(metrics.get("total_events"))
            break

    caveats: list[str] = []
    if (0 < cases_count < 10) or (0 < events_count < 30):
        caveats.append("The log is small, so patterns may be noise.")
    has_dq = any(_quality_problems(f) > 0 for f in grouped.get("data_quality", []))
    if has_dq:
        caveats.append("Data quality issues may affect the counts and durations shown.")

    # Only one additional structural caveat before the always-present correlations note.
    if len(caveats) < 3:
        counts = _activity_counts(analysis)
        if counts:
            max_count = max(counts)
            min_count = min(counts)
            if max_count > 0 and (
                max_count == min_count or (max_count - min_count) / max_count < 0.1
            ):
                caveats.append(
                    "Activity counts are nearly uniform, so frequency differences are weak."
                )
            else:
                variants = _as_list(analysis.get("variants"))
                if len(variants) == 1:
                    caveats.append(
                        "Only one variant appears in the log, so path comparisons are limited."
                    )
        elif len(_as_list(analysis.get("variants"))) == 1:
            caveats.append(
                "Only one variant appears in the log, so path comparisons are limited."
            )

    caveats.append("These findings describe correlations, not causes.")
    return caveats[:4]


def _focus_refs(highlights: list[dict], fmap: dict[str, dict], analysis: dict) -> list[str]:
    dfg = _as_dict(analysis.get("dfg"))
    node_set = {str(n) for n in _as_list(dfg.get("nodes"))}
    edge_pairs: set[tuple[str, str]] = set()
    for edge in _analysis_edges(analysis):
        if "source" in edge and "target" in edge:
            edge_pairs.add((str(edge["source"]), str(edge["target"])))

    refs_out: list[str] = []

    def append_ref(ref: str) -> None:
        if len(refs_out) < 4 and ref not in refs_out:
            refs_out.append(ref)

    for highlight in highlights:
        if len(refs_out) >= 4:
            break
        fact = fmap.get(highlight.get("fact_id"))
        if not fact:
            continue
        refs = _as_dict(fact.get("refs"))
        edge = refs.get("edge")
        if isinstance(edge, dict) and "source" in edge and "target" in edge:
            source, target = str(edge["source"]), str(edge["target"])
            if (source, target) in edge_pairs:
                append_ref(f"edge:{source} -> {target}")
        nodes = refs.get("nodes")
        if isinstance(nodes, list):
            for node in nodes:
                if len(refs_out) >= 4:
                    break
                node_name = str(node)
                if node_name in node_set:
                    append_ref(f"node:{node_name}")
    return refs_out[:4]


# ------------------------------------------------------------------ main API


def build_rule_plan(analysis: dict, facts: list[dict]) -> dict:
    """Build a deterministic version-1 plan from analysis + facts."""
    analysis = _as_dict(analysis)
    facts_list = facts if isinstance(facts, list) else []
    fmap = fact_map(facts_list)
    grouped: dict[str, list[dict]] = {}
    for fact in facts_list:
        if isinstance(fact, dict) and isinstance(fact.get("id"), str):
            grouped.setdefault(str(fact.get("type")), []).append(fact)

    eligibility = chart_eligibility(analysis)

    # Charts: only eligible ids, fixed deterministic priority.
    charts: list[dict] = []
    for chart_id in CHART_PRIORITY:
        if eligibility.get(chart_id, {}).get("eligible"):
            rank = len(charts) + 1
            if rank == 1:
                size = "full"
            elif rank <= 3:
                size = "half"
            else:
                size = "third"
            charts.append(
                {
                    "id": chart_id,
                    "rank": rank,
                    "size": size,
                    "reason": CHART_REASONS[chart_id],
                }
            )

    hidden_charts: list[dict] = []
    for chart_id in CHART_IDS:
        entry = eligibility.get(chart_id, {})
        if not entry.get("eligible"):
            reason = str(entry.get("reason") or _HIDDEN_FALLBACK_REASON)
            hidden_charts.append({"id": chart_id, "reason": reason})

    highlights = _select_highlights(grouped, fmap)
    signals = _log_signals(grouped, eligibility)
    headline, summary = _headline_and_summary(grouped, signals)

    edges = _analysis_edges(analysis)
    performance = any(_safe_float(e.get("avg_hours")) > 0 for e in edges)
    diagram = {
        "performance": bool(performance),
        "frequency_labels": True,
        "hide_infrequent": False,
        "min_frequency": 1,
        "focus_refs": _focus_refs(highlights, fmap, analysis),
    }

    return {
        "version": 1,
        "headline": headline,
        "summary": summary,
        "charts": charts,
        "hidden_charts": hidden_charts,
        "highlights": highlights,
        "diagram": diagram,
        "questions": _build_questions(signals),
        "caveats": _build_caveats(analysis, grouped),
    }
