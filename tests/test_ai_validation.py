"""Tests for strict AI plan validation and prompt loading."""

import copy
import json
import sys
import types
import unittest
from unittest import mock

from ai import schemas
from ai.prompts import (
    PROMPT_VERSION,
    list_prompt_versions,
    load_prompt,
)
from ai.schemas import (
    clean_text,
    extract_json,
    sanitize_text,
    text_has_digits,
    validate_plan,
)

FACTS = [{"id": "f_wait_1"}, {"id": "f_var_1"}, {"id": "f_other"}]


def _valid_plan():
    return {
        "version": 1,
        "headline": "<b>Payment</b> handover dominates the waiting time",
        "summary": (
            "The slowest handover sits between order intake and payment "
            "settlement across most cases in the log."
        ),
        "charts": [
            {
                "id": "bottleneck", "rank": 2, "size": "full",
                "reason": "Shows the slowest handover",
            },
            {
                "id": "activity_frequency", "rank": 1, "size": "half",
                "reason": "Shows where work concentrates",
            },
        ],
        "hidden_charts": [
            {"id": "case_starts", "reason": "Starts look evenly spread in the log"},
            {"id": "case_duration", "reason": "Duration shape adds little to the story"},
        ],
        "highlights": [
            {
                "fact_id": "f_wait_1",
                "severity": "warn",
                "title": "Payment handover dominates waiting",
                "explanation": "The wait edge carries the largest total waiting time across cases.",
                "next_step": "Inspect the payment processing queue with the process owner.",
            },
            {
                "fact_id": "f_var_1",
                "severity": "info",
                "title": "Most cases follow the main path",
                "explanation": "The leading variant covers the majority of cases in the log.",
                "next_step": "Compare rare variants against the standard path.",
            },
        ],
        "diagram": {
            "performance": True,
            "frequency_labels": False,
            "hide_infrequent": True,
            "min_frequency": 2,
            "focus_refs": [
                "node:Order Received",
                "edge:Order Received -> Payment Processed",
            ],
        },
        "questions": ["Where do payment requests wait overnight?"],
        "caveats": ["The log covers a short observation window."],
    }


def _human_text_fields(plan):
    yield plan["headline"]
    yield plan["summary"]
    for chart in plan["charts"]:
        yield chart["reason"]
    for chart in plan["hidden_charts"]:
        yield chart["reason"]
    for highlight in plan["highlights"]:
        yield highlight["title"]
        yield highlight["explanation"]
        yield highlight["next_step"]
    for question in plan["questions"]:
        yield question
    for caveat in plan["caveats"]:
        yield caveat


def _fake_plan_module(chart_ids, eligibility):
    module = types.ModuleType("ai.plan")
    module.CHART_IDS = tuple(chart_ids)
    module.chart_eligibility = eligibility
    return module


class ExtractJsonTest(unittest.TestCase):
    def test_raw_and_fenced_objects(self):
        self.assertEqual(extract_json('{"a": 1}'), ({"a": 1}, None))
        self.assertEqual(extract_json('  \n{"a": 1}\n '), ({"a": 1}, None))
        for text in (
            '```json\n{"a": 1}\n```',
            '```\n{"a": 1}\n```',
            '```JSON\n{"a": 1}\n```',
            '  ```json\n{"a": 1}\n```  ',
            '```json {"a": 1} ```',
        ):
            with self.subTest(text=text):
                self.assertEqual(extract_json(text), ({"a": 1}, None))

    def test_rejects_prose_invalid_json_and_non_objects(self):
        cases = [
            "",
            "   ",
            "not json at all",
            'Here is the plan:\n{"a": 1}',
            '{"a": 1} and some trailing prose',
            '```json\n{"a": 1}\n```\nHope this helps',
            'Here:\n```json\n{"a": 1}\n```',
            '{"a": ',
            "[1, 2]",
            "42",
            '"just a string"',
            "```json\n[1, 2]\n```",
            "```yaml\n{\"a\": 1}\n```",
        ]
        for text in cases:
            with self.subTest(text=text):
                parsed, error = extract_json(text)
                self.assertIsNone(parsed)
                self.assertIsInstance(error, str)
                self.assertTrue(error.strip())
        self.assertTrue(extract_json('{"a": ')[1].startswith("Invalid JSON"))
        self.assertTrue(extract_json("[1, 2]")[1].startswith("Plan JSON must be a JSON object"))
        self.assertIn("prose", extract_json('Here:\n```json\n{}\n```')[1].lower())

    def test_non_string_input(self):
        parsed, error = extract_json(None)
        self.assertIsNone(parsed)
        self.assertTrue(error)


class SanitizeTextTest(unittest.TestCase):
    def test_strips_markup_and_keeps_plain_text(self):
        self.assertEqual(sanitize_text("<b>Hello</b> <i>world</i>"), "Hello world")
        self.assertEqual(sanitize_text("<script>alert(1)</script>"), "alert(1)")
        self.assertEqual(sanitize_text("a <br/> b"), "a b")
        self.assertEqual(clean_text("  <p>Plain</p>\n text  "), "Plain text")

    def test_control_chars_whitespace_and_truncation(self):
        self.assertEqual(sanitize_text("  a\n\t b  "), "a b")
        self.assertEqual(sanitize_text("a\x00b\x07c"), "a b c")
        self.assertEqual(sanitize_text("abcdef", max_len=3), "abc")
        self.assertEqual(sanitize_text("a" * 10, max_len=4), "aaaa")
        self.assertEqual(sanitize_text("abcdef", max_len=None), "abcdef")
        self.assertEqual(sanitize_text(None), "")
        self.assertEqual(sanitize_text(12345), "12345")
        self.assertEqual(clean_text(" abc ", 2), "ab")

    def test_text_has_digits_ascii_and_unicode(self):
        self.assertFalse(text_has_digits("no digits here"))
        self.assertFalse(text_has_digits(""))
        self.assertTrue(text_has_digits("case 7"))
        self.assertTrue(text_has_digits("abc٣"))  # Arabic-Indic digit three
        self.assertTrue(text_has_digits("５"))  # fullwidth digit five


class ValidatePlanValidTest(unittest.TestCase):
    def test_valid_plan_is_sanitized_and_facts_checked(self):
        plan, errors = validate_plan(_valid_plan(), facts=FACTS)
        self.assertEqual(errors, [])
        self.assertIsNotNone(plan)
        self.assertEqual(plan["version"], 1)
        self.assertEqual(plan["headline"], "Payment handover dominates the waiting time")
        self.assertNotIn("<", plan["headline"])
        self.assertEqual(
            set(plan),
            {
                "version", "headline", "summary", "charts", "hidden_charts",
                "highlights", "diagram", "questions", "caveats",
            },
        )
        # charts sorted by rank
        self.assertEqual([c["id"] for c in plan["charts"]], ["activity_frequency", "bottleneck"])
        self.assertEqual([c["rank"] for c in plan["charts"]], [1, 2])
        self.assertEqual(plan["charts"][0]["size"], "half")
        self.assertEqual(len(plan["hidden_charts"]), 2)
        self.assertEqual(len(plan["highlights"]), 2)
        self.assertEqual(plan["diagram"], _valid_plan()["diagram"])
        self.assertEqual(plan["questions"], ["Where do payment requests wait overnight?"])
        self.assertEqual(plan["caveats"], ["The log covers a short observation window."])

    def test_accepts_json_string_and_fenced_json(self):
        raw = json.dumps(_valid_plan())
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertIsNotNone(plan)
        fenced = "```json\n" + raw + "\n```"
        plan_fenced, errors_fenced = validate_plan(fenced, facts=FACTS)
        self.assertEqual(errors_fenced, [])
        self.assertEqual(plan_fenced, plan)

    def test_markup_stripped_everywhere(self):
        raw = _valid_plan()
        raw["headline"] = "<b>Bold</b> <i>claim</i> waits"
        raw["summary"] = "<p>Summary with <b>markup</b> only.</p>"
        raw["charts"][0]["reason"] = "<span>Useful</span> view"
        raw["hidden_charts"][0]["reason"] = "<em>Hidden</em> for clarity"
        raw["highlights"][0]["title"] = "<b>Payment</b> wait dominates"
        raw["highlights"][0]["explanation"] = "A <i>correlated</i> pattern appears."
        raw["highlights"][0]["next_step"] = "Check the <b>queue</b>."
        raw["questions"] = ["<b>Where</b> do requests wait?"]
        raw["caveats"] = ["<i>Short</i> window."]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(plan["headline"], "Bold claim waits")
        self.assertEqual(plan["summary"], "Summary with markup only.")
        self.assertEqual(plan["charts"][1]["reason"], "Useful view")
        self.assertEqual(plan["hidden_charts"][0]["reason"], "Hidden for clarity")
        self.assertEqual(plan["highlights"][0]["title"], "Payment wait dominates")
        self.assertEqual(plan["questions"], ["Where do requests wait?"])
        self.assertEqual(plan["caveats"], ["Short window."])
        for text in _human_text_fields(plan):
            self.assertNotIn("<", text)
            self.assertNotIn(">", text)
            self.assertFalse(text_has_digits(text), text)

    def test_digits_not_checked_in_ids_and_refs(self):
        raw = _valid_plan()
        raw["highlights"][0]["fact_id"] = "fact_42"
        raw["diagram"]["focus_refs"] = ["node:Step 2", "edge:Step 2 -> Step 3"]
        plan, errors = validate_plan(raw, facts=[{"id": "fact_42"}])
        self.assertEqual(errors, [])
        self.assertEqual(plan["highlights"][0]["fact_id"], "fact_42")
        self.assertEqual(plan["diagram"]["focus_refs"], ["node:Step 2", "edge:Step 2 -> Step 3"])

    def test_unknown_extra_keys_ignored(self):
        raw = _valid_plan()
        raw["extra_key"] = "must not survive"
        raw["diagram"]["extra"] = 1
        raw["highlights"][0]["extra"] = "ignore me"
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertNotIn("extra_key", plan)
        self.assertNotIn("extra", plan["diagram"])
        self.assertNotIn("extra", plan["highlights"][0])

    def test_optional_list_defaults(self):
        raw = _valid_plan()
        del raw["hidden_charts"]
        del raw["questions"]
        del raw["caveats"]
        del raw["highlights"]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(plan["hidden_charts"], [])
        self.assertEqual(plan["questions"], [])
        self.assertEqual(plan["caveats"], [])
        self.assertEqual(plan["highlights"], [])
        raw["diagram"].pop("focus_refs")
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(plan["diagram"]["focus_refs"], [])


class ValidatePlanErrorsTest(unittest.TestCase):
    def _assert_error(self, raw, needle, facts=FACTS, analysis=None):
        plan, errors = validate_plan(raw, facts=facts, analysis=analysis)
        self.assertIsNone(plan)
        self.assertTrue(errors)
        joined = " | ".join(errors).lower()
        self.assertIn(needle.lower(), joined)
        return errors

    def test_invalid_json_inputs(self):
        for raw in ("not json", "[]", '{"version": 1} trailing', 123, None):
            with self.subTest(raw=raw):
                plan, errors = validate_plan(raw)
                self.assertIsNone(plan)
                self.assertTrue(errors)
                self.assertIn("json", errors[0].lower())

    def test_version_must_be_integer_one(self):
        for bad in (None, 0, 2, "1", True, 1.5, 1.0):
            raw = _valid_plan()
            if bad is None:
                del raw["version"]
            else:
                raw["version"] = bad
            with self.subTest(version=bad):
                self._assert_error(raw, "version")

    def test_digits_rejected_in_every_human_text_field(self):
        mutations = [
            (lambda p: p.__setitem__("headline", "Wait costs 12 hours"), "headline"),
            (lambda p: p.__setitem__("summary", "Cases wait ٣ days"), "summary"),
            (lambda p: p["charts"][0].__setitem__("reason", "Slowest by 5 hours"), "charts[0].reason"),
            (lambda p: p["hidden_charts"][0].__setitem__("reason", "Hidden for 2 reasons"), "hidden_charts[0].reason"),
            (lambda p: p["highlights"][0].__setitem__("title", "Payment waits 3 hours"), "highlights[0].title"),
            (lambda p: p["highlights"][0].__setitem__("explanation", "About 40 percent of cases."), "highlights[0].explanation"),
            (lambda p: p["highlights"][0].__setitem__("next_step", "Check queue 1."), "highlights[0].next_step"),
            (lambda p: p.__setitem__("questions", ["Does it wait 2 days?"]), "questions[0]"),
            (lambda p: p.__setitem__("caveats", ["Only 3 cases."]), "caveats[0]"),
        ]
        for mutate, field in mutations:
            with self.subTest(field=field):
                raw = _valid_plan()
                mutate(raw)
                plan, errors = validate_plan(raw, facts=FACTS)
                self.assertIsNone(plan)
                joined = " ".join(errors).lower()
                self.assertIn("digits", joined)
                self.assertIn(field.lower(), joined)

    def test_required_fields_and_types(self):
        raw = _valid_plan()
        del raw["headline"]
        self._assert_error(raw, "headline")
        raw = _valid_plan()
        raw["headline"] = 123
        self._assert_error(raw, "headline")
        raw = _valid_plan()
        raw["headline"] = "   "
        self._assert_error(raw, "headline")
        raw = _valid_plan()
        raw["summary"] = "<b> </b>"
        self._assert_error(raw, "summary")
        raw = _valid_plan()
        raw["summary"] = 123
        self._assert_error(raw, "summary")
        raw = _valid_plan()
        del raw["summary"]
        self._assert_error(raw, "summary")
        raw = _valid_plan()
        del raw["charts"]
        self._assert_error(raw, "charts")
        raw = _valid_plan()
        raw["charts"] = "bottleneck"
        self._assert_error(raw, "charts")
        raw = _valid_plan()
        raw["charts"].append("not a dict")
        self._assert_error(raw, "charts[2]")
        raw = _valid_plan()
        raw["hidden_charts"] = "none"
        self._assert_error(raw, "hidden_charts")
        raw = _valid_plan()
        raw["hidden_charts"].append("not a dict")
        self._assert_error(raw, "hidden_charts[2]")
        raw = _valid_plan()
        raw["highlights"] = "none"
        self._assert_error(raw, "highlights")
        raw = _valid_plan()
        raw["highlights"].append("not a dict")
        self._assert_error(raw, "highlights[2]")
        raw = _valid_plan()
        raw["questions"] = "where?"
        self._assert_error(raw, "questions")
        raw = _valid_plan()
        raw["caveats"] = {"a": 1}
        self._assert_error(raw, "caveats")

    def test_length_limits(self):
        raw = _valid_plan()
        raw["headline"] = "word " * 30
        self._assert_error(raw, "120")
        raw = _valid_plan()
        raw["summary"] = "word " * 150
        self._assert_error(raw, "600")
        raw = _valid_plan()
        raw["charts"][0]["reason"] = "reason " * 35
        self._assert_error(raw, "200")
        raw = _valid_plan()
        raw["hidden_charts"][0]["reason"] = "reason " * 35
        self._assert_error(raw, "200")
        raw = _valid_plan()
        raw["highlights"][0]["title"] = "title " * 25
        self._assert_error(raw, "120")
        raw = _valid_plan()
        raw["highlights"][0]["explanation"] = "explain " * 65
        self._assert_error(raw, "400")
        raw = _valid_plan()
        raw["highlights"][0]["next_step"] = "step " * 55
        self._assert_error(raw, "240")
        raw = _valid_plan()
        raw["questions"] = ["question " * 30]
        self._assert_error(raw, "200")
        raw = _valid_plan()
        raw["caveats"] = ["caveat " * 50]
        self._assert_error(raw, "300")

    def test_chart_field_errors(self):
        raw = _valid_plan()
        raw["charts"][0]["id"] = ""
        self._assert_error(raw, "charts[0].id")
        raw = _valid_plan()
        raw["charts"][0]["id"] = 7
        self._assert_error(raw, "charts[0].id")
        raw = _valid_plan()
        raw["charts"][0]["rank"] = "first"
        self._assert_error(raw, "rank")
        raw = _valid_plan()
        raw["charts"][0]["rank"] = True
        self._assert_error(raw, "rank")
        raw = _valid_plan()
        del raw["charts"][0]["rank"]
        self._assert_error(raw, "rank")
        raw = _valid_plan()
        raw["charts"][0]["size"] = "huge"
        self._assert_error(raw, "size")
        raw = _valid_plan()
        del raw["charts"][0]["size"]
        self._assert_error(raw, "size")
        raw = _valid_plan()
        raw["charts"][0]["reason"] = ""
        self._assert_error(raw, "reason")
        raw = _valid_plan()
        del raw["charts"][0]["reason"]
        self._assert_error(raw, "reason")
        raw = _valid_plan()
        raw["hidden_charts"][0]["id"] = 5
        self._assert_error(raw, "hidden_charts[0].id")
        raw = _valid_plan()
        raw["hidden_charts"][0]["reason"] = ""
        self._assert_error(raw, "hidden_charts[0].reason")

    def test_highlight_field_errors(self):
        for severity in ("bad", "", "INFO", 1, None):
            raw = _valid_plan()
            raw["highlights"][0]["severity"] = severity
            with self.subTest(severity=severity):
                self._assert_error(raw, "severity")
        for field in ("title", "explanation", "next_step"):
            raw = _valid_plan()
            raw["highlights"][0][field] = ""
            with self.subTest(field=field):
                self._assert_error(raw, field)
            raw = _valid_plan()
            del raw["highlights"][0][field]
            with self.subTest(field=field, missing=True):
                self._assert_error(raw, field)
        raw = _valid_plan()
        raw["highlights"][0]["fact_id"] = ""
        self._assert_error(raw, "fact_id")
        raw = _valid_plan()
        raw["highlights"][0]["fact_id"] = 42
        self._assert_error(raw, "fact_id")


class ValidatePlanChartsTest(unittest.TestCase):
    def test_unknown_chart_ids_dropped(self):
        raw = _valid_plan()
        raw["charts"].insert(0, {"id": "made_up_chart", "rank": 0, "size": "full", "reason": "No digits here"})
        raw["hidden_charts"].insert(0, {"id": "another_unknown", "reason": "No digits here either"})
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual([c["id"] for c in plan["charts"]], ["activity_frequency", "bottleneck"])
        self.assertEqual([c["id"] for c in plan["hidden_charts"]], ["case_starts", "case_duration"])

    def test_duplicate_charts_keep_first_and_sort_stably(self):
        raw = _valid_plan()
        raw["charts"].append({
            "id": "bottleneck", "rank": 0, "size": "third",
            "reason": "A later duplicate entry",
        })
        raw["charts"].append({
            "id": "case_duration", "rank": 1, "size": "third",
            "reason": "Duration view",
        })
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        ids = [c["id"] for c in plan["charts"]]
        self.assertEqual(ids, ["activity_frequency", "case_duration", "bottleneck"])
        bottleneck = next(c for c in plan["charts"] if c["id"] == "bottleneck")
        # the first (rank 2) occurrence won; the duplicate (rank 0) was dropped
        self.assertEqual(bottleneck["rank"], 2)
        self.assertEqual(bottleneck["reason"], "Shows the slowest handover")
        # hidden chart duplicate with a shown chart is dropped
        raw = _valid_plan()
        raw["hidden_charts"].append({"id": "bottleneck", "reason": "Already shown above"})
        raw["hidden_charts"].append({"id": "case_starts", "reason": "Duplicate hidden entry"})
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual([c["id"] for c in plan["hidden_charts"]], ["case_starts", "case_duration"])

    def test_chart_and_hidden_caps_with_larger_catalog(self):
        chart_ids = [f"chart_{chr(ord('a') + i)}" for i in range(15)]
        fake = _fake_plan_module(chart_ids, lambda analysis: {cid: True for cid in chart_ids})
        raw = _valid_plan()
        raw["charts"] = [
            {"id": cid, "rank": i, "size": "half", "reason": "Useful view"}
            for i, cid in enumerate(chart_ids)
        ]
        raw["hidden_charts"] = [
            {"id": f"hidden_{i}", "reason": "Hidden view"} for i in range(12)
        ]
        # hidden_* ids are unknown to the fake catalog -> use remaining known ids
        raw["hidden_charts"] = [
            {"id": cid, "reason": "Hidden view"} for cid in chart_ids[:12]
        ]
        with mock.patch.dict(sys.modules, {"ai.plan": fake}):
            plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(len(plan["charts"]), 7)
        self.assertEqual([c["id"] for c in plan["charts"]], chart_ids[:7])
        # hidden charts already shown are dropped; unshown catalog ids remain allowed
        self.assertEqual(
            [c["id"] for c in plan["hidden_charts"]],
            chart_ids[7:12],
        )

        # hidden-only cap: 12 distinct known ids not in charts
        raw2 = _valid_plan()
        raw2["charts"] = []
        raw2["hidden_charts"] = [
            {"id": cid, "reason": "Hidden view"} for cid in chart_ids[:12]
        ]
        with mock.patch.dict(sys.modules, {"ai.plan": fake}):
            plan2, errors2 = validate_plan(raw2, facts=FACTS)
        self.assertEqual(errors2, [])
        self.assertEqual(len(plan2["hidden_charts"]), 10)
        self.assertEqual([c["id"] for c in plan2["hidden_charts"]], chart_ids[:10])

    def test_ineligible_charts_dropped_and_hidden_allowed(self):
        chart_ids = list(schemas.FALLBACK_CHART_IDS)

        def eligibility(analysis):
            return {
                "bottleneck": True,
                "activity_frequency": False,
                "case_duration": {"eligible": False, "reason": "Not enough data"},
                "incoming_wait": {"eligible": True},
                "case_starts": True,
                "duration_vs_events": False,
                "duration_by_path": False,
            }

        fake = _fake_plan_module(chart_ids, eligibility)
        raw = _valid_plan()
        raw["charts"] = [
            {"id": "bottleneck", "rank": 1, "size": "full", "reason": "Shows the slowest handover"},
            {"id": "activity_frequency", "rank": 1, "size": "half", "reason": "Shows where work concentrates"},
            {"id": "case_duration", "rank": 2, "size": "half", "reason": "Shows duration shape"},
            {"id": "incoming_wait", "rank": 3, "size": "third", "reason": "Shows incoming waits"},
        ]
        raw["hidden_charts"] = [
            {"id": "activity_frequency", "reason": "Not enough eligible paths"},
            {"id": "case_starts", "reason": "Starts look evenly spread"},
        ]
        analysis = {"summary": {}, "dfg": {"nodes": [], "edges": []}}
        with mock.patch.dict(sys.modules, {"ai.plan": fake}):
            plan, errors = validate_plan(raw, facts=FACTS, analysis=analysis)
        self.assertEqual(errors, [])
        self.assertEqual([c["id"] for c in plan["charts"]], ["bottleneck", "incoming_wait"])
        hidden_ids = [c["id"] for c in plan["hidden_charts"]]
        self.assertIn("activity_frequency", hidden_ids)
        self.assertIn("case_starts", hidden_ids)

        # list/set shaped eligibility results are supported too
        fake2 = _fake_plan_module(chart_ids, lambda analysis: ["bottleneck"])
        with mock.patch.dict(sys.modules, {"ai.plan": fake2}):
            plan2, errors2 = validate_plan(raw, facts=FACTS, analysis=analysis)
        self.assertEqual(errors2, [])
        self.assertEqual([c["id"] for c in plan2["charts"]], ["bottleneck"])

        fake3 = _fake_plan_module(chart_ids, lambda analysis: {"eligible": ["bottleneck", "incoming_wait"]})
        with mock.patch.dict(sys.modules, {"ai.plan": fake3}):
            plan3, errors3 = validate_plan(raw, facts=FACTS, analysis=analysis)
        self.assertEqual(errors3, [])
        self.assertEqual([c["id"] for c in plan3["charts"]], ["bottleneck", "incoming_wait"])


class ValidatePlanHighlightsTest(unittest.TestCase):
    def test_unknown_fact_ids_dropped_when_facts_provided(self):
        raw = _valid_plan()
        raw["highlights"].append({
            "fact_id": "missing_fact", "severity": "info",
            "title": "Unknown fact highlight", "explanation": "This should be dropped.",
            "next_step": "Nothing to do.",
        })
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual([h["fact_id"] for h in plan["highlights"]], ["f_wait_1", "f_var_1"])
        # empty facts list drops everything
        plan_empty, errors_empty = validate_plan(raw, facts=[])
        self.assertEqual(errors_empty, [])
        self.assertEqual(plan_empty["highlights"], [])

    def test_any_fact_id_accepted_when_facts_is_none(self):
        raw = _valid_plan()
        raw["highlights"] = [{
            "fact_id": "whatever_fact", "severity": "critical",
            "title": "Arbitrary fact accepted", "explanation": "No fact list was supplied.",
            "next_step": "Verify against the payload.",
        }]
        plan, errors = validate_plan(raw)
        self.assertEqual(errors, [])
        self.assertEqual(plan["highlights"][0]["fact_id"], "whatever_fact")

    def test_duplicates_dropped_and_cap_six(self):
        raw = _valid_plan()
        raw["highlights"].append({
            "fact_id": "f_wait_1", "severity": "info",
            "title": "Duplicate later entry", "explanation": "Should be dropped.",
            "next_step": "Nothing to do.",
        })
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(len(plan["highlights"]), 2)
        self.assertEqual(plan["highlights"][0]["title"], "Payment handover dominates waiting")

        facts = [{"id": f"fact_{i}"} for i in range(8)]
        raw = _valid_plan()
        raw["highlights"] = [
            {
                "fact_id": f"fact_{i}", "severity": "info",
                "title": f"Highlight number {['one','two','three','four','five','six','seven','eight'][i]}",
                "explanation": "A valid explanation without figures.",
                "next_step": "A valid next step.",
            }
            for i in range(8)
        ]
        plan, errors = validate_plan(raw, facts=facts)
        self.assertEqual(errors, [])
        self.assertEqual(len(plan["highlights"]), 6)
        self.assertEqual([h["fact_id"] for h in plan["highlights"]], [f"fact_{i}" for i in range(6)])

    def test_questions_and_caveats_capped_and_empties_dropped(self):
        raw = _valid_plan()
        raw["questions"] = [
            "", "Where does work wait?", "Which teams handle exceptions?",
            "How often do cases loop back?", "Which step has the most rework?",
            "Who owns the handover?",
        ]
        raw["caveats"] = [
            "  ", "Small sample.", "Short window.", "Uniform routes.",
            "Missing attributes.", "Extra caveat dropped.",
        ]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(len(plan["questions"]), 4)
        self.assertEqual(plan["questions"][0], "Where does work wait?")
        self.assertEqual(len(plan["caveats"]), 4)
        self.assertEqual(plan["caveats"][0], "Small sample.")

    def test_non_string_questions_and_caveats_error(self):
        raw = _valid_plan()
        raw["questions"] = [123]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertIsNone(plan)
        self.assertTrue(any("questions[0]" in e for e in errors))
        raw = _valid_plan()
        raw["caveats"] = [{"text": "bad"}]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertIsNone(plan)
        self.assertTrue(any("caveats[0]" in e for e in errors))


class ValidatePlanDiagramTest(unittest.TestCase):
    ANALYSIS = {
        "summary": {"cases": 4, "events": 16},
        "dfg": {
            "nodes": ["Order Received", "Payment Processed", "Order Shipped"],
            "edges": [
                {"source": "Order Received", "target": "Payment Processed", "count": 4},
                {"source": "Payment Processed", "target": "Order Shipped", "count": 7},
            ],
        },
    }

    def test_min_frequency_clamped_to_analysis_range(self):
        for value, expected in (
            (0, 1), (-5, 1), (1, 1), (4, 4), (999, 7), (3.6, 4), (7, 7),
        ):
            raw = _valid_plan()
            raw["diagram"]["min_frequency"] = value
            with self.subTest(value=value):
                plan, errors = validate_plan(raw, facts=FACTS, analysis=self.ANALYSIS)
                self.assertEqual(errors, [])
                self.assertEqual(plan["diagram"]["min_frequency"], expected)

    def test_min_frequency_without_analysis_and_no_edge_range(self):
        raw = _valid_plan()
        raw["diagram"]["min_frequency"] = 2_000_000
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(plan["diagram"]["min_frequency"], 1_000_000)
        raw = _valid_plan()
        raw["diagram"]["min_frequency"] = 0
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(plan["diagram"]["min_frequency"], 1)
        # analysis with no edges clamps to 1
        raw = _valid_plan()
        plan, errors = validate_plan(
            raw, facts=FACTS, analysis={"summary": {}, "dfg": {"nodes": [], "edges": []}}
        )
        self.assertEqual(errors, [])
        self.assertEqual(plan["diagram"]["min_frequency"], 1)

    def test_focus_refs_validated_against_analysis(self):
        raw = _valid_plan()
        raw["diagram"]["focus_refs"] = [
            "node:Order Received",
            "node:Unknown Step",
            "edge:Order Received -> Payment Processed",
            "edge:Order Received -> Order Shipped",
            "edge:Payment Processed -> Order Shipped",
            "bogus",
            "node:",
            "edge:Order Received ->",
            "edge:Missing -> Order Shipped",
            5,
            None,
            "node:Order Received",
            " edge:Payment Processed -> Order Shipped ",
        ]
        plan, errors = validate_plan(raw, facts=FACTS, analysis=self.ANALYSIS)
        self.assertEqual(errors, [])
        self.assertEqual(plan["diagram"]["focus_refs"], [
            "node:Order Received",
            "edge:Order Received -> Payment Processed",
            "edge:Payment Processed -> Order Shipped",
        ])

    def test_focus_refs_without_analysis_and_cap(self):
        raw = _valid_plan()
        raw["diagram"]["focus_refs"] = [
            "node:Anything", "edge:A -> B", "bad", "node:", "edge:A ->",
            "node:Anything", "edge:A -> B", "node:A", "edge:B -> C", "edge:C -> D",
        ]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(plan["diagram"]["focus_refs"], [
            "node:Anything", "edge:A -> B", "node:A", "edge:B -> C", "edge:C -> D",
        ])
        raw["diagram"]["focus_refs"] = [f"node:Step {i}" for i in range(25)]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertEqual(errors, [])
        self.assertEqual(len(plan["diagram"]["focus_refs"]), 20)
        self.assertEqual(plan["diagram"]["focus_refs"][-1], "node:Step 19")

    def test_diagram_type_errors(self):
        raw = _valid_plan()
        del raw["diagram"]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertIsNone(plan)
        self.assertTrue(any("diagram" in e for e in errors))
        for bad in (None, [], "presets"):
            raw = _valid_plan()
            raw["diagram"] = bad
            plan, errors = validate_plan(raw, facts=FACTS)
            self.assertIsNone(plan)
            self.assertTrue(any("diagram" in e for e in errors))
        for flag in ("performance", "frequency_labels", "hide_infrequent"):
            for bad in ("yes", 1, 0, None, []):
                raw = _valid_plan()
                raw["diagram"][flag] = bad
                with self.subTest(flag=flag, bad=bad):
                    plan, errors = validate_plan(raw, facts=FACTS)
                    self.assertIsNone(plan)
                    self.assertTrue(any(flag in e for e in errors))
            raw = _valid_plan()
            del raw["diagram"][flag]
            plan, errors = validate_plan(raw, facts=FACTS)
            self.assertIsNone(plan)
            self.assertTrue(any(flag in e for e in errors))
        for bad in (True, False, "5", None, [], "nan"):
            raw = _valid_plan()
            raw["diagram"]["min_frequency"] = bad
            with self.subTest(min_frequency=bad):
                plan, errors = validate_plan(raw, facts=FACTS)
                self.assertIsNone(plan)
                self.assertTrue(any("min_frequency" in e for e in errors))
        raw = _valid_plan()
        del raw["diagram"]["min_frequency"]
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertIsNone(plan)
        self.assertTrue(any("min_frequency" in e for e in errors))
        raw = _valid_plan()
        raw["diagram"]["focus_refs"] = "node:Order Received"
        plan, errors = validate_plan(raw, facts=FACTS)
        self.assertIsNone(plan)
        self.assertTrue(any("focus_refs" in e for e in errors))


class PromptTest(unittest.TestCase):
    def test_prompt_version_and_contents(self):
        self.assertEqual(PROMPT_VERSION, "v1")
        text = load_prompt()
        self.assertEqual(text, load_prompt("v1"))
        self.assertIn("v1", list_prompt_versions())
        lower = text.lower()
        self.assertIn("untrusted", lower)
        self.assertIn("return only", lower)
        self.assertIn("correlate", lower)
        self.assertIn("digits", lower)
        for keyword in (
            "version", "headline", "summary", "charts", "hidden_charts",
            "highlights", "diagram", "questions", "caveats", "fact_id",
            "severity", "info", "warn", "critical", "full", "half", "third",
            "rank", "size", "reason", "min_frequency", "focus_refs",
            "node:<activity>", "edge:<source> -> <target>", "markup",
        ):
            self.assertIn(keyword, text, keyword)

    def test_unknown_prompt_version_raises(self):
        for version in ("v999", "", "../plan_v1", "v1/../../plan_v1"):
            with self.subTest(version=version):
                with self.assertRaises(FileNotFoundError):
                    load_prompt(version)


if __name__ == "__main__":
    unittest.main()
