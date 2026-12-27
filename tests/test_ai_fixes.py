"""Phase 4 tests: deterministic fix candidates, constraints and AI enrichment."""

import json
import os
import unittest
from unittest import mock

import pandas as pd

from ai import fixes as ai_fixes
from ingestion import detect_columns, normalize, validate
from tests.fake_sidecar import FakeSidecar

MAPPING = {"case_id": "Case ID", "activity": "Event", "timestamp": "Timestamp"}
AI_OFF = {"enabled": False, "provider_id": "", "model_id": ""}


def _review_df():
    return pd.DataFrame([
        {"Case ID": "C1", "Event": "A", "Timestamp": "2024-01-01 09:00"},
        {"Case ID": "C1", "Event": " ", "Timestamp": "2024-01-01 10:00"},
        {"Case ID": "C1", "Event": "B", "Timestamp": "2024-01-01 11:00"},
        {"Case ID": "C1", "Event": "A", "Timestamp": "2024-01-01 12:00"},
        {"Case ID": "C1", "Event": "B", "Timestamp": "2024-01-01 13:00"},
        {"Case ID": "C2", "Event": "A", "Timestamp": "2024-01-01 09:00"},
        {"Case ID": "C2", "Event": "A", "Timestamp": "not-a-date"},
        {"Case ID": " ", "Event": "A", "Timestamp": "2024-01-01 10:00"},
        {"Case ID": "C3", "Event": "A", "Timestamp": "2024-01-01 09:00"},
        {"Case ID": "C3", "Event": "B", "Timestamp": "2024-01-01 10:00"},
    ])


class DelimiterSuggestionTest(unittest.TestCase):
    def test_delimiter_from_header_line_only(self):
        df = pd.DataFrame({"a;b;c": ["1"], "d": ["2"]})
        result = ai_fixes.suggest_fixes(
            df=df,
            mapping={},
            current_delimiter=",",
            header_line="Case ID;Event;Timestamp",
            columns=[],
            settings=AI_OFF,
        )
        delimiter = [s for s in result["suggestions"] if s["type"] == "delimiter"]
        self.assertEqual(len(delimiter), 1)
        item = delimiter[0]
        self.assertEqual(item["delimiter"], ";")
        self.assertEqual(item["before"], {"delimiter": ","})
        self.assertEqual(item["after"], {"delimiter": ";"})
        self.assertGreater(item["confidence"], 0.8)
        self.assertEqual(item["affected_rows"], 1)

    def test_no_delimiter_suggestion_when_current_matches_or_ambiguous(self):
        df = pd.DataFrame({"a": ["1"]})
        same = ai_fixes.suggest_fixes(
            df=df, mapping={}, current_delimiter=",",
            header_line="Case ID,Event,Timestamp", columns=[], settings=AI_OFF,
        )
        self.assertFalse([s for s in same["suggestions"] if s["type"] == "delimiter"])
        ambiguous = ai_fixes.suggest_fixes(
            df=df, mapping={}, current_delimiter="|",
            header_line="a,b;c", columns=[], settings=AI_OFF,
        )
        self.assertFalse([s for s in ambiguous["suggestions"] if s["type"] == "delimiter"])
        quoted = ai_fixes.suggest_fixes(
            df=df, mapping={}, current_delimiter=",",
            header_line='"a;b",c,d', columns=[], settings=AI_OFF,
        )
        # Semicolon is inside quotes, so comma is the only delimiter.
        self.assertFalse([s for s in quoted["suggestions"] if s["type"] == "delimiter"])


class MappingSuggestionTest(unittest.TestCase):
    def test_role_and_exclude_column_suggestions(self):
        df = pd.DataFrame([
            {"Case ID": "C1", "Event": "A", "Timestamp": "2024-01-01 09:00",
             "Assigned To": "Alice", "Reporter": "Zelda Reporterton",
             "Short Description": "A long free text description of the problem",
             "Priority": "High"},
            {"Case ID": "C2", "Event": "B", "Timestamp": "2024-01-01 10:00",
             "Assigned To": "Bob", "Reporter": "Yusuf Resolvovich",
             "Short Description": "Another long free text description here",
             "Priority": "Low"},
        ])
        columns = detect_columns(df)
        result = ai_fixes.suggest_fixes(
            df=df, report=None, mapping=dict(MAPPING),
            columns=columns, settings=AI_OFF,
        )
        suggestions = result["suggestions"]
        roles = [s for s in suggestions if s["type"] == "role"]
        self.assertTrue(any(s["column"] == "Assigned To" and s["role"] == "resource" for s in roles))
        for item in roles:
            self.assertIn(item["column"], df.columns)
            self.assertNotIn(item["role"], {"case_id", "timestamp"})
            self.assertEqual(item["current_role"], None)
            self.assertIn("heuristic", item)
            self.assertIn("before", item)
            self.assertIn("after", item)

        excludes = {s["column"] for s in suggestions if s["type"] == "exclude_column"}
        self.assertIn("Reporter", excludes)
        self.assertIn("Short Description", excludes)
        self.assertNotIn("Priority", excludes)
        self.assertNotIn("Assigned To", excludes)
        for item in suggestions:
            if item["type"] == "exclude_column":
                self.assertEqual(item["before"], {"excluded": False})
                self.assertEqual(item["after"], {"excluded": True})

    def test_mapped_or_excluded_columns_are_not_suggested_again(self):
        df = pd.DataFrame([
            {"Case ID": "C1", "Event": "A", "Timestamp": "2024-01-01 09:00",
             "Assigned To": "Alice", "Reporter": "Zelda Reporterton",
             "Priority": "High"},
            {"Case ID": "C2", "Event": "B", "Timestamp": "2024-01-01 10:00",
             "Assigned To": "Bob", "Reporter": "Yusuf Resolvovich",
             "Priority": "Low"},
        ])
        columns = detect_columns(df)
        mapping = {**MAPPING, "resource": "Assigned To"}
        result = ai_fixes.suggest_fixes(
            df=df, report=None, mapping=mapping,
            excluded_columns=["Reporter"], columns=columns, settings=AI_OFF,
        )
        self.assertFalse(any(
            s["type"] == "role" and s["column"] == "Assigned To"
            for s in result["suggestions"]
        ))
        self.assertFalse(any(
            s["type"] == "exclude_column" and s["column"] == "Reporter"
            for s in result["suggestions"]
        ))

    def test_unknown_column_is_never_suggested(self):
        df = pd.DataFrame([
            {"Case ID": "C1", "Event": "A", "Timestamp": "2024-01-01 09:00"},
        ])
        columns = [{
            "name": "Ghost Column", "suggested_role": "resource",
            "confidence": 0.95, "method": "header",
        }]
        result = ai_fixes.suggest_fixes(
            df=df, report=None, mapping={}, columns=columns, settings=AI_OFF,
        )
        self.assertFalse(any(
            s.get("column") == "Ghost Column" for s in result["suggestions"]
        ))


class ReviewSuggestionTest(unittest.TestCase):
    def test_fill_blank_activity_and_exclude_unfixable_rows(self):
        df = _review_df()
        report = validate(df, MAPPING)
        result = ai_fixes.suggest_fixes(
            df=df, report=report, mapping=dict(MAPPING), columns=[], settings=AI_OFF,
        )
        suggestions = result["suggestions"]
        fills = [s for s in suggestions if s["type"] == "fill_activity"]
        self.assertEqual(len(fills), 1)
        fill = fills[0]
        self.assertEqual(fill["row_index"], 1)
        self.assertEqual(fill["source_row"], 2)
        self.assertEqual(fill["case_id"], "C1")
        self.assertEqual(fill["activity"], "A")  # previous neighbour
        self.assertEqual(fill["after"], {"activity": "A"})
        self.assertEqual(fill["before"], {"activity": " "})
        self.assertEqual(fill["affected_rows"], 1)
        self.assertTrue(fill["neighbours"])
        self.assertIn({"source_row": 1, "activity": "A", "relation": "before"}, fill["neighbours"])
        self.assertIn({"source_row": 3, "activity": "B", "relation": "after"}, fill["neighbours"])

        # The suggested value already exists in the file (never invented).
        file_values = {str(v).strip() for v in df["Event"] if str(v).strip()}
        self.assertIn(fill["activity"], file_values)

        excludes = [s for s in suggestions if s["type"] == "exclude_row"]
        excluded_indexes = {s["row_index"] for s in excludes}
        self.assertEqual(excluded_indexes, {6, 7})  # invalid timestamp + missing case
        self.assertNotIn(1, excluded_indexes)       # fixable row is not suggested for exclusion
        for item in excludes:
            self.assertEqual(item["affected_rows"], 1)
            self.assertEqual(item["before"], {"included": True})
            self.assertEqual(item["after"], {"included": False})
            self.assertTrue(item["reasons"])

        meta = result["meta"]
        self.assertEqual(meta["reviewed_invalid_rows"], 3)
        self.assertEqual(meta["invalid_rows_total"], 3)
        self.assertFalse(meta["invalid_rows_truncated"])
        self.assertEqual(meta["source"], "rule_based")

    def test_no_fill_when_no_neighbour_activity_exists(self):
        df = pd.DataFrame([
            {"Case ID": "C9", "Event": " ", "Timestamp": "2024-01-01 09:00"},
        ])
        report = validate(df, MAPPING)
        result = ai_fixes.suggest_fixes(
            df=df, report=report, mapping=dict(MAPPING), columns=[], settings=AI_OFF,
        )
        self.assertFalse([s for s in result["suggestions"] if s["type"] == "fill_activity"])
        # A fixable row is never suggested for exclusion.
        self.assertFalse([s for s in result["suggestions"] if s["type"] == "exclude_row"])

    def test_already_fixed_or_excluded_rows_are_skipped(self):
        df = _review_df()
        report = validate(df, MAPPING)
        result = ai_fixes.suggest_fixes(
            df=df, report=report, mapping=dict(MAPPING), columns=[],
            options={
                "row_fixes": [{"row_index": 1, "activity": "B"}],
                "excluded_rows": [6],
            },
            settings=AI_OFF,
        )
        suggestions = result["suggestions"]
        self.assertFalse([
            s for s in suggestions
            if s["type"] == "fill_activity" and s["row_index"] == 1
        ])
        self.assertFalse([
            s for s in suggestions
            if s["type"] == "exclude_row" and s["row_index"] == 6
        ])
        self.assertTrue([
            s for s in suggestions
            if s["type"] == "exclude_row" and s["row_index"] == 7
        ])

    def test_invalid_timestamp_row_never_gets_fill_suggestion(self):
        df = pd.DataFrame([
            {"Case ID": "C1", "Event": "A", "Timestamp": "2024-01-01 09:00"},
            {"Case ID": "C1", "Event": "", "Timestamp": "bad"},
        ])
        report = validate(df, MAPPING)
        result = ai_fixes.suggest_fixes(
            df=df, report=report, mapping=dict(MAPPING), columns=[], settings=AI_OFF,
        )
        self.assertFalse([s for s in result["suggestions"] if s["type"] == "fill_activity"])
        excludes = [s for s in result["suggestions"] if s["type"] == "exclude_row"]
        self.assertEqual([s["row_index"] for s in excludes], [1])
        self.assertIn("invalid_timestamp", excludes[0]["reasons"])

    def test_merge_near_duplicate_activities_and_apply_aliases(self):
        rows = []
        for i in range(5):
            rows.append({"Case ID": f"C{i}", "Event": "Review Case", "Timestamp": "2024-01-01 09:00"})
        for i in range(2):
            rows.append({"Case ID": f"D{i}", "Event": "review case", "Timestamp": "2024-01-01 09:00"})
        rows.append({"Case ID": "E1", "Event": "Review  Case", "Timestamp": "2024-01-01 09:00"})
        for i in range(4):
            rows.append({"Case ID": f"F{i}", "Event": "Investigation", "Timestamp": "2024-01-01 09:00"})
        rows.append({"Case ID": "G1", "Event": "Investigaton", "Timestamp": "2024-01-01 09:00"})
        rows.append({"Case ID": "H1", "Event": "Approved", "Timestamp": "2024-01-01 09:00"})
        df = pd.DataFrame(rows)
        report = validate(df, MAPPING)
        result = ai_fixes.suggest_fixes(
            df=df, report=report, mapping=dict(MAPPING), columns=[], settings=AI_OFF,
        )
        merges = [s for s in result["suggestions"] if s["type"] == "merge_activities"]
        by_pair = {(s["from"], s["to"]): s for s in merges}
        self.assertIn(("review case", "Review Case"), by_pair)
        self.assertIn(("Review  Case", "Review Case"), by_pair)
        self.assertIn(("Investigaton", "Investigation"), by_pair)
        first = by_pair[("review case", "Review Case")]
        self.assertEqual(first["aliases"], {"review case": "Review Case"})
        self.assertEqual(first["affected_rows"], 2)
        self.assertEqual(first["before"]["activities"], [
            {"activity": "Review Case", "count": 5},
            {"activity": "review case", "count": 2},
        ])
        self.assertEqual(first["after"]["activities"], [
            {"activity": "Review Case", "count": 7},
        ])
        # Never suggest merging unrelated activities or a name not in the file.
        for s in merges:
            self.assertIn(s["from"], set(df["Event"]))
            self.assertIn(s["to"], set(df["Event"]))

        aliases = {s["from"]: s["to"] for s in merges}
        merged_report = validate(df, MAPPING, activity_aliases=aliases)
        self.assertEqual(merged_report["stats"]["unique_activities"], 3)  # Review Case, Investigation, Approved
        self.assertEqual(report["stats"]["unique_activities"], 6)
        restored = validate(df, MAPPING)
        self.assertEqual(restored["stats"]["unique_activities"], 6)
        normalized = normalize(df, MAPPING, activity_aliases=aliases)
        self.assertEqual(
            sorted(normalized["concept:name"].unique().tolist()),
            ["Approved", "Investigation", "Review Case"],
        )
        self.assertEqual(df["Event"].tolist(), [r["Event"] for r in rows])  # input untouched

    def test_already_applied_merge_alias_is_skipped(self):
        df = pd.DataFrame([
            {"Case ID": "C1", "Event": "Review Case", "Timestamp": "2024-01-01 09:00"},
            {"Case ID": "C2", "Event": "review case", "Timestamp": "2024-01-01 09:00"},
        ])
        report = validate(df, MAPPING)
        result = ai_fixes.suggest_fixes(
            df=df, report=report, mapping=dict(MAPPING), columns=[],
            options={"activity_aliases": {"review case": "Review Case"}},
            settings=AI_OFF,
        )
        self.assertFalse([s for s in result["suggestions"] if s["type"] == "merge_activities"])


class ScriptedPlanHandler:
    """Minimal fake sidecar handler returning a valid fix-enrichment response."""

    def __init__(self):
        self.plan_calls = []

    def __call__(self, call):
        if call.method == "POST" and call.path == "/plan":
            self.plan_calls.append(call.body)
            return 200, {
                "ok": True,
                "text": json.dumps({"suggestions": []}),
                "tokens": {"input": 1, "output": 1},
                "cost_usd": 0,
            }
        return 404, {"error": "Not found"}


class FixAiEnrichmentTest(unittest.TestCase):
    def _settings(self, url=None):
        settings = {"enabled": True, "provider_id": "fake", "model_id": "model",
                    "timeout_seconds": 0, "max_agent_steps": 8}
        return settings

    def test_ai_only_rewrites_why_and_confidence_for_existing_candidates(self):
        df = _review_df()
        report = validate(df, MAPPING)
        base = ai_fixes.suggest_fixes(
            df=df, report=report, mapping=dict(MAPPING), columns=[], settings=AI_OFF,
        )
        fill = next(s for s in base["suggestions"] if s["type"] == "fill_activity")
        captured = {}

        def handler(call):
            captured["body"] = call.body
            if call.method == "POST" and call.path == "/plan":
                return 200, {
                    "ok": True,
                    "text": json.dumps({
                        "suggestions": [
                            {
                                "candidate_id": fill["id"],
                                "why": "<b>Neighbouring event matches</b>",
                                "confidence": 0.77,
                            },
                            {"candidate_id": "invented", "why": "x", "confidence": 1},
                        ]
                    }),
                    "tokens": {"input": 10, "output": 5, "reasoning": 0},
                    "cost_usd": 0.0012,
                }
            return 404, {"error": "not found"}

        token = "test-token-fixes"
        with FakeSidecar(token=token, handler=handler) as sidecar:
            with mock.patch.dict(os.environ, {
                "AI_SIDECAR_URL": sidecar.base_url,
                "AI_SIDECAR_TOKEN": token,
            }):
                result = ai_fixes.suggest_fixes(
                    df=df, report=report, mapping=dict(MAPPING), columns=[],
                    settings=self._settings(),
                )
        self.assertEqual(result["meta"]["source"], "ai")
        self.assertEqual(result["meta"]["model"], "fake/model")
        self.assertIsNone(result["meta"]["fallback_reason"])
        self.assertEqual(result["meta"]["tokens"]["input"], 10)

        enriched = next(s for s in result["suggestions"] if s["id"] == fill["id"])
        self.assertEqual(enriched["why"], "Neighbouring event matches")
        self.assertEqual(enriched["confidence"], 0.77)
        # The model could not change the action, row, activity or type.
        for key in ("type", "row_index", "source_row", "activity", "before", "after", "neighbours"):
            self.assertEqual(enriched[key], fill[key])
        self.assertFalse(any(s["id"] == "invented" for s in result["suggestions"]))

        # Prompt never contains the raw case id or any raw cell values.
        prompt_text = captured["body"]["text"]
        self.assertNotIn("C1", prompt_text)
        self.assertNotIn("Zelda", prompt_text)
        self.assertIn(fill["id"], prompt_text)
        self.assertEqual(captured["body"]["tool_context"] if "tool_context" in captured["body"] else None, None)

    def test_invalid_ai_json_falls_back_to_rule_based_candidates(self):
        df = _review_df()
        report = validate(df, MAPPING)

        def handler(call):
            if call.method == "POST" and call.path == "/plan":
                return 200, {"ok": True, "text": "not json at all"}
            return 404, {"error": "not found"}

        token = "test-token-fixes-2"
        with FakeSidecar(token=token, handler=handler) as sidecar:
            with mock.patch.dict(os.environ, {
                "AI_SIDECAR_URL": sidecar.base_url,
                "AI_SIDECAR_TOKEN": token,
            }):
                result = ai_fixes.suggest_fixes(
                    df=df, report=report, mapping=dict(MAPPING), columns=[],
                    settings=self._settings(),
                )
        self.assertEqual(result["meta"]["source"], "rule_based")
        self.assertIn("not valid JSON", result["meta"]["fallback_reason"])
        self.assertEqual(result["meta"]["model"], None)
        fills = [s for s in result["suggestions"] if s["type"] == "fill_activity"]
        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0]["activity"], "A")

    def test_ai_off_never_calls_sidecar(self):
        df = _review_df()
        report = validate(df, MAPPING)
        with FakeSidecar(token="tok") as sidecar:
            with mock.patch.dict(os.environ, {
                "AI_SIDECAR_URL": sidecar.base_url,
                "AI_SIDECAR_TOKEN": "tok",
            }):
                result = ai_fixes.suggest_fixes(
                    df=df, report=report, mapping=dict(MAPPING), columns=[],
                    settings=AI_OFF,
                )
            self.assertEqual(sidecar.requests, [])
        self.assertEqual(result["meta"]["source"], "rule_based")
        self.assertEqual(result["meta"]["fallback_reason"], "AI is off")
        self.assertTrue(any(s["type"] == "fill_activity" for s in result["suggestions"]))

    def test_auto_fetch_never_calls_model_unless_auto_generate_on(self):
        df = _review_df()
        report = validate(df, MAPPING)
        handler = ScriptedPlanHandler()
        token = "tok-auto"
        with FakeSidecar(token=token, handler=handler) as sidecar:
            with mock.patch.dict(os.environ, {
                "AI_SIDECAR_URL": sidecar.base_url,
                "AI_SIDECAR_TOKEN": token,
            }):
                auto_off = dict(self._settings(), auto_generate=False)
                result = ai_fixes.suggest_fixes(
                    df=df, report=report, mapping=dict(MAPPING), columns=[],
                    settings=auto_off, auto=True,
                )
                self.assertEqual(result["meta"]["source"], "rule_based")
                self.assertEqual(result["meta"]["fallback_reason"], "Auto-generation is off")
                self.assertEqual(sidecar.requests, [])
                # Explicit refresh (auto=False) may call the model.
                explicit = ai_fixes.suggest_fixes(
                    df=df, report=report, mapping=dict(MAPPING), columns=[],
                    settings=auto_off, auto=False,
                )
                self.assertEqual(explicit["meta"]["source"], "ai")
                self.assertEqual(len(handler.plan_calls), 1)
                # With auto_generate on, the automatic fetch may call the model.
                auto_on = dict(self._settings(), auto_generate=True)
                auto_result = ai_fixes.suggest_fixes(
                    df=df, report=report, mapping=dict(MAPPING), columns=[],
                    settings=auto_on, auto=True,
                )
                self.assertEqual(auto_result["meta"]["source"], "ai")
                self.assertEqual(len(handler.plan_calls), 2)

    def test_sidecar_failure_falls_back(self):
        df = _review_df()
        report = validate(df, MAPPING)

        def handler(call):
            return 500, {"error": "provider exploded"}

        with FakeSidecar(token="tok", handler=handler) as sidecar:
            with mock.patch.dict(os.environ, {
                "AI_SIDECAR_URL": sidecar.base_url,
                "AI_SIDECAR_TOKEN": "tok",
            }):
                result = ai_fixes.suggest_fixes(
                    df=df, report=report, mapping=dict(MAPPING), columns=[],
                    settings=self._settings(),
                )
        self.assertEqual(result["meta"]["source"], "rule_based")
        self.assertIn("provider exploded", result["meta"]["fallback_reason"])
        self.assertTrue(any(s["type"] == "fill_activity" for s in result["suggestions"]))


if __name__ == "__main__":
    unittest.main()
