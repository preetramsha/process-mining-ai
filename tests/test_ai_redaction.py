"""Tests for AI payload redaction and sharing levels (ai/redact.py)."""

import copy
import json
import unittest
from datetime import datetime, timedelta

import pandas as pd

import api
from ai.redact import (
    build_ai_payload,
    build_case_alias_map,
    case_alias,
    classify_column,
    is_sensitive_column,
    is_system_column,
    low_cardinality_values,
    payload_size_bytes,
)

SECRET_TEXT = "SECRET free text complaint about delayed shipment and billing error"
EMAIL = "secret.person@example.com"
RAW_CASE_IDS = ["CASE-SECRET-101", "CASE-SECRET-102", "CASE-SECRET-103", "CASE-SECRET-104"]
PLANTED_VALUES = [
    "Zelda Reporterton",
    "Yusuf Resolvovich",
    "Priya Claimant",
    "Omar Agent",
    "Nadia Adjuster",
    SECRET_TEXT,
    EMAIL,
    "CASE-SECRET-101",
    "CASE-SECRET-102",
    "CASE-SECRET-103",
    "CASE-SECRET-104",
    "SECRET",
]


def _make_log():
    cases = [
        ("CASE-SECRET-101", "High", "Billing", "Internal"),
        ("CASE-SECRET-102", "Low", "Delivery", "External"),
        ("CASE-SECRET-103", "High", "Delivery", "Internal"),
        ("CASE-SECRET-104", "Low", "Billing", "External"),
    ]
    activities = ["Order Received", "Payment Processed", "Order Shipped", "Order Delivered"]
    base = datetime(2026, 1, 1, 9, 0, 0)
    rows = []
    for ci, (cid, priority, issue, utype) in enumerate(cases):
        for ai, activity in enumerate(activities):
            ts = base + timedelta(days=ci, hours=ai)
            rows.append({
                "case_id": cid,
                "activity": activity,
                "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "Reporter": "Zelda Reporterton",
                "Resolver": "Yusuf Resolvovich",
                "Short Description": SECRET_TEXT,
                "claimant_name": "Priya Claimant",
                "agent_name": "Omar Agent",
                "adjuster_name": "Nadia Adjuster",
                "Priority": priority,
                "Issue Type": issue,
                "customer_email": EMAIL,
                "user_type": utype,
                "Extra Info": (
                    f"SECRET narrative {ci}-{ai} describing a long unique customer "
                    "situation with many words and personal context"
                ),
            })
    return pd.DataFrame(rows)


def _make_facts():
    secret_extra = (
        "SECRET narrative 0-0 describing a long unique customer situation "
        "with many words and personal context"
    )
    return [
        {
            "id": "f_unfinished",
            "type": "ending_unfinished",
            "refs": {"case_ids": ["CASE-SECRET-102", "CASE-SECRET-104"]},
            "metrics": {"cases": 2},
            "sample_size": 4,
            "score": 3.5,
        },
        {
            "id": "f_wait",
            "type": "wait_edge",
            "refs": {
                "edge": {"source": "Order Received", "target": "Payment Processed"},
                "nodes": ["Order Received", "Payment Processed"],
            },
            "metrics": {"count": 4, "avg_hours": 1.0, "max_hours": 1.0, "total_wait_hours": 4.0},
            "sample_size": 4,
            "score": 3.0,
        },
        {
            "id": "f_variant",
            "type": "variant",
            "refs": {
                "variant_index": 0,
                "activities": ["Order Received", "Payment Processed", "Order Shipped", "Order Delivered"],
            },
            "metrics": {"count": 4, "share_pct": 100.0},
            "sample_size": 4,
            "score": 2.8,
        },
        {
            "id": "f_outlier",
            "type": "duration_outliers",
            "refs": {"case_ids": ["CASE-SECRET-101", "CASE-SECRET-103"]},
            "metrics": {"outlier_cases": 1, "threshold_hours": 50.0},
            "sample_size": 4,
            "score": 2.5,
        },
        {
            "id": "f_seg_priority",
            "type": "segment",
            "refs": {"attribute": "Priority", "groups": ["High", "Low"]},
            "metrics": {
                "max_gap_hours": 4.0,
                "by_group": {
                    "High": {"cases": 2, "avg_hours": 5.0, "rework_rate": 0.0, "variant_share": 50.0},
                    "Low": {"cases": 2, "avg_hours": 9.0, "rework_rate": 0.0, "variant_share": 50.0},
                },
            },
            "sample_size": 4,
            "score": 2.0,
        },
        {
            "id": "f_seg_desc",
            "type": "segment",
            "refs": {"attribute": "Short Description", "groups": [SECRET_TEXT]},
            "metrics": {
                "max_gap_hours": 10.0,
                "by_group": {
                    SECRET_TEXT: {"cases": 1, "avg_hours": 2.0, "rework_rate": 0.0, "variant_share": 25.0},
                },
            },
            "sample_size": 4,
            "score": 1.5,
        },
        {
            "id": "f_seg_extra",
            "type": "segment",
            "refs": {"attribute": "Extra Info", "groups": [secret_extra]},
            "metrics": {
                "max_gap_hours": 2.0,
                "by_group": {
                    secret_extra: {"cases": 1, "avg_hours": 1.0, "rework_rate": 0.0, "variant_share": 25.0},
                },
            },
            "sample_size": 4,
            "score": 1.4,
        },
        {
            "id": "f_volume",
            "type": "volume_starts",
            "refs": {"peak_dates": ["2026-01-01"], "gap_dates": ["2026-01-03"]},
            "metrics": {"starts": 4, "peak_count": 2, "gap_days": 1},
            "sample_size": 4,
            "score": 1.2,
        },
        {
            "id": "f_res",
            "type": "resource_workload",
            "refs": {"attribute": "org:resource"},
            "metrics": {"max_cases": 4},
            "sample_size": 4,
            "score": 1.1,
        },
        {
            "id": "f_quality",
            "type": "data_quality",
            "refs": {"columns_with_missing": ["Issue Type"]},
            "metrics": {"missing_cells": 2},
            "sample_size": 16,
            "score": 1.0,
        },
        {
            "id": "f_hand",
            "type": "resource_handover",
            "refs": {},
            "metrics": {"handover_count": 2},
            "sample_size": 4,
            "score": 0.9,
        },
    ]


def _minimal_analysis(
    *, attributes=(), cases=(), dfg=None, variants=(), summary=None,
    case_attributes=None,
):
    return {
        "summary": summary or {
            "cases": 0, "events": 0, "activities": 0, "variants": 0,
            "avg_case_hours": 0.0, "max_case_hours": 0.0,
        },
        "dfg": dfg if dfg is not None else {
            "nodes": [], "edges": [], "node_frequency": {}, "node_avg_incoming_hours": {},
        },
        "variants": list(variants),
        "cases": list(cases),
        "attributes": list(attributes),
        "case_attributes": list(case_attributes if case_attributes is not None else attributes),
        "event_attributes": [],
    }


class RedactionTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.df = _make_log()
        cls.analysis = api.analyze(cls.df)
        cls.facts = _make_facts()

    def _serialized(self, payload):
        return json.dumps(payload, ensure_ascii=False)


class ColumnClassificationTest(unittest.TestCase):
    def test_sensitive_headers_detected(self):
        sensitive = [
            "Reporter", "Resolver", "Short Description", "claimant_name",
            "agent_name", "adjuster_name", "Customer Name", "customer name",
            "CustomerName", "case_id", "Case ID", "ticket_id", "uuid", "GUID",
            "record id", "customer_email", "Notes", "Description", "Free Text",
            "org:resource", "Resolver Name", "owner", "employee", "assignee",
        ]
        for name in sensitive:
            with self.subTest(name=name):
                self.assertTrue(is_sensitive_column(name), name)
                self.assertTrue(classify_column(name)["sensitive"], name)

    def test_safe_category_headers_not_blocked(self):
        safe = [
            "Priority", "Issue Type", "user_type", "type_of_accident",
            "car_make", "claimant_age", "type_of_policy", "region",
            "status", "customer_segment", "agent_region",
        ]
        for name in safe:
            with self.subTest(name=name):
                info = classify_column(name, pd.Series(["High", "Low"], name=name))
                self.assertFalse(info["sensitive"], (name, info))

    def test_content_heuristics(self):
        long_texts = pd.Series(
            [
                "Private narrative describing a long unique customer situation with many words",
                "Another completely different story about a delayed delivery and a refund request",
                "A third unique explanation involving several handovers and repeated contacts",
            ],
            name="Extra Info",
        )
        info = classify_column("Extra Info", long_texts)
        self.assertTrue(info["sensitive"])
        self.assertIn("content", info["reasons"])

        low_card = pd.Series(["High", "Low", "High"], name="Priority")
        self.assertFalse(classify_column("Priority", low_card)["sensitive"])
        # Content heuristics still apply even with an innocuous header.
        emails = pd.Series(["a@example.com", "b@example.com"], name="Ref")
        self.assertTrue(classify_column("Ref", emails)["sensitive"])
        urls = pd.Series(["https://example.com/a", "https://example.com/b"], name="Ref")
        self.assertTrue(classify_column("Ref", urls)["sensitive"])
        multiword = pd.Series(["one two three four", "five six seven eight"], name="Code")
        self.assertTrue(classify_column("Code", multiword)["sensitive"])

    def test_low_cardinality_values(self):
        self.assertEqual(
            low_cardinality_values(pd.Series(["Low", "High", "High"], name="Priority")),
            ["High", "Low"],
        )
        self.assertEqual(
            low_cardinality_values(pd.Series(["Only"], name="Priority")), ["Only"]
        )
        many = pd.Series([f"v{i}" for i in range(25)], name="Code")
        self.assertIsNone(low_cardinality_values(many, max_unique=20))
        self.assertIsNone(low_cardinality_values(pd.Series(["a", "b"], name="Reporter")))
        self.assertIsNone(low_cardinality_values(many, max_unique=20))
        long_texts = pd.Series(
            [
                "A long free text value that is definitely over the content threshold",
                "Another long free text value that is definitely over the threshold too",
            ],
            name="Ref",
        )
        self.assertIsNone(low_cardinality_values(long_texts))

    def test_case_alias_mapping_is_deterministic_and_sorted(self):
        mapping = build_case_alias_map(["CASE-B", "CASE-A", "CASE-C", "CASE-A"])
        self.assertEqual(
            mapping,
            {"CASE-A": "case_001", "CASE-B": "case_002", "CASE-C": "case_003"},
        )
        again = build_case_alias_map(["CASE-C", "CASE-B", "CASE-A"])
        self.assertEqual(mapping, again)
        self.assertEqual(case_alias(1), "case_001")
        self.assertEqual(case_alias(42), "case_042")
        self.assertEqual(case_alias(mapping), mapping)
        with self.assertRaises(TypeError):
            case_alias(True)
        many = build_case_alias_map([f"c{i:04d}" for i in range(1, 1002)])
        self.assertEqual(many["c0001"], "case_001")
        self.assertEqual(many["c1000"], "case_1000")
        self.assertEqual(many["c1001"], "case_1001")

    def test_system_columns(self):
        for name in ("source_row", "case_id", "Case ID", "Activity", "Timestamp", "case:concept:name", "concept:name", "time:timestamp"):
            self.assertTrue(is_system_column(name), name)
        for name in ("Priority", "Issue Type", "user_type", "Extra Info"):
            self.assertFalse(is_system_column(name), name)


class SharingLevelTest(RedactionTestBase):
    def test_level1_aggregates_redacts_everything_sensitive(self):
        payload = build_ai_payload(self.analysis, self.facts, sharing_level=1, sample_source=self.df)
        serialized = self._serialized(payload)

        for forbidden in PLANTED_VALUES:
            self.assertNotIn(forbidden, serialized, forbidden)
        self.assertNotIn('"High"', serialized)
        self.assertNotIn('"Low"', serialized)
        self.assertNotIn("2026-01-01", serialized)

        self.assertEqual(payload["meta"]["sharing_level"], 1)
        self.assertEqual(payload["meta"]["sharing_label"], "aggregates")
        self.assertNotIn("categories", payload)
        self.assertNotIn("sample_rows", payload)

        # aliases are present and raw case ids never are
        self.assertIn("case_001", serialized)
        by_id = {fact["id"]: fact for fact in payload["facts"]}
        self.assertEqual(by_id["f_unfinished"]["refs"], {"case_aliases": ["case_002", "case_004"]})
        self.assertEqual(
            by_id["f_outlier"]["refs"],
            {"case_aliases": ["case_001", "case_003"]},
        )
        self.assertNotIn("case_ids", by_id["f_unfinished"]["refs"])

        # summary numeric only
        self.assertEqual(
            set(payload["summary"]),
            {"cases", "events", "activities", "variants", "avg_case_hours", "max_case_hours"},
        )
        for value in payload["summary"].values():
            self.assertIsInstance(value, (int, float))
            self.assertNotIsInstance(value, bool)
        self.assertEqual(payload["summary"]["cases"], 4)
        self.assertEqual(payload["summary"]["events"], 16)

        # activities include incoming wait and are sorted by count desc then name
        activities = payload["activities"]
        self.assertEqual(len(activities), 4)
        self.assertEqual([a["activity"] for a in activities], [
            "Order Delivered", "Order Received", "Order Shipped", "Payment Processed",
        ])
        self.assertEqual(activities[0]["count"], 4)
        self.assertIn("avg_incoming_wait_hours", activities[0])

        # edges sorted by count desc, then avg desc
        edges = payload["edges"]
        self.assertEqual(len(edges), 3)
        self.assertTrue(all(edge["count"] == 4 for edge in edges))
        self.assertTrue(all(set(edge) == {"source", "target", "count", "avg_hours", "max_hours"} for edge in edges))

        # variants
        self.assertEqual(len(payload["variants"]), 1)
        variant = payload["variants"][0]
        self.assertEqual(variant["variant_index"], 0)
        self.assertEqual(variant["activities"], [
            "Order Received", "Payment Processed", "Order Shipped", "Order Delivered",
        ])
        self.assertEqual(variant["count"], 4)
        self.assertEqual(variant["share_pct"], 100.0)

        # attributes catalog excludes sensitive columns and source_row
        attr_names = [a["name"] for a in payload["attributes"]]
        self.assertEqual(attr_names, ["Priority", "Issue Type", "user_type"])
        self.assertTrue(all(a["level"] == "case" for a in payload["attributes"]))
        self.assertNotIn("source_row", attr_names)

        # blocked columns list
        blocked = payload["meta"]["blocked_columns"]
        for col in (
            "Reporter", "Resolver", "Short Description", "claimant_name",
            "agent_name", "adjuster_name", "customer_email", "Extra Info",
        ):
            self.assertIn(col, blocked)
        self.assertNotIn("Priority", blocked)
        self.assertEqual(blocked, [
            "Reporter", "Resolver", "Short Description", "claimant_name",
            "agent_name", "adjuster_name", "customer_email", "Extra Info",
        ])
        self.assertEqual(payload["meta"]["category_columns_included"], [])
        self.assertEqual(payload["meta"]["sample_columns_included"], [])

        # segment facts have group values stripped at level 1
        priority_fact = by_id["f_seg_priority"]
        self.assertEqual(priority_fact["refs"], {"attribute": "Priority"})
        self.assertNotIn("by_group", priority_fact["metrics"])
        self.assertTrue(priority_fact["metrics"].get("groups_redacted"))
        self.assertEqual(priority_fact["metrics"]["max_gap_hours"], 4.0)
        desc_fact = by_id["f_seg_desc"]
        self.assertEqual(desc_fact["refs"], {"attribute": "Short Description"})
        self.assertNotIn("by_group", desc_fact["metrics"])
        self.assertEqual(desc_fact["metrics"]["max_gap_hours"], 10.0)

        # volume dates dropped at level 1; metrics kept
        self.assertEqual(by_id["f_volume"]["refs"], {})
        self.assertEqual(by_id["f_volume"]["metrics"]["starts"], 4)

        # safe refs preserved
        self.assertEqual(by_id["f_wait"]["refs"]["edge"], {
            "source": "Order Received", "target": "Payment Processed",
        })
        self.assertEqual(by_id["f_variant"]["refs"]["variant_index"], 0)
        self.assertEqual(by_id["f_quality"]["refs"], {"columns_with_missing": ["Issue Type"]})
        self.assertEqual(by_id["f_res"]["refs"], {"attribute": "org:resource"})
        self.assertEqual(by_id["f_hand"]["refs"], {})

        # facts sorted by score desc
        scores = [fact["score"] for fact in payload["facts"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(payload["facts"][0]["id"], "f_unfinished")

        # truncation metadata present for all capped collections
        trunc = payload["meta"]["truncated"]
        for key in ("activities", "edges", "variants", "attributes", "facts", "categories", "sample_rows"):
            self.assertIn(key, trunc)
            self.assertEqual(set(trunc[key]), {"sent", "total", "truncated"})
            self.assertFalse(trunc[key]["truncated"], key)
            self.assertEqual(trunc[key]["sent"], trunc[key]["total"], key)
        self.assertEqual(trunc["activities"]["sent"], 4)
        self.assertEqual(trunc["edges"]["sent"], 3)
        self.assertEqual(trunc["attributes"]["sent"], 3)
        self.assertEqual(trunc["facts"]["sent"], len(self.facts))

        json.dumps(payload)  # must be serializable

    def test_level2_categories_and_sensitive_blocking(self):
        ticked = [
            "Priority", "user_type", "Reporter", "Short Description",
            "customer_email", "Extra Info", "Issue Type",
        ]
        payload = build_ai_payload(
            self.analysis, self.facts, sharing_level=2,
            category_columns=ticked, sample_source=self.df,
        )
        serialized = self._serialized(payload)
        for forbidden in PLANTED_VALUES:
            self.assertNotIn(forbidden, serialized, forbidden)
        for raw_id in RAW_CASE_IDS:
            self.assertNotIn(raw_id, serialized)
        self.assertNotIn("2026-01-01", serialized)
        self.assertNotIn("sample_rows", payload)

        self.assertEqual(payload["meta"]["sharing_level"], 2)
        self.assertEqual(payload["meta"]["sharing_label"], "aggregates_plus_categories")
        categories = payload["categories"]
        self.assertEqual(set(categories), {"Priority", "user_type", "Issue Type"})
        self.assertEqual(categories["Priority"], ["High", "Low"])
        self.assertEqual(categories["user_type"], ["External", "Internal"])
        self.assertEqual(categories["Issue Type"], ["Billing", "Delivery"])
        self.assertEqual(
            payload["meta"]["category_columns_included"],
            ["Priority", "user_type", "Issue Type"],
        )
        blocked = payload["meta"]["blocked_columns"]
        for col in ("Reporter", "Short Description", "customer_email", "Extra Info",
                    "claimant_name", "agent_name", "adjuster_name", "Resolver"):
            self.assertIn(col, blocked)
        # sensitive columns never become attributes
        attr_names = [a["name"] for a in payload["attributes"]]
        self.assertEqual(attr_names, ["Priority", "Issue Type", "user_type"])

        by_id = {fact["id"]: fact for fact in payload["facts"]}
        priority_fact = by_id["f_seg_priority"]
        self.assertEqual(priority_fact["refs"], {"attribute": "Priority", "groups": ["High", "Low"]})
        by_group = priority_fact["metrics"]["by_group"]
        self.assertEqual(set(by_group), {"High", "Low"})
        self.assertEqual(by_group["High"]["cases"], 2)
        self.assertEqual(by_group["High"]["avg_hours"], 5.0)
        # numeric spread kept alongside by_group
        self.assertEqual(priority_fact["metrics"]["max_gap_hours"], 4.0)

        excluded_priority = build_ai_payload(
            self.analysis, self.facts, sharing_level=2,
            category_columns=["Issue Type"], sample_source=self.df,
        )
        by_id_un = {fact["id"]: fact for fact in excluded_priority["facts"]}
        self.assertEqual(by_id_un["f_seg_priority"]["refs"], {"attribute": "Priority"})
        self.assertNotIn("by_group", by_id_un["f_seg_priority"]["metrics"])

        # blocked segment facts never expose values/by_group keys even when ticked
        for fid in ("f_seg_desc", "f_seg_extra"):
            fact = by_id[fid]
            self.assertNotIn("groups", fact["refs"])
            self.assertNotIn("by_group", fact["metrics"])
            self.assertTrue(fact["metrics"].get("groups_redacted"))
        self.assertNotIn("SECRET", serialized)

        # level 2 extra non-ticked safe low-card column is not auto-included
        self.assertNotIn("Issue Type", build_ai_payload(
            self.analysis, self.facts, sharing_level=2,
            category_columns=["Priority"], sample_source=self.df,
        )["categories"])

    def test_level2_does_not_bypass_cardinality_or_content_checks(self):
        analysis = _minimal_analysis(attributes=["HighCard", "Priority", "Extra"])
        rows = []
        for i in range(25):
            rows.append({
                "HighCard": f"hc_{i}",
                "Priority": "High" if i % 2 else "Low",
                "Extra": f"private long free text narrative number {i} with many words inside",
            })
        payload = build_ai_payload(
            analysis, [], sharing_level=2,
            category_columns=["HighCard", "Priority", "Extra"],
            sample_source=rows,
        )
        self.assertEqual(payload["categories"], {"Priority": ["High", "Low"]})
        self.assertEqual(payload["meta"]["category_columns_included"], ["Priority"])
        self.assertIn("Extra", payload["meta"]["blocked_columns"])
        self.assertNotIn("HighCard", payload["meta"]["blocked_columns"])

    def test_categories_value_cap_200(self):
        cols = [f"Cat{chr(ord('A') + i)}" for i in range(12)]
        rows = []
        for r in range(20):
            rows.append({col: f"v{r:02d}" for col in cols})
        analysis = _minimal_analysis(attributes=cols)
        payload = build_ai_payload(
            analysis, [], sharing_level=2, category_columns=cols, sample_source=rows,
        )
        total_vals = sum(len(values) for values in payload["categories"].values())
        self.assertEqual(total_vals, 200)
        self.assertEqual(len(payload["categories"]), 10)
        self.assertEqual(len(payload["meta"]["category_columns_included"]), 10)
        self.assertEqual(payload["meta"]["truncated"]["categories"], {
            "sent": 200, "total": 240, "truncated": True,
        })

    def test_level3_sample_rows_only_ticked_columns_and_capped(self):
        # no ticked sample columns -> empty sample rows
        payload = build_ai_payload(
            self.analysis, self.facts, sharing_level=3,
            category_columns=["Priority"], sample_source=self.df,
        )
        self.assertEqual(payload["sample_rows"], [])
        self.assertEqual(payload["meta"]["sample_columns_included"], [])
        self.assertEqual(payload["categories"], {"Priority": ["High", "Low"]})
        self.assertEqual(payload["meta"]["truncated"]["sample_rows"], {
            "sent": 0, "total": 0, "truncated": False,
        })

        # ticked Priority only, rows capped to 3
        payload = build_ai_payload(
            self.analysis, self.facts, sharing_level=3,
            category_columns=["Priority"], sample_columns=["Priority"],
            sample_rows=3, sample_source=self.df,
        )
        serialized = self._serialized(payload)
        self.assertEqual(len(payload["sample_rows"]), 3)
        for row in payload["sample_rows"]:
            self.assertEqual(list(row.keys()), ["Priority"])
            self.assertIn(row["Priority"], {"High", "Low"})
        self.assertEqual(payload["meta"]["sample_columns_included"], ["Priority"])
        self.assertEqual(payload["meta"]["truncated"]["sample_rows"], {
            "sent": 3, "total": len(self.df), "truncated": True,
        })
        for forbidden in PLANTED_VALUES:
            self.assertNotIn(forbidden, serialized, forbidden)
        self.assertNotIn("CASE-SECRET", serialized)

        # max_sample_rows caps even when sample_rows is larger
        payload = build_ai_payload(
            self.analysis, self.facts, sharing_level=3,
            sample_columns=["Priority"], sample_rows=100,
            sample_source=self.df, max_sample_rows=5,
        )
        self.assertEqual(len(payload["sample_rows"]), 5)
        self.assertEqual(payload["meta"]["truncated"]["sample_rows"], {
            "sent": 5, "total": len(self.df), "truncated": True,
        })

        # case id / activity / timestamp columns are never included in sample rows
        payload = build_ai_payload(
            self.analysis, self.facts, sharing_level=3,
            sample_columns=["case_id", "activity", "timestamp", "Priority"],
            sample_rows=2, sample_source=self.df,
        )
        self.assertEqual(payload["meta"]["sample_columns_included"], ["Priority"])
        for row in payload["sample_rows"]:
            self.assertEqual(list(row.keys()), ["Priority"])
        self.assertIn("case_id", payload["meta"]["blocked_columns"])
        self.assertNotIn("CASE-SECRET", self._serialized(payload))

        # explicitly ticked sensitive columns are allowed only at level 3
        payload = build_ai_payload(
            self.analysis, self.facts, sharing_level=3,
            sample_columns=["Priority", "Reporter", "Short Description"],
            sample_rows=2, sample_source=self.df,
        )
        self.assertEqual(
            payload["meta"]["sample_columns_included"],
            ["Priority", "Reporter", "Short Description"],
        )
        self.assertEqual(len(payload["sample_rows"]), 2)
        self.assertEqual(payload["sample_rows"][0]["Reporter"], "Zelda Reporterton")
        self.assertEqual(payload["sample_rows"][0]["Short Description"], SECRET_TEXT)
        self.assertNotIn("CASE-SECRET", self._serialized(payload))

        # no sample_source -> empty rows even when ticked
        payload = build_ai_payload(
            self.analysis, self.facts, sharing_level=3,
            sample_columns=["Priority"], sample_source=None,
        )
        self.assertEqual(payload["sample_rows"], [])
        self.assertEqual(payload["meta"]["sample_columns_included"], [])

    def test_level3_value_truncation_missing_and_column_cap(self):
        rows = [{
            "LongText": "x" * 200,
            "Missing": None,
            "Priority": "High",
        }]
        payload = build_ai_payload(
            _minimal_analysis(attributes=["LongText", "Missing", "Priority"]),
            [], sharing_level=3,
            sample_columns=["LongText", "Missing", "Priority"],
            sample_rows=1, sample_source=rows,
        )
        self.assertEqual(len(payload["sample_rows"]), 1)
        row = payload["sample_rows"][0]
        self.assertEqual(len(row["LongText"]), 120)
        self.assertEqual(row["Missing"], "")
        self.assertEqual(row["Priority"], "High")

        cols = [f"Col{chr(ord('A') + i)}" for i in range(25)]
        rows = [{col: "value" for col in cols} for _ in range(3)]
        payload = build_ai_payload(
            _minimal_analysis(attributes=cols), [], sharing_level=3,
            sample_columns=cols, sample_rows=10, sample_source=rows,
            max_sample_columns=20,
        )
        self.assertEqual(len(payload["sample_rows"]), 3)
        self.assertEqual(len(payload["sample_rows"][0]), 20)
        self.assertEqual(len(payload["meta"]["sample_columns_included"]), 20)
        self.assertEqual(payload["meta"]["truncated"]["sample_columns"], {
            "sent": 20, "total": 25, "truncated": True,
        })

    def test_resource_facts_never_leak_names(self):
        analysis = _minimal_analysis(attributes=[])
        facts = [
            {
                "id": "f_res",
                "type": "resource_workload",
                "refs": {"attribute": "org:resource"},
                "metrics": {"max_cases": 4, "max_hours": 3.2},
                "sample_size": 4,
                "score": 2.0,
            },
            {
                "id": "f_hand",
                "type": "resource_handover",
                "refs": {},
                "metrics": {"handover_count": 2},
                "sample_size": 4,
                "score": 1.5,
            },
        ]
        payload = build_ai_payload(analysis, facts, sharing_level=1)
        by_id = {f["id"]: f for f in payload["facts"]}
        self.assertEqual(by_id["f_res"]["refs"], {"attribute": "org:resource"})
        self.assertEqual(by_id["f_hand"]["refs"], {})
        self.assertEqual(by_id["f_res"]["metrics"], {"max_cases": 4, "max_hours": 3.2})

        # Defensive: extra name-bearing keys are stripped.
        leaky = [
            {
                "id": "f_leak",
                "type": "resource_workload",
                "refs": {
                    "attribute": "org:resource",
                    "resource": "Zelda Reporterton",
                    "resources": ["Yusuf Resolvovich", "Omar Agent"],
                },
                "metrics": {
                    "max_cases": 4,
                    "by_group": {"Zelda Reporterton": {"cases": 1}},
                    "label": "Priya Claimant",
                },
                "sample_size": 4,
                "score": 1.0,
            },
            {
                "id": "f_leak_hand",
                "type": "resource_handover",
                "refs": {"from": "Nadia Adjuster", "to": "Zelda Reporterton"},
                "metrics": {"handover_count": 1, "person": "Omar Agent"},
                "sample_size": 4,
                "score": 0.5,
            },
        ]
        leaked_payload = build_ai_payload(analysis, leaky, sharing_level=3)
        serialized = self._serialized(leaked_payload)
        for name in ("Zelda", "Yusuf", "Omar", "Nadia", "Priya"):
            self.assertNotIn(name, serialized)
        leak_by_id = {f["id"]: f for f in leaked_payload["facts"]}
        self.assertEqual(leak_by_id["f_leak"]["refs"], {"attribute": "org:resource"})
        self.assertEqual(leak_by_id["f_leak"]["metrics"], {"max_cases": 4})
        self.assertEqual(leak_by_id["f_leak_hand"]["refs"], {})
        self.assertEqual(leak_by_id["f_leak_hand"]["metrics"], {"handover_count": 1})

    def test_fact_ref_whitelist_scrubs_unknown_keys_and_case_ids(self):
        analysis = _minimal_analysis(cases=[{"case_id": "CASE-SECRET-101", "attributes": {}}])
        facts = [
            {
                "id": "f_x",
                "type": "ending_unfinished",
                "refs": {
                    "case_ids": ["CASE-SECRET-101", "UNKNOWN-CASE-SECRET"],
                    "raw_case_id": "CASE-SECRET-101",
                    "email": EMAIL,
                },
                "metrics": {"cases": 1, "total_hours": 12.5, "raw": "CASE-SECRET-101", "flag": True},
                "sample_size": 1,
                "score": 1.0,
                "extra": "CASE-SECRET-101",
            },
            {
                "id": "f_unknown_type",
                "type": "mystery",
                "refs": {"case_id": "CASE-SECRET-101", "secret": SECRET_TEXT},
                "metrics": {"cases": 1, "text": SECRET_TEXT},
                "sample_size": 1,
                "score": 0.5,
            },
        ]
        payload = build_ai_payload(analysis, facts, sharing_level=1)
        serialized = self._serialized(payload)
        self.assertNotIn("CASE-SECRET", serialized)
        self.assertNotIn("UNKNOWN-CASE-SECRET", serialized)
        self.assertNotIn(SECRET_TEXT, serialized)
        by_id = {f["id"]: f for f in payload["facts"]}
        self.assertEqual(set(by_id["f_x"]["refs"]), {"case_aliases"})
        # case_001 is the analysis case; the unknown fact-only case gets case_002
        self.assertEqual(by_id["f_x"]["refs"]["case_aliases"], ["case_001", "case_002"])
        self.assertEqual(by_id["f_x"]["metrics"], {"cases": 1, "total_hours": 12.5})
        self.assertEqual(by_id["f_unknown_type"]["refs"], {})
        self.assertEqual(by_id["f_unknown_type"]["metrics"], {"cases": 1})
        self.assertNotIn("extra", by_id["f_x"])

    def test_volume_dates_only_at_level3(self):
        analysis = _minimal_analysis(attributes=[])
        facts = [{
            "id": "f_vol", "type": "volume_starts",
            "refs": {"peak_dates": ["2026-01-01"], "gap_dates": ["2026-01-03"]},
            "metrics": {"starts": 4}, "sample_size": 4, "score": 1.0,
        }]
        for level in (1, 2):
            payload = build_ai_payload(analysis, facts, sharing_level=level)
            self.assertEqual(payload["facts"][0]["refs"], {})
            self.assertNotIn("2026-01-01", self._serialized(payload))
        payload = build_ai_payload(analysis, facts, sharing_level=3)
        self.assertEqual(payload["facts"][0]["refs"], {
            "peak_dates": ["2026-01-01"], "gap_dates": ["2026-01-03"],
        })


class CapsAndImmutabilityTest(unittest.TestCase):
    def _large_analysis(self):
        n_acts, n_edges, n_variants, n_attrs = 80, 120, 30, 50
        activities = [f"Act {i:02d}" for i in range(n_acts)]
        nodes = list(activities)
        node_frequency = {activity: n_acts - i for i, activity in enumerate(activities)}
        incoming = {activity: round(i * 0.5, 2) for i, activity in enumerate(activities)}
        edges = []
        for i in range(n_edges):
            source = activities[i % n_acts]
            target = activities[(i * 7 + 3) % n_acts]
            edges.append({
                "source": source,
                "target": target,
                "count": n_edges - i,
                "avg_hours": round(i * 0.25, 2),
                "max_hours": round(i * 0.5, 2),
            })
        variants = []
        for i in range(n_variants):
            variants.append({
                "activities": activities[:41],
                "count": n_variants - i,
                "share": round((n_variants - i) / n_variants * 100.0, 1),
                "cases": [f"CASE-RAW-{j}" for j in range(n_variants - i)],
            })
        attrs = [f"Attr {i:02d}" for i in range(n_attrs)]
        analysis = {
            "summary": {
                "cases": n_variants, "events": 1234, "activities": n_acts,
                "variants": n_variants, "avg_case_hours": 12.345,
                "max_case_hours": 99.9, "source_rows_preserved": True,
            },
            "dfg": {
                "nodes": nodes, "edges": edges,
                "node_frequency": node_frequency,
                "node_avg_incoming_hours": incoming,
            },
            "variants": variants,
            "cases": [
                {"case_id": f"CASE-RAW-{i}", "duration_hours": 1.0, "attributes": {"Priority": "High"}}
                for i in range(n_variants)
            ],
            "attributes": attrs + ["Reporter", "Short Description"],
            "case_attributes": attrs,
            "event_attributes": ["Reporter", "Short Description"],
        }
        facts = [
            {
                "id": f"fact_{i:03d}",
                "type": "wait_overview",
                "refs": {},
                "metrics": {"value": i},
                "sample_size": i,
                "score": round(i * 0.1, 2),
            }
            for i in range(130)
        ]
        return analysis, facts

    def test_caps_and_truncation_metadata(self):
        analysis, facts = self._large_analysis()
        payload = build_ai_payload(analysis, facts, sharing_level=1)
        self.assertEqual(len(payload["activities"]), 60)
        self.assertEqual(len(payload["edges"]), 100)
        self.assertEqual(len(payload["variants"]), 25)
        self.assertEqual(len(payload["attributes"]), 40)
        self.assertEqual(len(payload["facts"]), 120)
        for variant in payload["variants"]:
            self.assertEqual(len(variant["activities"]), 30)
        # deterministic ordering
        self.assertEqual(payload["activities"][0]["activity"], "Act 00")
        self.assertEqual(payload["activities"][0]["count"], 80)
        self.assertEqual(payload["edges"][0]["count"], 120)
        self.assertEqual(payload["facts"][0]["id"], "fact_129")
        self.assertEqual(payload["facts"][0]["score"], 12.9)
        self.assertEqual([v["variant_index"] for v in payload["variants"]], list(range(25)))
        trunc = payload["meta"]["truncated"]
        self.assertEqual(trunc["activities"], {"sent": 60, "total": 80, "truncated": True})
        self.assertEqual(trunc["edges"], {"sent": 100, "total": 120, "truncated": True})
        self.assertEqual(trunc["variants"], {"sent": 25, "total": 30, "truncated": True})
        self.assertEqual(trunc["attributes"], {"sent": 40, "total": 50, "truncated": True})
        self.assertEqual(trunc["facts"], {"sent": 120, "total": 130, "truncated": True})
        # sensitive columns in an otherwise large catalog stay blocked
        blocked = payload["meta"]["blocked_columns"]
        self.assertIn("Reporter", blocked)
        self.assertIn("Short Description", blocked)

        small = build_ai_payload(
            analysis, facts, sharing_level=1,
            max_activities=2, max_edges=3, max_variants=2, max_variant_steps=2,
            max_attributes=2, max_facts=2,
        )
        self.assertEqual(len(small["activities"]), 2)
        self.assertEqual(len(small["edges"]), 3)
        self.assertEqual(len(small["variants"]), 2)
        self.assertEqual(len(small["variants"][0]["activities"]), 2)
        self.assertEqual(len(small["attributes"]), 2)
        self.assertEqual(len(small["facts"]), 2)
        self.assertEqual(small["meta"]["truncated"]["activities"], {"sent": 2, "total": 80, "truncated": True})
        self.assertEqual(small["meta"]["truncated"]["edges"], {"sent": 3, "total": 120, "truncated": True})
        self.assertEqual(small["meta"]["truncated"]["variants"], {"sent": 2, "total": 30, "truncated": True})
        self.assertEqual(small["meta"]["truncated"]["attributes"], {"sent": 2, "total": 50, "truncated": True})
        self.assertEqual(small["meta"]["truncated"]["facts"], {"sent": 2, "total": 130, "truncated": True})
        # large output still contains no raw case ids
        self.assertNotIn("CASE-RAW", json.dumps(payload))

    def test_inputs_are_not_mutated_and_payload_is_deterministic(self):
        analysis, facts = self._large_analysis()
        analysis_copy = copy.deepcopy(analysis)
        facts_copy = copy.deepcopy(facts)
        small = _minimal_analysis(attributes=["Priority"])
        small_copy = copy.deepcopy(small)
        rows = [{"Priority": "High"}, {"Priority": "Low"}]
        rows_copy = copy.deepcopy(rows)

        first = build_ai_payload(
            analysis, facts, sharing_level=3,
            category_columns=["Priority"], sample_columns=["Priority"],
            sample_rows=10, sample_source=rows,
        )
        self.assertEqual(analysis, analysis_copy)
        self.assertEqual(facts, facts_copy)

        second = build_ai_payload(
            analysis, facts, sharing_level=3,
            category_columns=["Priority"], sample_columns=["Priority"],
            sample_rows=10, sample_source=rows,
        )
        self.assertEqual(first, second)
        json.dumps(first)

        build_ai_payload(
            small, [], sharing_level=3,
            category_columns=["Priority"], sample_columns=["Priority"],
            sample_source=rows,
        )
        self.assertEqual(small, small_copy)
        self.assertEqual(rows, rows_copy)

        size = payload_size_bytes(first)
        self.assertIsInstance(size, int)
        self.assertEqual(
            size,
            len(json.dumps(first, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
        )
        self.assertGreater(size, 0)
        # compact encoding is stable
        self.assertEqual(size, payload_size_bytes(second))

    def test_invalid_sharing_levels_raise(self):
        analysis, facts = self._large_analysis()
        for level in (0, 4, -1, True, "high", None, 1.5):
            with self.subTest(level=level):
                with self.assertRaises(ValueError):
                    build_ai_payload(analysis, facts, sharing_level=level)

    def test_summary_numeric_and_missing_data_tolerant(self):
        payload = build_ai_payload({}, [], sharing_level=1)
        self.assertEqual(payload["summary"], {
            "cases": 0, "events": 0, "activities": 0, "variants": 0,
            "avg_case_hours": 0.0, "max_case_hours": 0.0,
        })
        self.assertEqual(payload["activities"], [])
        self.assertEqual(payload["edges"], [])
        self.assertEqual(payload["variants"], [])
        self.assertEqual(payload["attributes"], [])
        self.assertEqual(payload["facts"], [])
        self.assertNotIn("categories", payload)
        self.assertNotIn("sample_rows", payload)
        payload3 = build_ai_payload({}, [], sharing_level=3)
        self.assertEqual(payload3["categories"], {})
        self.assertEqual(payload3["sample_rows"], [])


if __name__ == "__main__":
    unittest.main()
