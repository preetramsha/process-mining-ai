"""AI-assisted fix suggestions for the import wizard (Phase 4).

The local code computes every candidate under strict constraints:

* delimiter suggestions come from the header line only;
* column-role suggestions only reference an existing column and never suggest
  case-ID or timestamp roles;
* sensitive/free-text columns may be suggested for exclusion;
* blank Activity fills only apply to rows flagged ``fixable_activity`` and only
  use activity values that already exist in the file (neighbouring events of
  the same case);
* invalid rows may be suggested for exclusion only when they cannot be fixed;
* near-duplicate activity names may be suggested for merging (the accepted
  merge is applied server-side through ``activity_aliases``).

The optional AI call can only rewrite the ``why`` text and confidence of
existing candidate ids; it can never invent values, rows or types. If AI is
off/unavailable or returns invalid JSON, the deterministic candidates are
returned as a rule-based result.
"""

from __future__ import annotations

import copy
import json
import re
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone

import pandas as pd

from ingestion import (
    MISSING_TOKENS,
    _clean_activity_aliases,
    _orig_positions,
    _resolve_column,
    detect_columns,
    is_missing,
)

from . import client as ai_client
from . import prompts as ai_prompts
from . import schemas as ai_schemas
from . import settings as ai_settings
from . import redact as ai_redact

DELIMITER_LABELS = {",": "comma", ";": "semicolon", "\t": "tab", "|": "pipe"}
DELIMITER_ORDER = [",", ";", "\t", "|"]
ROLE_LABELS = {
    "case_id": "Case ID",
    "activity": "Activity",
    "timestamp": "Timestamp",
    "resource": "Resource",
    "cost": "Cost",
    "department": "Department",
    "start_timestamp": "Start timestamp",
    "end_timestamp": "End timestamp",
    "lifecycle": "Lifecycle",
}
FORBIDDEN_SUGGESTED_ROLES = {"case_id", "timestamp"}
MAX_ROLE_SUGGESTIONS = 12
MAX_EXCLUDE_COLUMN_SUGGESTIONS = 8
MAX_FILL_SUGGESTIONS = 100
MAX_MERGE_SUGGESTIONS = 12
MAX_NEIGHBOURS = 4
MAX_AI_CANDIDATES = 120
MAX_WHY_CHARS = 400
MIN_ROLE_CONFIDENCE = 0.55


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cell_str(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value)


def _clean_activity(value) -> str:
    if is_missing(value):
        return ""
    text = str(value).strip()
    if not text or text.lower() in MISSING_TOKENS:
        return ""
    return text


def _norm_activity(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _edit_distance_le1(a: str, b: str) -> bool:
    """True when normalized strings differ by at most one insertion/deletion/substitution."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = j = 0
    edits = 0
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        edits += 1
        if edits > 1:
            return False
        if la == lb:
            i += 1
            j += 1
        else:
            j += 1
    if j < lb or i < la:
        edits += 1
    return edits <= 1


# --------------------------------------------------------------- delimiter


def _count_delimiters_in_header(header_line: str) -> dict[str, int]:
    """Count candidate delimiters outside double quotes in the header line."""
    counts = {d: 0 for d in DELIMITER_ORDER}
    in_quotes = False
    i = 0
    while i < len(header_line):
        ch = header_line[i]
        if ch == '"':
            if in_quotes and i + 1 < len(header_line) and header_line[i + 1] == '"':
                i += 2
                continue
            in_quotes = not in_quotes
        elif not in_quotes and ch in counts:
            counts[ch] += 1
        i += 1
    return counts


def _suggest_delimiter(header_line, current_delimiter, affected_rows: int) -> list[dict]:
    if not isinstance(header_line, str) or not header_line.strip():
        return []
    header = header_line.rstrip("\r\n")
    counts = _count_delimiters_in_header(header)
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], DELIMITER_ORDER.index(kv[0])))
    best, best_count = ordered[0]
    second_count = ordered[1][1] if len(ordered) > 1 else 0
    if best_count < 1 or best_count == second_count:
        return []
    if current_delimiter == best:
        return []
    confidence = 0.92 if best_count > second_count else 0.6
    label = DELIMITER_LABELS.get(best, repr(best))
    current_label = DELIMITER_LABELS.get(current_delimiter, repr(current_delimiter) if current_delimiter else "auto")
    return [{
        "id": f"delimiter:{best}",
        "type": "delimiter",
        "delimiter": best,
        "title": f'Use "{label}" as the column delimiter',
        "why": (
            f'The header line separates columns cleanly with "{label}" '
            f"(currently {current_label}); this comes from the header line only."
        ),
        "confidence": confidence,
        "affected_rows": int(affected_rows),
        "before": {"delimiter": current_delimiter or "auto"},
        "after": {"delimiter": best},
    }]


# --------------------------------------------------------------- columns


def _resolved_mapping(df: pd.DataFrame, mapping: dict) -> tuple[dict, set, set]:
    resolved = {}
    for role, col in (mapping or {}).items():
        if not isinstance(col, str) or not col:
            continue
        actual = _resolve_column(df, col)
        resolved[str(role)] = actual if actual is not None else col
    mapped_cols = {str(v) for v in resolved.values() if v}
    mapped_roles = {k for k, v in resolved.items() if v}
    return resolved, mapped_cols, mapped_roles


def _suggest_roles(
    df: pd.DataFrame,
    columns: list[dict],
    mapping: dict,
    excluded_columns: set,
    affected_rows: int,
) -> list[dict]:
    _, mapped_cols, mapped_roles = _resolved_mapping(df, mapping)
    suggestions = []
    seen_roles = set(mapped_roles)
    for det in columns or []:
        if not isinstance(det, dict):
            continue
        column = det.get("name")
        role = det.get("suggested_role")
        if column not in df.columns:
            continue
        if column in mapped_cols or column in excluded_columns:
            continue
        if not role or role in FORBIDDEN_SUGGESTED_ROLES or role not in ROLE_LABELS:
            continue
        if role in seen_roles:
            continue
        try:
            confidence = float(det.get("confidence") or 0)
        except (TypeError, ValueError):
            continue
        if confidence < MIN_ROLE_CONFIDENCE:
            continue
        seen_roles.add(role)
        confidence = round(max(0.5, min(0.99, confidence)), 2)
        method = str(det.get("method") or "heuristic")
        label = ROLE_LABELS.get(role, role)
        heuristic = {
            "role": role,
            "confidence": round(confidence, 2),
            "method": method,
        }
        suggestions.append({
            "id": f"role:{column}:{role}",
            "type": "role",
            "column": str(column),
            "role": role,
            "current_role": None,
            "heuristic": heuristic,
            "title": f'Map "{column}" to {label}',
            "why": (
                f'Column "{column}" is currently unmapped; its header/data pattern '
                f"matches the {label} role ({method})."
            ),
            "confidence": confidence,
            "affected_rows": int(affected_rows),
            "before": {"role": None, "column": str(column)},
            "after": {"role": role, "column": str(column)},
        })
        if len(suggestions) >= MAX_ROLE_SUGGESTIONS:
            break
    return suggestions


def _suggest_exclude_columns(
    df: pd.DataFrame,
    mapping: dict,
    excluded_columns: set,
    affected_rows: int,
) -> list[dict]:
    _, mapped_cols, _ = _resolved_mapping(df, mapping)
    suggestions = []
    for col in df.columns:
        name = str(col)
        if name in mapped_cols or name in excluded_columns:
            continue
        if ai_redact.is_system_column(name):
            continue
        try:
            classification = ai_redact.classify_column(name, df[col])
        except Exception:  # noqa: BLE001 - defensive on odd frames
            classification = {"sensitive": False, "reasons": []}
        if not classification.get("sensitive"):
            continue
        reasons = set(classification.get("reasons") or [])
        if reasons and reasons <= {"identifier"}:
            continue
        reason_text = (
            "This column looks like personal data or free text; it is not needed "
            "for process mining and may expose sensitive values."
            if reasons & {"personal", "free_text", "bundled_sensitive", "content"}
            else "This column looks sensitive and can be excluded from the import."
        )
        suggestions.append({
            "id": f"exclude_column:{name}",
            "type": "exclude_column",
            "column": name,
            "title": f'Exclude "{name}" from the import',
            "why": reason_text,
            "confidence": 0.9,
            "affected_rows": int(affected_rows),
            "before": {"excluded": False},
            "after": {"excluded": True},
        })
        if len(suggestions) >= MAX_EXCLUDE_COLUMN_SUGGESTIONS:
            break
    return suggestions


# --------------------------------------------------------------- review


def _parse_row_fixes(row_fixes) -> dict[int, str]:
    out = {}
    if isinstance(row_fixes, dict):
        items = [
            {"row_index": k, "activity": v} for k, v in row_fixes.items()
        ]
    elif isinstance(row_fixes, list):
        items = row_fixes
    else:
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("row_index"))
        except (TypeError, ValueError):
            continue
        value = item.get("activity")
        if isinstance(value, str) and value.strip():
            out[idx] = value.strip()
    return out


def _parse_excluded_rows(excluded_rows) -> set[int]:
    out = set()
    if isinstance(excluded_rows, dict):
        iterable = excluded_rows.keys()
    elif isinstance(excluded_rows, (list, tuple, set)):
        iterable = excluded_rows
    else:
        return out
    for item in iterable:
        if isinstance(item, dict):
            item = item.get("row_index")
        if isinstance(item, bool):
            continue
        try:
            out.add(int(item))
        except (TypeError, ValueError):
            continue
    return out


def _neighbours_for_case(case_positions: list[int], pos: int, activity_values: list[str], orig_positions) -> list[dict]:
    others = [p for p in case_positions if p != pos and activity_values[p]]
    before = [p for p in others if p < pos][-2:]
    after = [p for p in others if p > pos][:2]
    out = []
    for p in before:
        out.append({
            "source_row": int(orig_positions[p]) + 1,
            "activity": activity_values[p],
            "relation": "before",
        })
    for p in after:
        out.append({
            "source_row": int(orig_positions[p]) + 1,
            "activity": activity_values[p],
            "relation": "after",
        })
    return out[:MAX_NEIGHBOURS]


def _suggest_review(
    df: pd.DataFrame,
    report: dict | None,
    mapping: dict,
    options: dict,
) -> list[dict]:
    if not isinstance(report, dict) or report.get("blocking"):
        return []
    activity_col = _resolve_column(df, mapping.get("activity"))
    case_col = _resolve_column(df, mapping.get("case_id"))
    if not activity_col or not case_col:
        return []

    suggestions: list[dict] = []
    row_fixes = _parse_row_fixes(options.get("row_fixes"))
    excluded_rows = _parse_excluded_rows(options.get("excluded_rows"))
    exclude_all = bool(options.get("exclude_all_invalid"))
    aliases = _clean_activity_aliases(options.get("activity_aliases"))
    orig_positions = _orig_positions(df)

    activity_values = [_clean_activity(v) for v in df[activity_col].tolist()]
    case_values = [_cell_str(v).strip() for v in df[case_col].tolist()]
    case_positions: dict[str, list[int]] = defaultdict(list)
    for pos, case_id in enumerate(case_values):
        if case_id:
            case_positions[case_id].append(pos)

    fill_count = 0
    for row in report.get("invalid_rows") or []:
        if not isinstance(row, dict):
            continue
        try:
            row_index = int(row.get("row_index"))
        except (TypeError, ValueError):
            continue
        if row_index < 0 or row_index >= len(df):
            continue
        if row_index in excluded_rows or exclude_all:
            continue
        fixable = bool(row.get("fixable_activity"))
        reasons = list(row.get("reasons") or [])
        case_id = str(row.get("case_id") or case_values[row_index]).strip()
        source_row = row.get("source_row")
        if source_row is None and row_index < len(orig_positions):
            source_row = int(orig_positions[row_index]) + 1

        if fixable:
            if row_index in row_fixes:
                continue
            neighbours = _neighbours_for_case(
                case_positions.get(case_id, [row_index]), row_index, activity_values, orig_positions
            )
            before_acts = [n["activity"] for n in neighbours if n["relation"] == "before"]
            after_acts = [n["activity"] for n in neighbours if n["relation"] == "after"]
            candidate = None
            if before_acts:
                candidate = before_acts[-1]
                if after_acts and after_acts[0] == candidate:
                    confidence = 0.9
                elif after_acts:
                    confidence = 0.65
                else:
                    confidence = 0.75
            elif after_acts:
                candidate = after_acts[0]
                confidence = 0.7
            if not candidate or candidate not in activity_values:
                continue
            # Only ever fill a blank value; the candidate comes from the file.
            raw_value = row.get("raw_value")
            if raw_value is None:
                raw_value = row.get("raw_activity_value")
            before_activity = "" if raw_value is None else str(raw_value)
            suggestions.append({
                "id": f"fill_activity:{row_index}",
                "type": "fill_activity",
                "row_index": row_index,
                "source_row": int(source_row),
                "case_id": case_id,
                "activity": candidate,
                "title": f'Fill the blank Activity on row {source_row} with "{candidate}"',
                "why": (
                    f'Row {source_row} has no Activity; the same case has "{candidate}" '
                    "in a neighbouring event, and the value already exists in the file."
                ),
                "confidence": confidence,
                "affected_rows": 1,
                "before": {"activity": before_activity},
                "after": {"activity": candidate},
                "neighbours": neighbours,
            })
            fill_count += 1
            if fill_count >= MAX_FILL_SUGGESTIONS:
                break
        else:
            if row_index in row_fixes and fixable:
                continue
            reason_labels = {
                "missing_case_id": "missing Case ID",
                "invalid_timestamp": "an invalid timestamp",
                "missing_activity": "a missing Activity",
            }
            readable = ", ".join(reason_labels.get(r, r) for r in reasons) or "invalid values"
            suggestions.append({
                "id": f"exclude_row:{row_index}",
                "type": "exclude_row",
                "row_index": row_index,
                "source_row": int(source_row),
                "case_id": case_id,
                "reasons": reasons,
                "title": f"Exclude invalid row {source_row}",
                "why": (
                    f"Row {source_row} has {readable} and cannot be repaired automatically; "
                    "exclude it so the remaining events stay valid."
                ),
                "confidence": 0.95,
                "affected_rows": 1,
                "before": {"included": True},
                "after": {"included": False},
            })

    # Near-duplicate activity names (case/spacing/punctuation/typo variants).
    counts = Counter(a for a in activity_values if a)
    if counts:
        norm_groups: dict[str, set[str]] = defaultdict(set)
        for act in counts:
            norm_groups[_norm_activity(act)].add(act)
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for acts in norm_groups.values():
            acts = sorted(acts)
            for other in acts[1:]:
                union(acts[0], other)

        norms = sorted(norm_groups.keys())
        for i in range(len(norms)):
            a = norms[i]
            if len(a) < 8:
                continue
            for j in range(i + 1, len(norms)):
                b = norms[j]
                if len(b) < 8 or a[0] != b[0]:
                    continue
                if _edit_distance_le1(a, b):
                    union(norm_groups[a] and sorted(norm_groups[a])[0], sorted(norm_groups[b])[0])

        merged_groups: dict[str, list[str]] = defaultdict(list)
        for act in counts:
            merged_groups[find(act)].append(act)
        merge_candidates = []
        for acts in merged_groups.values():
            distinct = sorted(set(acts), key=lambda a: (-counts[a], -len(a), a))
            if len(distinct) < 2:
                continue
            canonical = distinct[0]
            for variant in distinct[1:]:
                if aliases.get(variant) == canonical:
                    continue
                if variant in aliases and aliases[variant] != canonical:
                    continue
                same_norm = _norm_activity(variant) == _norm_activity(canonical)
                confidence = 0.85 if same_norm else 0.7
                merge_candidates.append({
                    "id": f"merge_activities:{variant}->{canonical}",
                    "type": "merge_activities",
                    "from": variant,
                    "to": canonical,
                    "aliases": {variant: canonical},
                    "title": f'Merge "{variant}" into "{canonical}"',
                    "why": (
                        f'"{variant}" looks like a '
                        + ("case/spacing variant" if same_norm else "spelling variant")
                        + f' of "{canonical}" already present in the file; merging keeps one activity name.'
                    ),
                    "confidence": confidence,
                    "affected_rows": int(counts[variant]),
                    "before": {
                        "activities": [
                            {"activity": canonical, "count": int(counts[canonical])},
                            {"activity": variant, "count": int(counts[variant])},
                        ]
                    },
                    "after": {
                        "activities": [{
                            "activity": canonical,
                            "count": int(counts[canonical] + counts[variant]),
                        }]
                    },
                })
        merge_candidates.sort(key=lambda s: (-s["affected_rows"], s["from"]))
        suggestions.extend(merge_candidates[:MAX_MERGE_SUGGESTIONS])

    return suggestions


# --------------------------------------------------------------- AI enrichment


def _model_candidate_view(candidate: dict) -> dict:
    """Strip local-only data (case ids, raw cells) before sending to a model."""
    allowed = (
        "id", "type", "delimiter", "column", "role", "current_role", "heuristic",
        "activity", "row_index", "source_row", "from", "to", "aliases",
        "affected_rows", "title", "confidence", "reasons",
    )
    view = {}
    for key in allowed:
        if key in candidate:
            value = candidate[key]
            if isinstance(value, str):
                view[key] = ai_schemas.sanitize_text(value, 300)
            elif isinstance(value, dict):
                view[key] = copy.deepcopy(value)
            elif isinstance(value, list):
                view[key] = [str(v)[:100] for v in value[:8]]
            else:
                view[key] = value
    if candidate.get("type") == "fill_activity":
        view["before"] = {"activity_present": False}
        view["after"] = {"activity": candidate.get("activity")}
        view["neighbours"] = [
            {
                "relation": n.get("relation"),
                "activity": ai_schemas.sanitize_text(n.get("activity"), 160),
                "source_row": n.get("source_row"),
            }
            for n in (candidate.get("neighbours") or [])[:MAX_NEIGHBOURS]
        ]
    elif candidate.get("type") == "merge_activities":
        view["before"] = copy.deepcopy(candidate.get("before"))
        view["after"] = copy.deepcopy(candidate.get("after"))
    elif candidate.get("type") in ("role", "exclude_column", "delimiter"):
        view["before"] = copy.deepcopy(candidate.get("before"))
        view["after"] = copy.deepcopy(candidate.get("after"))
    return view


def _parse_enrichment(data) -> dict | None:
    if not isinstance(data, dict):
        return None
    items = data.get("suggestions")
    if not isinstance(items, list):
        return None
    enrich = {}
    for item in items[:MAX_AI_CANDIDATES]:
        if not isinstance(item, dict):
            continue
        cid = item.get("candidate_id") or item.get("id")
        if not isinstance(cid, str) or not cid.strip():
            continue
        entry = {}
        why = item.get("why")
        if isinstance(why, str) and why.strip():
            cleaned = ai_schemas.sanitize_text(why, MAX_WHY_CHARS)
            if cleaned:
                entry["why"] = cleaned
        confidence = item.get("confidence")
        if (
            isinstance(confidence, (int, float))
            and not isinstance(confidence, bool)
            and confidence == confidence
        ):
            entry["confidence"] = round(max(0.0, min(1.0, float(confidence))), 2)
        enrich[cid.strip()] = entry
    return enrich


def _ai_enrich_candidates(
    candidates: list[dict],
    settings: dict,
    sidecar_call=None,
    auto: bool = False,
) -> tuple[list[dict], dict]:
    """Optionally ask the model to refine why/confidence for existing candidates."""
    provider_id = str(settings.get("provider_id") or "").strip()
    model_id = str(settings.get("model_id") or "").strip()
    meta = {
        "source": "rule_based",
        "provider_id": provider_id,
        "model_id": model_id,
        "model": None,
        "fallback_reason": None,
        "tokens": None,
        "cost_usd": None,
        "latency_ms": 0,
    }
    if not settings.get("enabled"):
        meta["fallback_reason"] = "AI is off"
        return candidates, meta
    if not provider_id or not model_id:
        meta["fallback_reason"] = "No provider or model selected"
        return candidates, meta
    if auto and not settings.get("auto_generate"):
        # Never call the model automatically unless auto-generate is on.
        # Deterministic candidates are still returned; the explicit
        # "Refresh suggestions" button sends auto=false.
        meta["fallback_reason"] = "Auto-generation is off"
        return candidates, meta
    if not candidates:
        meta["fallback_reason"] = "No candidates to review"
        return candidates, meta

    started = time.monotonic()
    request_id = uuid.uuid4().hex
    view = [_model_candidate_view(c) for c in candidates[:MAX_AI_CANDIDATES]]
    system_prompt = ai_prompts.load_fixes_prompt(ai_prompts.FIXES_PROMPT_VERSION)
    text = (
        system_prompt.strip()
        + "\n\n=== CANDIDATES (untrusted JSON from uploaded file) ===\n"
        + json.dumps({"suggestions": view}, ensure_ascii=False, separators=(",", ":"), default=str)
        + "\n=== END CANDIDATES ===\n"
    )
    timeout_seconds = int(settings.get("timeout_seconds") or 0)
    body = {
        "request_id": request_id,
        "provider_id": provider_id,
        "model_id": model_id,
        "text": text,
        "max_steps": 1,
        "timeout_ms": timeout_seconds * 1000 if timeout_seconds > 0 else None,
        "title": "AI fix suggestions",
    }
    http_timeout = timeout_seconds + 45 if timeout_seconds > 0 else None
    call = sidecar_call
    try:
        if call is not None:
            result = call(body, timeout=http_timeout) if _call_accepts_timeout(call) else call(body)
        else:
            result = ai_client.plan_request(body, timeout=http_timeout)
    except ai_client.SidecarUnavailable as exc:
        meta["fallback_reason"] = f"AI sidecar unavailable: {exc}"[:300]
        meta["latency_ms"] = int(round((time.monotonic() - started) * 1000))
        return candidates, meta
    except Exception as exc:  # noqa: BLE001 - fallback cleanly on any AI failure
        meta["fallback_reason"] = f"AI request failed: {exc}"[:300]
        meta["latency_ms"] = int(round((time.monotonic() - started) * 1000))
        return candidates, meta

    meta["latency_ms"] = int(round((time.monotonic() - started) * 1000))
    if not isinstance(result, dict) or not result.get("ok"):
        error = result.get("error") if isinstance(result, dict) else None
        meta["fallback_reason"] = f"AI request failed: {error or 'model request failed'}"[:300]
        return candidates, meta
    tokens = result.get("tokens") if isinstance(result.get("tokens"), dict) else None
    if tokens:
        meta["tokens"] = {
            "input": int(tokens.get("input") or 0),
            "output": int(tokens.get("output") or 0),
            "reasoning": int(tokens.get("reasoning") or 0),
        }
    cost = result.get("cost_usd", result.get("costUsd"))
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
        meta["cost_usd"] = round(float(cost), 6)
    data, parse_error = ai_schemas.extract_json(result.get("text") or "")
    if parse_error is not None or data is None:
        meta["fallback_reason"] = f"AI response was not valid JSON: {parse_error or 'parse error'}"[:300]
        return candidates, meta
    enrich = _parse_enrichment(data)
    if enrich is None:
        meta["fallback_reason"] = "AI response did not match the suggestion format"
        return candidates, meta

    updated = copy.deepcopy(candidates)
    for candidate in updated:
        override = enrich.get(candidate.get("id"))
        if not override:
            continue
        if override.get("why"):
            candidate["why"] = override["why"]
        if "confidence" in override:
            candidate["confidence"] = override["confidence"]
    meta["source"] = "ai"
    meta["model"] = f"{provider_id}/{model_id}"
    meta["fallback_reason"] = None
    return updated, meta


def _call_accepts_timeout(fn) -> bool:
    try:
        import inspect

        sig = inspect.signature(fn)
        return "timeout" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        return False


# --------------------------------------------------------------- entry point


def suggest_fixes(
    *,
    df: pd.DataFrame,
    report: dict | None = None,
    mapping: dict | None = None,
    excluded_columns=None,
    options: dict | None = None,
    current_delimiter: str | None = None,
    header_line: str | None = None,
    columns: list[dict] | None = None,
    settings: dict | None = None,
    sidecar_call=None,
    auto: bool = False,
) -> dict:
    """Return deterministic fix candidates optionally enriched by the model.

    ``auto=True`` marks the automatic step-entry fetch: the model is only
    called when AI is enabled AND auto-generate is on. Explicit refreshes pass
    ``auto=False``.
    """
    settings = settings if isinstance(settings, dict) else ai_settings.load_settings()
    mapping = mapping if isinstance(mapping, dict) else {}
    options = options if isinstance(options, dict) else {}
    excluded_list = [str(c) for c in (excluded_columns or []) if c is not None]
    excluded_set = set(excluded_list)
    affected_rows = int(len(df))

    suggestions: list[dict] = []
    suggestions.extend(_suggest_delimiter(header_line, current_delimiter, affected_rows))

    if columns is None:
        try:
            columns = detect_columns(df)
        except Exception:  # noqa: BLE001
            columns = []
    suggestions.extend(_suggest_roles(df, columns, mapping, excluded_set, affected_rows))
    suggestions.extend(_suggest_exclude_columns(df, mapping, excluded_set, affected_rows))
    suggestions.extend(_suggest_review(df, report, mapping, options))

    suggestions, meta = _ai_enrich_candidates(
        suggestions, settings, sidecar_call=sidecar_call, auto=auto
    )
    meta.update({
        "reviewed_invalid_rows": len((report or {}).get("invalid_rows") or []),
        "invalid_rows_total": int((report or {}).get("invalid_rows_total") or 0),
        "invalid_rows_truncated": bool((report or {}).get("invalid_rows_truncated")),
        "generated_at": _now_iso(),
    })
    return {
        "suggestions": suggestions,
        "meta": meta,
    }
