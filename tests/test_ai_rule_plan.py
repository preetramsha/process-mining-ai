"""Tests for ai.plan: chart eligibility and rule-based narrative plans."""

import json
import re
import unittest
from datetime import datetime, timedelta

import pandas as pd

import api
from ai.facts import compute_facts, fact_map
from ai.plan import (
    CATALOG_BY_ID,
    CHART_CATALOG,
    CHART_IDS,
    build_rule_plan,
    chart_eligibility,
)

DIGIT_RE = re.compile(r"[0-9]")


def fmt(dt: datetime) -> str:
    return dt.strftime("%d/%m/%Y %H:%M:%S")


def row(case_id, activity, dt, **attrs):
    data = {"case_id": case_id, "activity": activity, "timestamp": fmt(dt)}
    data.update(attrs)
    return data


def by_type(facts, fact_type):
    return [f for f in facts if f["type"] == fact_type]


BASE = datetime(2026, 1, 15, 9, 0, 0)

EXPECTED_COMPONENTS = {
    "activity_frequency": "ActivityFrequencyChart",
    "case_duration": "CaseDurationChart",
    "bottleneck": "BottleneckChart",
    "incoming_wait": "IncomingWaitChart",
    "case_starts": "CaseStartsChart",
    "duration_vs_events": "DurationEventsChart",
    "duration_by_path": "DurationBoxChart",
}


class RulePlanContractMixin:
    def assert_no_digits(self, text, where=""):
        self.assertIsInstance(text, str, where)
        self.assertIsNone(DIGIT_RE.search(text), f"digits found in {where}: {text!r}")

    def assert_plan_valid(self, analysis, facts, plan):
        self.assertEqual(
            set(plan.keys()),
            {
                "version",
                "headline",
                "summary",
                "charts",
                "hidden_charts",
                "highlights",
                "diagram",
                "questions",
                "caveats",
            },
        )
        self.assertEqual(plan["version"], 1)

        self.assert_no_digits(plan["headline"], "headline")
        self.assertTrue(plan["headline"].strip())
        self.assertLessEqual(len(plan["headline"]), 120)
        self.assert_no_digits(plan["summary"], "summary")
        self.assertTrue(plan["summary"].strip())
        self.assertLessEqual(len(plan["summary"]), 600)

        eligibility = chart_eligibility(analysis)
        eligible_ids = {cid for cid, v in eligibility.items() if v["eligible"]}
        ineligible_ids = set(CHART_IDS) - eligible_ids
        fmap = fact_map(facts)

        charts = plan["charts"]
        self.assertIsInstance(charts, list)
        self.assertLessEqual(len(charts), 7)
        chart_ids = []
        for index, chart in enumerate(charts, start=1):
            self.assertEqual(set(chart.keys()), {"id", "rank", "size", "reason"})
            self.assertIn(chart["id"], CHART_IDS)
            self.assertIn(chart["id"], eligible_ids)
            self.assertEqual(chart["rank"], index)
            if index == 1:
                expected_size = "full"
            elif index <= 3:
                expected_size = "half"
            else:
                expected_size = "third"
            self.assertEqual(chart["size"], expected_size)
            self.assertTrue(chart["reason"].strip())
            self.assert_no_digits(chart["reason"], f"chart reason {chart['id']}")
            chart_ids.append(chart["id"])
        self.assertEqual(len(chart_ids), len(set(chart_ids)))
        self.assertEqual(set(chart_ids), eligible_ids)

        hidden = plan["hidden_charts"]
        self.assertIsInstance(hidden, list)
        hidden_ids = []
        for entry in hidden:
            self.assertEqual(set(entry.keys()), {"id", "reason"})
            self.assertIn(entry["id"], CHART_IDS)
            self.assertIn(entry["id"], ineligible_ids)
            self.assertTrue(entry["reason"].strip())
            self.assert_no_digits(entry["reason"], f"hidden reason {entry['id']}")
            hidden_ids.append(entry["id"])
        self.assertEqual(len(hidden_ids), len(set(hidden_ids)))
        self.assertEqual(set(hidden_ids), ineligible_ids)

        highlights = plan["highlights"]
        self.assertIsInstance(highlights, list)
        self.assertLessEqual(len(highlights), 6)
        highlight_ids = []
        for highlight in highlights:
            self.assertEqual(
                set(highlight.keys()),
                {"fact_id", "severity", "title", "explanation", "next_step"},
            )
            self.assertIn(highlight["fact_id"], fmap)
            self.assertIn(highlight["severity"], {"info", "warn", "critical"})
            for field in ("title", "explanation", "next_step"):
                self.assertTrue(highlight[field].strip())
                self.assert_no_digits(highlight[field], f"highlight {field}")
            highlight_ids.append(highlight["fact_id"])
        self.assertEqual(len(highlight_ids), len(set(highlight_ids)))

        diagram = plan["diagram"]
        self.assertEqual(
            set(diagram.keys()),
            {
                "performance",
                "frequency_labels",
                "hide_infrequent",
                "min_frequency",
                "focus_refs",
            },
        )
        self.assertIsInstance(diagram["performance"], bool)
        self.assertIs(diagram["frequency_labels"], True)
        self.assertIs(diagram["hide_infrequent"], False)
        self.assertIsInstance(diagram["min_frequency"], int)
        self.assertNotIsInstance(diagram["min_frequency"], bool)

        dfg = analysis.get("dfg") if isinstance(analysis, dict) else {}
        dfg = dfg if isinstance(dfg, dict) else {}
        edges = [e for e in (dfg.get("edges") or []) if isinstance(e, dict)]
        nodes = {str(n) for n in (dfg.get("nodes") or [])}
        edge_pairs = {
            (str(e["source"]), str(e["target"]))
            for e in edges
            if "source" in e and "target" in e
        }
        if edges:
            max_count = max(int(e.get("count", 0)) for e in edges)
            self.assertGreaterEqual(diagram["min_frequency"], 1)
            self.assertLessEqual(diagram["min_frequency"], max_count)
        else:
            self.assertGreaterEqual(diagram["min_frequency"], 1)
        expected_performance = any(
            float(e.get("avg_hours", 0) or 0) > 0 for e in edges
        )
        self.assertEqual(diagram["performance"], expected_performance)

        focus_refs = diagram["focus_refs"]
        self.assertIsInstance(focus_refs, list)
        self.assertLessEqual(len(focus_refs), 4)
        self.assertEqual(len(focus_refs), len(set(focus_refs)))
        for ref in focus_refs:
            self.assertIsInstance(ref, str)
            if ref.startswith("node:"):
                self.assertIn(ref[len("node:"):], nodes)
            elif ref.startswith("edge:"):
                inner = ref[len("edge:"):]
                self.assertIn(" -> ", inner)
                source, target = inner.split(" -> ", 1)
                self.assertIn((source, target), edge_pairs)
            else:
                self.fail(f"Invalid focus ref: {ref!r}")

        questions = plan["questions"]
        self.assertIsInstance(questions, list)
        self.assertGreaterEqual(len(questions), 2)
        self.assertLessEqual(len(questions), 4)
        for index, question in enumerate(questions):
            self.assertTrue(question.strip())
            self.assert_no_digits(question, f"question {index}")

        caveats = plan["caveats"]
        self.assertIsInstance(caveats, list)
        self.assertLessEqual(len(caveats), 4)
        for index, caveat in enumerate(caveats):
            self.assertTrue(caveat.strip())
            self.assert_no_digits(caveat, f"caveat {index}")
        self.assertIn("These findings describe correlations, not causes.", caveats)


class ChartCatalogTest(unittest.TestCase):
    def test_catalog_shape(self):
        self.assertEqual(len(CHART_CATALOG), 7)
        self.assertEqual(
            CHART_IDS,
            [
                "activity_frequency",
                "case_duration",
                "bottleneck",
                "incoming_wait",
                "case_starts",
                "duration_vs_events",
                "duration_by_path",
            ],
        )
        self.assertEqual(set(CATALOG_BY_ID.keys()), set(CHART_IDS))
        for chart in CHART_CATALOG:
            self.assertEqual(
                set(chart.keys()),
                {"id", "component", "useful_when", "useless_when", "requires"},
            )
            self.assertEqual(chart["component"], EXPECTED_COMPONENTS[chart["id"]])
            self.assertIsInstance(chart["requires"], list)
            self.assertTrue(chart["requires"])
            self.assertTrue(chart["useful_when"])
            self.assertTrue(chart["useless_when"])
        self.assertEqual(
            CATALOG_BY_ID["bottleneck"]["requires"], ["dfg.edges"]
        )
        self.assertEqual(
            CATALOG_BY_ID["case_starts"]["requires"], ["cases.start"]
        )
        self.assertEqual(
            CATALOG_BY_ID["duration_by_path"]["requires"], ["cases.is_variant"]
        )
        self.assertEqual(
            CATALOG_BY_ID["duration_by_path"]["component"], "DurationBoxChart"
        )


class SampleLogPlanTest(unittest.TestCase, RulePlanContractMixin):
    def test_sample_log_plan(self):
        df = pd.DataFrame(
            api.SAMPLE_DATA, columns=["case_id", "activity", "timestamp"]
        )
        analysis = api.analyze(df)
        facts = compute_facts(df)
        plan = build_rule_plan(analysis, facts)
        self.assert_plan_valid(analysis, facts, plan)

        # Sample has enough variation for every chart.
        self.assertEqual(len(plan["charts"]), 7)
        self.assertEqual(plan["hidden_charts"], [])
        self.assertEqual(
            [c["id"] for c in plan["charts"]],
            [
                "bottleneck",
                "duration_by_path",
                "activity_frequency",
                "case_duration",
                "incoming_wait",
                "duration_vs_events",
                "case_starts",
            ],
        )
        self.assertEqual(
            [c["size"] for c in plan["charts"]],
            ["full", "half", "half", "third", "third", "third", "third"],
        )
        self.assertIn("These findings describe correlations, not causes.", plan["caveats"])
        self.assertIn("The log is small, so patterns may be noise.", plan["caveats"])

        fmap = fact_map(facts)
        highlight_ids = {h["fact_id"] for h in plan["highlights"]}
        wait_edges = by_type(facts, "wait_edge")
        self.assertTrue(wait_edges)
        top_wait = max(
            wait_edges, key=lambda f: f["metrics"]["total_wait_hours"]
        )
        self.assertIn(top_wait["id"], highlight_ids)
        self.assertTrue(
            any(fmap[fid]["type"] == "wait_edge" for fid in highlight_ids)
        )

        # Determinism across calls.
        plan_again = build_rule_plan(analysis, facts)
        self.assertEqual(plan, plan_again)

    def test_one_case_log(self):
        df = pd.DataFrame(
            [
                row("only", "A", BASE),
                row("only", "B", BASE + timedelta(hours=2)),
            ]
        )
        analysis = api.analyze(df)
        facts = compute_facts(df)
        plan = build_rule_plan(analysis, facts)
        self.assert_plan_valid(analysis, facts, plan)

        eligibility = chart_eligibility(analysis)
        for chart_id in (
            "case_duration",
            "duration_by_path",
            "duration_vs_events",
        ):
            self.assertFalse(eligibility[chart_id]["eligible"], chart_id)
            self.assertIn(
                chart_id, {h["id"] for h in plan["hidden_charts"]}
            )
        self.assertIn(
            "The log is small, so patterns may be noise.", plan["caveats"]
        )
        self.assertLessEqual(len(plan["charts"]), 2)

        fmap = fact_map(facts)
        highlight_ids = {h["fact_id"] for h in plan["highlights"]}
        wait_edges = by_type(facts, "wait_edge")
        self.assertTrue(wait_edges)
        self.assertIn(wait_edges[0]["id"], highlight_ids)
        self.assertTrue(all(fid in fmap for fid in highlight_ids))

    def test_zero_durations_identical_counts_no_waits(self):
        rows = []
        for i, day in enumerate((15, 16, 17)):
            cid = f"c{i}"
            dt = datetime(2026, 1, day, 9, 0, 0)
            rows.append(row(cid, "A", dt))
            rows.append(row(cid, "B", dt))
        df = pd.DataFrame(rows)
        analysis = api.analyze(df)
        facts = compute_facts(df)
        plan = build_rule_plan(analysis, facts)
        self.assert_plan_valid(analysis, facts, plan)

        eligibility = chart_eligibility(analysis)
        for chart_id in (
            "activity_frequency",
            "case_duration",
            "bottleneck",
            "incoming_wait",
            "duration_vs_events",
            "duration_by_path",
        ):
            self.assertFalse(eligibility[chart_id]["eligible"], chart_id)
        self.assertTrue(eligibility["case_starts"]["eligible"])
        self.assertEqual([c["id"] for c in plan["charts"]], ["case_starts"])
        self.assertEqual(plan["charts"][0]["size"], "full")
        self.assertEqual(len(plan["hidden_charts"]), 6)
        self.assertIs(plan["diagram"]["performance"], False)
        self.assertEqual(plan["diagram"]["min_frequency"], 1)
        self.assertIn(
            "Activity counts are nearly uniform, so frequency differences are weak.",
            plan["caveats"],
        )

    def test_empty_analysis_and_facts(self):
        plan = build_rule_plan({}, [])
        self.assert_plan_valid({}, [], plan)
        self.assertEqual(plan["charts"], [])
        self.assertEqual(
            {h["id"] for h in plan["hidden_charts"]}, set(CHART_IDS)
        )
        self.assertEqual(plan["highlights"], [])
        self.assertIs(plan["diagram"]["performance"], False)
        self.assertEqual(plan["diagram"]["focus_refs"], [])


class ChartEligibilityThresholdTest(unittest.TestCase, RulePlanContractMixin):
    def _case(self, case_id, duration, events, start, is_variant=None):
        case = {
            "case_id": case_id,
            "duration_hours": duration,
            "events": events,
            "start": start,
        }
        if is_variant is not None:
            case["is_variant"] = is_variant
        return case

    def _assert_reasons_clean(self, eligibility):
        self.assertEqual(set(eligibility.keys()), set(CHART_IDS))
        for chart_id, entry in eligibility.items():
            self.assertEqual(set(entry.keys()), {"eligible", "reason"})
            self.assertIsInstance(entry["eligible"], bool)
            self.assertTrue(entry["reason"].strip())
            self.assert_no_digits(entry["reason"], chart_id)

    def test_defensive_empty_and_missing_keys(self):
        for analysis in ({}, None, {"dfg": None, "cases": "bad"}):
            eligibility = chart_eligibility(analysis)
            self._assert_reasons_clean(eligibility)
            self.assertFalse(any(e["eligible"] for e in eligibility.values()))

    def test_activity_frequency_near_equal(self):
        near_equal = {
            "activity_frequency": [
                {"activity": "A", "count": 100},
                {"activity": "B", "count": 95},
            ]
        }
        self._assert_reasons_clean(chart_eligibility(near_equal))
        self.assertFalse(chart_eligibility(near_equal)["activity_frequency"]["eligible"])

        spread = {
            "activity_frequency": [
                {"activity": "A", "count": 100},
                {"activity": "B", "count": 50},
            ]
        }
        eligibility = chart_eligibility(spread)
        self._assert_reasons_clean(eligibility)
        self.assertTrue(eligibility["activity_frequency"]["eligible"])

        single = {"activity_frequency": [{"activity": "A", "count": 5}]}
        self.assertFalse(chart_eligibility(single)["activity_frequency"]["eligible"])
        empty = {"activity_frequency": []}
        self.assertFalse(chart_eligibility(empty)["activity_frequency"]["eligible"])

    def test_bottleneck_and_incoming_wait(self):
        no_wait = {
            "dfg": {
                "edges": [
                    {"source": "A", "target": "B", "count": 3, "avg_hours": 0, "max_hours": 0}
                ]
            }
        }
        eligibility = chart_eligibility(no_wait)
        self._assert_reasons_clean(eligibility)
        self.assertFalse(eligibility["bottleneck"]["eligible"])
        self.assertFalse(eligibility["incoming_wait"]["eligible"])

        no_edges = {"dfg": {"edges": []}}
        self.assertFalse(chart_eligibility(no_edges)["bottleneck"]["eligible"])
        self.assertFalse(chart_eligibility({"dfg": {}})["incoming_wait"]["eligible"])

        max_only = {
            "dfg": {
                "edges": [
                    {"source": "A", "target": "B", "count": 3, "avg_hours": 0, "max_hours": 0.5}
                ]
            }
        }
        eligibility = chart_eligibility(max_only)
        self.assertTrue(eligibility["bottleneck"]["eligible"])
        self.assertTrue(eligibility["incoming_wait"]["eligible"])

    def test_case_duration_and_duration_vs_events(self):
        zero = {
            "cases": [
                self._case("c1", 0, 2, "2026-01-15 09:00:00"),
                self._case("c2", 0, 2, "2026-01-16 09:00:00"),
            ]
        }
        e = chart_eligibility(zero)
        self._assert_reasons_clean(e)
        self.assertFalse(e["case_duration"]["eligible"])
        self.assertFalse(e["duration_vs_events"]["eligible"])

        identical = {
            "cases": [
                self._case("c1", 5, 2, "2026-01-15 09:00:00"),
                self._case("c2", 5, 3, "2026-01-16 09:00:00"),
            ]
        }
        e = chart_eligibility(identical)
        self.assertFalse(e["case_duration"]["eligible"])
        self.assertTrue(e["duration_vs_events"]["eligible"])

        varying = {
            "cases": [
                self._case("c1", 1, 2, "2026-01-15 09:00:00"),
                self._case("c2", 2, 3, "2026-01-16 09:00:00"),
            ]
        }
        e = chart_eligibility(varying)
        self.assertTrue(e["case_duration"]["eligible"])

        single_case = {
            "cases": [self._case("c1", 1, 2, "2026-01-15 09:00:00")]
        }
        self.assertFalse(
            chart_eligibility(single_case)["duration_vs_events"]["eligible"]
        )

    def test_case_starts_and_duration_by_path(self):
        two_dates = {
            "cases": [
                self._case("c1", 1, 2, "2026-01-15 09:00:00"),
                self._case("c2", 2, 3, "2026-01-16 09:00:00"),
                self._case("c3", 2, 3, "2026-01-16 10:00:00"),
            ]
        }
        self.assertFalse(chart_eligibility(two_dates)["case_starts"]["eligible"])

        three_dates = {
            "cases": [
                self._case("c1", 1, 2, "2026-01-15 09:00:00"),
                self._case("c2", 2, 3, "2026-01-16 09:00:00"),
                self._case("c3", 2, 3, "2026-01-17 10:00:00"),
            ]
        }
        self.assertTrue(chart_eligibility(three_dates)["case_starts"]["eligible"])

        flags_only = {
            "variants": [{"activities": ["A"], "count": 2}],
            "cases": [
                self._case("c1", 1, 2, "2026-01-15 09:00:00", False),
                self._case("c2", 2, 3, "2026-01-16 09:00:00", True),
            ],
        }
        e = chart_eligibility(flags_only)
        self._assert_reasons_clean(e)
        self.assertTrue(e["duration_by_path"]["eligible"])

        one_path = {
            "variants": [{"activities": ["A"], "count": 2}],
            "cases": [
                self._case("c1", 1, 2, "2026-01-15 09:00:00", False),
                self._case("c2", 2, 3, "2026-01-16 09:00:00", False),
            ],
        }
        self.assertFalse(
            chart_eligibility(one_path)["duration_by_path"]["eligible"]
        )

        two_variants = {"variants": [{"activities": ["A"]}, {"activities": ["B"]}]}
        self.assertTrue(
            chart_eligibility(two_variants)["duration_by_path"]["eligible"]
        )


class HighlightsAndPlanTest(unittest.TestCase, RulePlanContractMixin):
    def test_waits_and_quality_highlights(self):
        waits = [1.0, 2.0, 3.0, 10.0]
        rows = []
        for i, wait in enumerate(waits):
            cid = f"c{i}"
            a = BASE
            b = a + timedelta(hours=wait)
            c = b + timedelta(hours=0.25)
            rows.extend([row(cid, "A", a), row(cid, "B", b), row(cid, "C", c)])
        df = pd.DataFrame(rows)
        analysis = api.analyze(df)

        quality = {"excluded_events": 3, "out_of_order_events": 2}
        facts = compute_facts(df, quality=quality)
        plan = build_rule_plan(analysis, facts)
        self.assert_plan_valid(analysis, facts, plan)

        fmap = fact_map(facts)
        highlight_ids = {h["fact_id"] for h in plan["highlights"]}
        top_wait = max(
            by_type(facts, "wait_edge"),
            key=lambda f: f["metrics"]["total_wait_hours"],
        )
        self.assertIn(top_wait["id"], highlight_ids)
        dq = by_type(facts, "data_quality")[0]
        self.assertGreater(dq["score"], 0.0)
        self.assertIn(dq["id"], highlight_ids)
        self.assertEqual(fmap[dq["id"]]["type"], "data_quality")
        self.assertIn("These findings describe correlations, not causes.", plan["caveats"])
        self.assertIn(
            "Data quality issues may affect the counts and durations shown.",
            plan["caveats"],
        )
        self.assertEqual(plan, build_rule_plan(analysis, facts))

        # Without quality problems there is no data-quality highlight.
        clean_facts = compute_facts(df)
        clean_plan = build_rule_plan(analysis, clean_facts)
        self.assert_plan_valid(analysis, clean_facts, clean_plan)
        clean_fmap = fact_map(clean_facts)
        clean_highlight_types = {
            clean_fmap[h["fact_id"]]["type"] for h in clean_plan["highlights"]
        }
        self.assertNotIn("data_quality", clean_highlight_types)

    def test_rich_log_caps_highlights_and_keeps_focus_refs_valid(self):
        date_counts = [
            (datetime(2026, 1, d, 9, 0, 0), 1) for d in range(15, 22)
        ] + [
            (datetime(2026, 1, d, 9, 0, 0), 1) for d in range(28, 32)
        ] + [
            (datetime(2026, 2, d, 9, 0, 0), 1) for d in (1, 2)
        ] + [(datetime(2026, 2, 3, 9, 0, 0), 3)]

        rows = []
        idx = 0
        for start, count in date_counts:
            for _ in range(count):
                cid = f"case_{idx}"
                region = "North" if idx % 2 == 0 else "South"
                if idx == 8:
                    acts = ["A", "X", "Y", "C"]
                    offsets = [0, 10, 60, 100]
                elif idx == 9:
                    acts = ["A", "B", "A", "B", "C"]
                    offsets = [0, 1, 2, 3, 4]
                elif idx == 10:
                    acts = ["A", "B", "B", "C"]
                    offsets = [0, 1, 2, 3]
                else:
                    acts = ["A", "B", "C"]
                    offsets = [0, 1, 2]
                for event_i, (act, offset) in enumerate(zip(acts, offsets)):
                    if idx % 2 == 0 and event_i == 1:
                        resource = "Bob"
                    else:
                        resource = "Alice"
                    dt = start + timedelta(hours=offset)
                    rows.append(
                        row(
                            cid,
                            act,
                            dt,
                            region=region,
                            **{"org:resource": resource},
                        )
                    )
                idx += 1

        df = pd.DataFrame(rows)
        quality = {
            "excluded_events": 2,
            "invalid_events": 1,
            "out_of_order_events": 1,
            "fixed_rows": 1,
            "total_source_rows": len(df) + 5,
        }
        analysis = api.analyze(df)
        facts = compute_facts(df, quality=quality)
        plan = build_rule_plan(analysis, facts)
        self.assert_plan_valid(analysis, facts, plan)

        fact_types = {f["type"] for f in facts}
        for expected in (
            "wait_edge",
            "variant_slow",
            "variant_tail",
            "rework_repeat",
            "duration_outliers",
            "data_quality",
            "segment",
            "resource_workload",
            "resource_handover",
            "volume_starts",
        ):
            self.assertIn(expected, fact_types)
        self.assertTrue(
            "rework_loop" in fact_types or "rework_self_loop" in fact_types
        )

        self.assertLessEqual(len(plan["highlights"]), 6)
        highlight_ids = {h["fact_id"] for h in plan["highlights"]}
        fmap = fact_map(facts)
        top_wait = max(
            by_type(facts, "wait_edge"),
            key=lambda f: f["metrics"]["total_wait_hours"],
        )
        self.assertIn(top_wait["id"], highlight_ids)
        dq = by_type(facts, "data_quality")[0]
        self.assertIn(dq["id"], highlight_ids)
        self.assertTrue(all(fmap[fid]["type"] for fid in highlight_ids))

        # No resource names ever leak into facts or the plan.
        self.assertNotIn("Alice", json.dumps(facts, default=str))
        self.assertNotIn("Bob", json.dumps(facts, default=str))
        self.assertNotIn("Alice", json.dumps(plan, default=str))
        self.assertNotIn("Bob", json.dumps(plan, default=str))
        self.assertLessEqual(len(plan["diagram"]["focus_refs"]), 4)
        self.assertEqual(plan, build_rule_plan(analysis, facts))


if __name__ == "__main__":
    unittest.main()
