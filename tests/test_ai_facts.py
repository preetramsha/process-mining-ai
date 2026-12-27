"""Tests for ai.facts.compute_facts(): deterministic, privacy-safe facts."""

import json
import math
import re
import unittest
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

import api
from ai.facts import (
    MAX_SEGMENT_ATTRIBUTES,
    MIN_SEGMENT_GROUP_SIZE,
    compute_facts,
    fact_map,
    facts_digest,
)
from ai.plan import chart_eligibility


def fmt(dt: datetime) -> str:
    # DD/MM/YYYY so pd.to_datetime(dayfirst=True) is unambiguous.
    return dt.strftime("%d/%m/%Y %H:%M:%S")


def ts(dt: datetime) -> str:
    return fmt(dt)


def row(case_id, activity, dt, **attrs):
    data = {"case_id": case_id, "activity": activity, "timestamp": fmt(dt)}
    data.update(attrs)
    return data


def by_type(facts, fact_type):
    return [f for f in facts if f["type"] == fact_type]


def fact_for(facts, fact_type, **ref_filters):
    for f in by_type(facts, fact_type):
        refs = f["refs"]
        if all(refs.get(k) == v for k, v in ref_filters.items()):
            return f
    raise AssertionError(f"No {fact_type} fact matching {ref_filters}")


BASE = datetime(2026, 1, 15, 9, 0, 0)


class FactsTestContractMixin:
    def assert_fact_contract(self, fact):
        self.assertEqual(
            set(fact.keys()), {"id", "type", "refs", "metrics", "sample_size", "score"}
        )
        self.assertRegex(fact["id"], r"^[a-z_]+_[0-9a-f]{10}$")
        self.assertIsInstance(fact["type"], str)
        self.assertIsInstance(fact["refs"], dict)
        self.assertIsInstance(fact["metrics"], dict)
        self.assertIsInstance(fact["sample_size"], int)
        self.assertNotIsInstance(fact["sample_size"], bool)
        self.assertGreaterEqual(fact["sample_size"], 0)
        self.assertIsInstance(fact["score"], float)
        self.assertGreaterEqual(fact["score"], 0.0)
        self.assertLessEqual(fact["score"], 1.0)
        for key, value in fact["metrics"].items():
            if fact["type"] == "segment" and key == "by_group":
                self.assertIsInstance(value, dict)
                for group, group_metrics in value.items():
                    self.assertIsInstance(group, str)
                    for metric_name, metric_value in group_metrics.items():
                        self.assertIsInstance(metric_value, (int, float), metric_name)
                        self.assertNotIsInstance(metric_value, bool)
                        self.assertTrue(math.isfinite(metric_value))
            else:
                self.assertIsInstance(value, (int, float), key)
                self.assertNotIsInstance(value, bool)
                self.assertTrue(math.isfinite(value), key)

    def assert_facts_valid(self, facts):
        self.assertTrue(facts)
        ids = [f["id"] for f in facts]
        self.assertEqual(len(ids), len(set(ids)), "fact ids must be unique")
        for fact in facts:
            self.assert_fact_contract(fact)
        # Canonical JSON must not contain NaN / Infinity.
        json.dumps(facts, allow_nan=False)


class OneCaseZeroDurationTest(unittest.TestCase, FactsTestContractMixin):
    def test_one_event_case_no_crash_and_hidden_charts(self):
        df = pd.DataFrame([row("c1", "A", BASE)])
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        overview = by_type(facts, "wait_overview")[0]
        self.assertEqual(overview["metrics"]["edge_count"], 0)
        self.assertEqual(overview["metrics"]["total_wait_hours"], 0)
        self.assertEqual(overview["metrics"]["edges_with_wait"], 0)
        self.assertEqual(overview["sample_size"], 1)
        self.assertEqual(by_type(facts, "wait_edge"), [])

        dist = by_type(facts, "duration_distribution")[0]
        for key in ("avg_hours", "median_hours", "p90_hours", "max_hours", "min_hours"):
            self.assertEqual(dist["metrics"][key], 0.0)
        self.assertEqual(dist["metrics"]["zero_duration_cases"], 1)
        self.assertEqual(dist["metrics"]["case_count"], 1)
        self.assertEqual(dist["metrics"]["skew"], 0.0)

        summary = by_type(facts, "variant_summary")[0]
        self.assertEqual(summary["metrics"]["count"], 1)
        self.assertEqual(summary["metrics"]["share_pct"], 100.0)
        self.assertEqual(summary["refs"]["variant_index"], 0)
        self.assertEqual(summary["refs"]["activities"], ["A"])
        self.assertEqual(summary["sample_size"], 1)

        self.assertEqual(by_type(facts, "volume_starts"), [])
        self.assertEqual(by_type(facts, "variant_tail"), [])
        self.assertEqual(by_type(facts, "variant_slow"), [])

        analysis = api.analyze(df)
        eligibility = chart_eligibility(analysis)
        for chart_id in ("case_duration", "duration_by_path", "duration_vs_events"):
            self.assertFalse(eligibility[chart_id]["eligible"], chart_id)

    def test_empty_dataframe_returns_empty_list(self):
        self.assertEqual(compute_facts(pd.DataFrame()), [])
        empty = pd.DataFrame(columns=["case_id", "activity", "timestamp"])
        self.assertEqual(compute_facts(empty), [])


class WaitMetricsTest(unittest.TestCase, FactsTestContractMixin):
    def test_wait_edge_metrics(self):
        ab_waits = [1.0, 2.0, 4.0, 10.0]
        rows = []
        for i, ab in enumerate(ab_waits):
            cid = f"c{i}"
            a = BASE
            b = a + timedelta(hours=ab)
            c = b + timedelta(hours=0.5)
            rows.extend(
                [
                    row(cid, "A", a),
                    row(cid, "B", b),
                    row(cid, "C", c),
                ]
            )
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        edge = fact_for(facts, "wait_edge", edge={"source": "A", "target": "B"})
        m = edge["metrics"]
        self.assertEqual(m["count"], 4)
        self.assertAlmostEqual(m["avg_hours"], 4.25, places=4)
        self.assertAlmostEqual(m["median_hours"], 3.0, places=4)
        self.assertAlmostEqual(m["p90_hours"], 8.2, places=4)
        self.assertAlmostEqual(m["max_hours"], 10.0, places=4)
        self.assertAlmostEqual(m["total_wait_hours"], 17.0, places=4)
        self.assertAlmostEqual(m["share_of_total_wait"], 17.0 / 19.0, places=4)
        self.assertAlmostEqual(m["pct_of_avg_case"], 4.25 / 4.75, places=4)
        # total = avg * count
        self.assertAlmostEqual(
            m["total_wait_hours"], m["avg_hours"] * m["count"], places=4
        )
        self.assertEqual(edge["sample_size"], 4)
        self.assertEqual(edge["refs"]["edge"], {"source": "A", "target": "B"})
        self.assertEqual(edge["refs"]["nodes"], ["A", "B"])

        overview = by_type(facts, "wait_overview")[0]
        om = overview["metrics"]
        self.assertEqual(om["edge_count"], 2)
        self.assertAlmostEqual(om["total_wait_hours"], 19.0, places=4)
        self.assertAlmostEqual(om["max_avg_hours"], 4.25, places=4)
        self.assertAlmostEqual(om["max_total_wait_hours"], 17.0, places=4)
        self.assertEqual(om["edges_with_wait"], 2)
        self.assertEqual(overview["sample_size"], 12)
        self.assertLess(overview["score"], 0.2)


class VariantsTest(unittest.TestCase, FactsTestContractMixin):
    def test_variants_tail_and_slow(self):
        def case_rows(cid, activities, offsets_hours):
            return [
                row(cid, act, BASE + timedelta(hours=off))
                for act, off in zip(activities, offsets_hours)
            ]

        rows = []
        rows += case_rows("c1", ["A", "B", "C"], [0, 1, 2])  # 2h
        rows += case_rows("c2", ["A", "B", "C"], [0, 2, 4])  # 4h
        rows += case_rows("c3", ["A", "B", "C"], [0, 3, 6])  # 6h
        rows += case_rows("c4", ["A", "B", "D", "C"], [0, 5, 19, 20])  # 20h
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        summary = by_type(facts, "variant_summary")[0]
        sm = summary["metrics"]
        self.assertEqual(sm["count"], 3)
        self.assertAlmostEqual(sm["share_pct"], 75.0, places=4)
        self.assertAlmostEqual(sm["avg_hours"], 4.0, places=4)
        self.assertAlmostEqual(sm["median_hours"], 4.0, places=4)
        self.assertAlmostEqual(sm["p90_hours"], 5.6, places=4)
        self.assertEqual(summary["refs"], {"variant_index": 0, "activities": ["A", "B", "C"]})
        self.assertEqual(summary["sample_size"], 3)

        variant_facts = by_type(facts, "variant")
        self.assertEqual(len(variant_facts), 2)
        self.assertEqual(variant_facts[0]["refs"]["variant_index"], 0)
        self.assertEqual(variant_facts[0]["refs"]["activities"], ["A", "B", "C"])
        self.assertEqual(variant_facts[1]["refs"]["variant_index"], 1)
        self.assertEqual(
            variant_facts[1]["refs"]["activities"], ["A", "B", "D", "C"]
        )
        self.assertEqual(variant_facts[1]["metrics"]["count"], 1)
        self.assertAlmostEqual(variant_facts[1]["metrics"]["share_pct"], 25.0, places=4)
        self.assertAlmostEqual(variant_facts[1]["metrics"]["avg_hours"], 20.0, places=4)

        tail = by_type(facts, "variant_tail")[0]
        tm = tail["metrics"]
        self.assertEqual(tm["variant_count"], 1)
        self.assertEqual(tm["case_count"], 1)
        self.assertAlmostEqual(tm["share_pct"], 25.0, places=4)
        self.assertEqual(tm["single_case_variants"], 1)
        self.assertEqual(tail["refs"], {"variant_indices": [1]})
        self.assertEqual(tail["sample_size"], 1)

        slow_facts = by_type(facts, "variant_slow")
        self.assertEqual(len(slow_facts), 1)
        slow = slow_facts[0]
        self.assertEqual(slow["refs"], {"variant_index": 1, "activities": ["A", "B", "D", "C"]})
        sm2 = slow["metrics"]
        self.assertAlmostEqual(sm2["avg_hours"], 20.0, places=4)
        self.assertAlmostEqual(sm2["main_avg_hours"], 4.0, places=4)
        self.assertAlmostEqual(sm2["ratio"], 5.0, places=4)
        self.assertEqual(sm2["count"], 1)
        self.assertAlmostEqual(sm2["share_pct"], 25.0, places=4)
        self.assertEqual(slow["sample_size"], 1)

        # Variant indices line up with api.analyze ordering.
        analysis = api.analyze(df)
        self.assertEqual(
            [list(v["activities"]) for v in analysis["variants"]],
            [["A", "B", "C"], ["A", "B", "D", "C"]],
        )


class ReworkTest(unittest.TestCase, FactsTestContractMixin):
    def test_rework_repeat_self_loop_and_loop(self):
        def seq_rows(cid, acts):
            return [
                row(cid, act, BASE + timedelta(hours=i)) for i, act in enumerate(acts)
            ]

        rows = []
        rows += seq_rows("c1", ["A", "B", "A", "B", "A"])
        rows += seq_rows("c2", ["C", "C", "D"])
        rows += seq_rows("c3", ["E", "F", "E"])
        rows += seq_rows("c4", ["G", "H"])
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        repeat = by_type(facts, "rework_repeat")[0]
        rm = repeat["metrics"]
        self.assertEqual(rm["case_count"], 3)
        self.assertAlmostEqual(rm["share_pct"], 75.0, places=4)
        self.assertEqual(rm["extra_events"], 5)
        self.assertEqual(rm["total_cases"], 4)
        self.assertEqual(repeat["refs"]["nodes"], ["A", "B", "C", "E"])
        self.assertEqual(repeat["sample_size"], 4)

        self_loops = by_type(facts, "rework_self_loop")
        self.assertEqual(len(self_loops), 1)
        c_loop = self_loops[0]
        self.assertEqual(c_loop["refs"]["nodes"], ["C"])
        self.assertEqual(
            c_loop["refs"]["edges"], [{"source": "C", "target": "C"}]
        )
        self.assertEqual(c_loop["metrics"]["occurrences"], 1)
        self.assertEqual(c_loop["metrics"]["case_count"], 1)
        self.assertAlmostEqual(c_loop["metrics"]["share_cases_pct"], 25.0, places=4)
        self.assertEqual(c_loop["sample_size"], 1)

        loops = by_type(facts, "rework_loop")
        by_pair = {tuple(f["refs"]["nodes"]): f for f in loops}
        self.assertEqual(set(by_pair), {("A", "B"), ("B", "A"), ("E", "F")})
        self.assertEqual(by_pair[("A", "B")]["metrics"]["occurrences"], 2)
        self.assertEqual(by_pair[("A", "B")]["metrics"]["case_count"], 1)
        self.assertEqual(by_pair[("A", "B")]["sample_size"], 2)
        self.assertEqual(by_pair[("B", "A")]["metrics"]["occurrences"], 1)
        self.assertEqual(by_pair[("E", "F")]["metrics"]["occurrences"], 1)
        self.assertEqual(by_pair[("E", "F")]["sample_size"], 1)


class EndingsTest(unittest.TestCase, FactsTestContractMixin):
    def test_endings_counts_shares_and_unfinished(self):
        rows = [
            row("c1", "StartA", BASE),
            row("c1", "Mid", BASE + timedelta(hours=1)),
            row("c1", "EndA", BASE + timedelta(hours=2)),
            row("c2", "StartA", BASE),
            row("c2", "EndA", BASE + timedelta(hours=1)),
            row("c3", "StartA", BASE + timedelta(hours=10)),
            row("c3", "EndA", BASE + timedelta(hours=11)),
            row("c4", "StartB", BASE),
            row("c4", "X", BASE + timedelta(hours=1)),
            row("c4", "EndB", BASE + timedelta(hours=2)),
            row("c5", "StartC", BASE),
        ]
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        starts = {
            f["refs"]["nodes"][0]: f for f in by_type(facts, "ending_start")
        }
        self.assertEqual(set(starts), {"StartA", "StartB", "StartC"})
        self.assertEqual(starts["StartA"]["metrics"]["count"], 3)
        self.assertAlmostEqual(starts["StartA"]["metrics"]["share_pct"], 60.0, places=4)
        self.assertEqual(starts["StartA"]["metrics"]["total_cases"], 5)
        self.assertEqual(starts["StartA"]["sample_size"], 3)
        self.assertEqual(starts["StartB"]["metrics"]["count"], 1)
        self.assertAlmostEqual(starts["StartB"]["metrics"]["share_pct"], 20.0, places=4)
        self.assertLess(starts["StartA"]["score"], starts["StartB"]["score"])
        self.assertLess(starts["StartA"]["score"], starts["StartC"]["score"])

        ends = {f["refs"]["nodes"][0]: f for f in by_type(facts, "ending_end")}
        self.assertEqual(set(ends), {"EndA", "EndB", "StartC"})
        self.assertEqual(ends["EndA"]["metrics"]["count"], 3)
        self.assertAlmostEqual(ends["EndA"]["metrics"]["share_pct"], 60.0, places=4)
        self.assertEqual(ends["EndB"]["metrics"]["count"], 1)
        self.assertEqual(ends["StartC"]["metrics"]["count"], 1)
        self.assertLess(ends["EndA"]["score"], ends["EndB"]["score"])

        unfinished = by_type(facts, "ending_unfinished")[0]
        um = unfinished["metrics"]
        self.assertEqual(um["case_count"], 2)
        self.assertAlmostEqual(um["share_pct"], 40.0, places=4)
        self.assertEqual(um["single_event_cases"], 1)
        self.assertEqual(um["non_dominant_end_cases"], 2)
        self.assertEqual(um["total_cases"], 5)
        self.assertEqual(unfinished["refs"]["case_ids"], ["c4", "c5"])
        self.assertEqual(unfinished["sample_size"], 2)

    def test_unfinished_emitted_with_zero_when_all_end_same(self):
        rows = [
            row("c1", "A", BASE),
            row("c1", "B", BASE + timedelta(hours=1)),
            row("c2", "A", BASE),
            row("c2", "B", BASE + timedelta(hours=1)),
        ]
        facts = compute_facts(pd.DataFrame(rows))
        unfinished = by_type(facts, "ending_unfinished")[0]
        self.assertEqual(unfinished["metrics"]["case_count"], 0)
        self.assertEqual(unfinished["sample_size"], 0)
        self.assertEqual(unfinished["score"], 0.0)
        self.assertEqual(unfinished["refs"]["case_ids"], [])


class DurationTest(unittest.TestCase, FactsTestContractMixin):
    def test_duration_distribution_and_iqr_outlier(self):
        durations = [1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 100.0]
        rows = []
        for i, hours in enumerate(durations):
            cid = f"c{i:02d}"
            rows.append(row(cid, "A", BASE))
            rows.append(row(cid, "B", BASE + timedelta(hours=hours)))
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        dist = by_type(facts, "duration_distribution")[0]
        dm = dist["metrics"]
        self.assertEqual(dm["case_count"], 11)
        self.assertAlmostEqual(dm["avg_hours"], sum(durations) / 11, places=4)
        self.assertAlmostEqual(
            dm["median_hours"], float(np.percentile(durations, 50)), places=4
        )
        self.assertAlmostEqual(
            dm["p90_hours"], float(np.percentile(durations, 90)), places=4
        )
        self.assertAlmostEqual(dm["max_hours"], 100.0, places=4)
        self.assertAlmostEqual(dm["min_hours"], 1.0, places=4)
        self.assertGreater(dm["skew"], 0.0)
        self.assertEqual(dm["zero_duration_cases"], 0)
        self.assertEqual(dist["sample_size"], 11)

        q1 = float(np.percentile(durations, 25))
        q3 = float(np.percentile(durations, 75))
        expected_threshold = q3 + 1.5 * (q3 - q1)
        outliers = by_type(facts, "duration_outliers")
        self.assertEqual(len(outliers), 1)
        out = outliers[0]
        om = out["metrics"]
        self.assertEqual(om["outlier_count"], 1)
        self.assertAlmostEqual(om["share_pct"], 100.0 / 11, places=4)
        self.assertAlmostEqual(om["threshold_hours"], expected_threshold, places=4)
        self.assertAlmostEqual(om["max_outlier_hours"], 100.0, places=4)
        self.assertEqual(om["total_cases"], 11)
        self.assertEqual(out["refs"]["case_ids"], ["c10"])
        self.assertEqual(out["sample_size"], 1)

    def test_no_outliers_when_durations_identical(self):
        rows = []
        for i in range(4):
            cid = f"c{i}"
            rows.append(row(cid, "A", BASE))
            rows.append(row(cid, "B", BASE + timedelta(hours=2)))
        facts = compute_facts(pd.DataFrame(rows))
        self.assertEqual(by_type(facts, "duration_outliers"), [])


class VolumeTest(unittest.TestCase, FactsTestContractMixin):
    @staticmethod
    def single_event_frame(dates):
        rows = []
        for i, (year, month, day) in enumerate(dates):
            rows.append(row(f"c{i}", "Start", datetime(year, month, day, 9, 0, 0)))
        return pd.DataFrame(rows)

    def test_short_span_has_no_volume_fact(self):
        # Seven distinct dates but only a six-day span.
        short_span = [(2026, 1, d) for d in range(15, 22)]
        facts = compute_facts(self.single_event_frame(short_span))
        self.assertEqual(by_type(facts, "volume_starts"), [])

        # Five distinct dates spanning nineteen days.
        short_distinct = [
            (2026, 1, 15),
            (2026, 1, 18),
            (2026, 1, 21),
            (2026, 1, 25),
            (2026, 2, 3),
        ]
        facts = compute_facts(self.single_event_frame(short_distinct))
        self.assertEqual(by_type(facts, "volume_starts"), [])

    def test_long_span_with_gap_and_spike(self):
        counts = {}
        for day in range(15, 22):
            counts[(2026, 1, day)] = 1
        for day in (28, 29, 30, 31):
            counts[(2026, 1, day)] = 1
        for day in (1, 2):
            counts[(2026, 2, day)] = 1
        counts[(2026, 2, 3)] = 3

        rows = []
        idx = 0
        for (year, month, day), n in counts.items():
            for _ in range(n):
                rows.append(
                    row(f"c{idx}", "Start", datetime(year, month, day, 9, 0, 0))
                )
                idx += 1
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        volume = by_type(facts, "volume_starts")[0]
        vm = volume["metrics"]
        self.assertEqual(vm["distinct_days"], 14)
        self.assertEqual(vm["span_days"], 19)
        self.assertEqual(vm["total_cases"], 16)
        self.assertEqual(vm["gap_days"], 6)
        self.assertEqual(vm["max_gap_days"], 6)
        self.assertEqual(vm["peak_cases"], 3)

        daily = [1] * 7 + [0] * 6 + [1] * 6 + [3]
        mean = sum(daily) / len(daily)
        std = float(np.std(daily))
        expected_z = (3 - mean) / std
        self.assertAlmostEqual(vm["mean_per_day"], mean, places=4)
        self.assertAlmostEqual(vm["peak_zscore"], expected_z, places=4)
        self.assertEqual(volume["refs"]["peak_dates"], ["2026-02-03"])
        self.assertEqual(
            volume["refs"]["gap_dates"],
            [f"2026-01-{d}" for d in range(22, 28)],
        )
        self.assertEqual(volume["sample_size"], 16)


class SegmentsTest(unittest.TestCase, FactsTestContractMixin):
    def test_segment_groups_threshold_and_spreads(self):
        rows = []

        def add_case(cid, variant, region, tier):
            if variant == "main":
                acts = ["A", "B", "C"]
                offsets = [0, 1, 2]
            else:
                acts = ["A", "B", "B", "C"]
                offsets = [0, 1, 2, 4]
            notes = ["open", "mid", "close", "done"][: len(acts)]
            for act, off, note in zip(acts, offsets, notes):
                rows.append(
                    row(
                        cid,
                        act,
                        BASE + timedelta(hours=off),
                        region=region,
                        tier=tier,
                        note=note,
                    )
                )

        for i in range(5):
            add_case(f"n_main_{i}", "main", "North", "Big")
        for i in range(5):
            add_case(f"n_rew_{i}", "rework", "North", "Big")
        for i in range(6):
            add_case(f"s_{i}", "main", "South", "Big")
        for i in range(2):
            add_case(f"t_{i}", "main", "Tiny", "Small")
        for i in range(2):
            add_case(f"e_{i}", "main", "", "Small")
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        segments = by_type(facts, "segment")
        self.assertEqual(len(segments), 1)
        segment = segments[0]
        self.assertEqual(segment["refs"], {"attribute": "region", "groups": ["North", "South"]})
        sm = segment["metrics"]
        self.assertEqual(sm["group_count"], 2)
        self.assertEqual(sm["eligible_groups"], 2)
        self.assertEqual(sm["min_group_size"], 5)
        self.assertEqual(sm["sample_size"], 16)
        self.assertAlmostEqual(sm["avg_hours_spread"], 1.0, places=4)
        self.assertAlmostEqual(sm["rework_rate_spread"], 0.5, places=4)
        self.assertAlmostEqual(sm["variant_mix_spread"], 0.5, places=4)
        self.assertEqual(set(sm["by_group"]), {"North", "South"})
        north = sm["by_group"]["North"]
        south = sm["by_group"]["South"]
        self.assertEqual(north["cases"], 10)
        self.assertAlmostEqual(north["avg_hours"], 3.0, places=4)
        self.assertAlmostEqual(north["rework_rate"], 0.5, places=4)
        self.assertAlmostEqual(north["variant_share"], 0.5, places=4)
        self.assertEqual(south["cases"], 6)
        self.assertAlmostEqual(south["avg_hours"], 2.0, places=4)
        self.assertAlmostEqual(south["rework_rate"], 0.0, places=4)
        self.assertAlmostEqual(south["variant_share"], 1.0, places=4)
        self.assertEqual(segment["sample_size"], 16)
        self.assertGreater(segment["score"], 0.0)

        # Event-level / single-group attributes never produce a segment fact.
        attributes = {f["refs"]["attribute"] for f in segments}
        self.assertNotIn("note", attributes)
        self.assertNotIn("tier", attributes)

    def test_segment_constants_exported(self):
        self.assertEqual(MIN_SEGMENT_GROUP_SIZE, 5)
        self.assertEqual(MAX_SEGMENT_ATTRIBUTES, 12)


class ResourcesTest(unittest.TestCase, FactsTestContractMixin):
    def test_resource_facts_present_and_names_never_leak(self):
        def case_rows(cid, resources):
            acts = ["A", "B", "C"]
            return [
                row(cid, act, BASE + timedelta(hours=i), **{"org:resource": res})
                for i, (act, res) in enumerate(zip(acts, resources))
            ]

        rows = []
        rows += case_rows("c1", ["Alice", "Alice", "Bob"])
        rows += case_rows("c2", ["Bob", "Alice", "Alice"])
        rows += case_rows("c3", ["Alice", "Alice", "Alice"])
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)

        workload = by_type(facts, "resource_workload")[0]
        wm = workload["metrics"]
        self.assertEqual(wm["resource_count"], 2)
        self.assertEqual(wm["event_count"], 9)
        self.assertEqual(wm["top_events"], 7)
        self.assertAlmostEqual(wm["top_share_pct"], 7.0 / 9.0 * 100.0, places=4)
        self.assertAlmostEqual(wm["hhi"], (7 / 9) ** 2 + (2 / 9) ** 2, places=4)
        self.assertEqual(workload["refs"], {"attribute": "org:resource"})
        self.assertEqual(workload["sample_size"], 9)

        handover = by_type(facts, "resource_handover")[0]
        hm = handover["metrics"]
        self.assertEqual(hm["case_count"], 3)
        self.assertEqual(hm["handover_cases"], 2)
        self.assertAlmostEqual(hm["handover_share_pct"], 200.0 / 3.0, places=4)
        self.assertAlmostEqual(hm["avg_handovers_per_case"], 2.0 / 3.0, places=4)
        self.assertEqual(hm["max_handovers"], 1)
        self.assertEqual(handover["refs"], {})
        self.assertEqual(handover["sample_size"], 3)

        serialized = json.dumps(facts, default=str)
        self.assertNotIn("Alice", serialized)
        self.assertNotIn("Bob", serialized)

    def test_no_resource_facts_without_resource_column(self):
        rows = [
            row("c1", "A", BASE),
            row("c1", "B", BASE + timedelta(hours=1)),
        ]
        facts = compute_facts(pd.DataFrame(rows))
        self.assertEqual(by_type(facts, "resource_workload"), [])
        self.assertEqual(by_type(facts, "resource_handover"), [])

    def test_resource_auto_detect_and_explicit_column(self):
        rows = [
            row("c1", "A", BASE, Resource="R1"),
            row("c1", "B", BASE + timedelta(hours=1), Resource="R2"),
            row("c2", "A", BASE, Resource="R2"),
            row("c2", "B", BASE + timedelta(hours=1), Resource="R1"),
        ]
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        workload = by_type(facts, "resource_workload")
        self.assertEqual(len(workload), 1)
        self.assertEqual(workload[0]["refs"], {"attribute": "Resource"})

        rows_op = [
            row("c1", "A", BASE, Operator="Op1"),
            row("c1", "B", BASE + timedelta(hours=1), Operator="Op2"),
        ]
        df_op = pd.DataFrame(rows_op)
        self.assertEqual(by_type(compute_facts(df_op), "resource_workload"), [])
        facts_op = compute_facts(df_op, resource_column="Operator")
        self.assertEqual(len(by_type(facts_op, "resource_workload")), 1)
        self.assertEqual(
            by_type(facts_op, "resource_workload")[0]["refs"],
            {"attribute": "Operator"},
        )

    def test_case_constant_resource_column_is_not_a_segment(self):
        rows = []
        for i in range(10):
            cid = f"c{i}"
            res = "Alice" if i < 5 else "Bob"
            rows.append(row(cid, "A", BASE, **{"org:resource": res}))
            rows.append(
                row(cid, "B", BASE + timedelta(hours=1), **{"org:resource": res})
            )
        facts = compute_facts(pd.DataFrame(rows))
        for segment in by_type(facts, "segment"):
            self.assertNotEqual(segment["refs"]["attribute"], "org:resource")
        self.assertNotIn("Alice", json.dumps(facts, default=str))
        self.assertNotIn("Bob", json.dumps(facts, default=str))


class DataQualityTest(unittest.TestCase, FactsTestContractMixin):
    def test_quality_metrics_and_refs(self):
        data = [
            ("c1", "A", BASE, "ok", "5"),
            ("c1", "A", BASE, None, ""),
            ("c1", "B", BASE + timedelta(hours=1), "ok", "7"),
            ("c2", "A", BASE + timedelta(hours=2), "ok", "8"),
            ("c2", "B", BASE + timedelta(hours=2), "", "9"),
            ("c3", "C", BASE + timedelta(days=1), "ok", "10"),
        ]
        rows = [
            {"case_id": cid, "activity": act, "timestamp": fmt(dt), "note": note, "cost": cost}
            for cid, act, dt, note, cost in data
        ]
        df = pd.DataFrame(rows)
        quality = {
            "excluded_events": 4,
            "invalid_events": 2,
            "out_of_order_events": 3,
            "fixed_rows": 1,
            "total_source_rows": 12,
        }
        facts = compute_facts(df, quality=quality)
        self.assert_facts_valid(facts)

        dq = by_type(facts, "data_quality")[0]
        dm = dq["metrics"]
        self.assertEqual(dm["total_events"], 6)
        self.assertEqual(dm["total_source_rows"], 12)
        self.assertEqual(dm["excluded_events"], 4)
        self.assertEqual(dm["invalid_events"], 2)
        self.assertEqual(dm["out_of_order_events"], 3)
        self.assertEqual(dm["fixed_rows"], 1)
        self.assertEqual(dm["duplicate_events"], 2)
        self.assertEqual(dm["identical_timestamps"], 2)
        self.assertEqual(dm["missing_values"], 3)
        self.assertEqual(dm["single_event_cases"], 1)
        self.assertEqual(dq["refs"]["columns_with_missing"], ["cost", "note"])
        self.assertEqual(dq["sample_size"], 6)
        self.assertGreater(dq["score"], 0.0)

    def test_clean_log_quality_score_zero_and_defaults(self):
        rows = [
            row("c1", "A", BASE),
            row("c1", "B", BASE + timedelta(hours=1)),
            row("c2", "A", BASE),
            row("c2", "B", BASE + timedelta(hours=1)),
        ]
        df = pd.DataFrame(rows)
        facts = compute_facts(df)
        self.assert_facts_valid(facts)
        dq = by_type(facts, "data_quality")[0]
        dm = dq["metrics"]
        self.assertEqual(dm["excluded_events"], 0)
        self.assertEqual(dm["invalid_events"], 0)
        self.assertEqual(dm["fixed_rows"], 0)
        self.assertEqual(dm["out_of_order_events"], 0)
        self.assertEqual(dm["duplicate_events"], 0)
        self.assertEqual(dm["identical_timestamps"], 0)
        self.assertEqual(dm["missing_values"], 0)
        self.assertEqual(dm["single_event_cases"], 0)
        self.assertEqual(dm["total_source_rows"], 0)
        self.assertEqual(dq["refs"]["columns_with_missing"], [])
        self.assertEqual(dq["score"], 0.0)

        partial = compute_facts(df, quality={"excluded_events": 2})
        pdq = by_type(partial, "data_quality")[0]
        self.assertEqual(pdq["metrics"]["excluded_events"], 2)
        self.assertEqual(pdq["metrics"]["invalid_events"], 0)
        self.assertGreater(pdq["score"], 0.0)


class DeterminismAndNormalizationTest(unittest.TestCase, FactsTestContractMixin):
    def test_determinism_digest_aliases_and_no_mutation(self):
        legacy = pd.DataFrame(
            [
                row("c2", "B", BASE + timedelta(hours=2), region="North"),
                row("c1", "A", BASE, region="South"),
                row("c1", "B", BASE + timedelta(hours=1), region="South"),
                row("c2", "A", BASE + timedelta(hours=1), region="North"),
            ]
        )
        original = legacy.copy(deep=True)

        first = compute_facts(legacy)
        second = compute_facts(legacy)
        pd.testing.assert_frame_equal(legacy, original)
        self.assertEqual(
            json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True)
        )
        self.assertEqual(facts_digest(first), facts_digest(second))
        self.assertEqual([f["id"] for f in first], [f["id"] for f in second])
        fmap = fact_map(first)
        self.assertEqual(set(fmap), {f["id"] for f in first})
        self.assert_facts_valid(first)

        xes = pd.DataFrame(
            {
                " case:concept:name ": legacy["case_id"],
                " concept:name ": legacy["activity"],
                " time:timestamp ": legacy["timestamp"],
                " region ": legacy["region"],
            }
        )
        xes_facts = compute_facts(xes)
        self.assertEqual(json.dumps(facts_digest(xes_facts)), json.dumps(facts_digest(first)))
        self.assertEqual(
            json.dumps(xes_facts, sort_keys=True), json.dumps(first, sort_keys=True)
        )
        self.assertNotEqual(facts_digest(first), facts_digest(compute_facts(legacy.iloc[:2])))


if __name__ == "__main__":
    unittest.main()
