"""Activity-alias merging contract for validation/normalization.

Run: uv run python -m unittest tests.test_ingestion_aliases -v
"""

import unittest

import pandas as pd

from ingestion import SOURCE_ROW_COLUMN, normalize, validate

MAPPING = {"case_id": "Case", "activity": "Activity", "timestamp": "TS"}


def frame(rows):
    return pd.DataFrame(rows, columns=["Case", "Activity", "TS", "Channel"])


class ActivityAliasValidationTest(unittest.TestCase):
    def setUp(self):
        self.df = frame([
            ["C1", "Case Review", "2026-01-01 09:00:00", "web"],
            ["C1", "Case  Review", "2026-01-01 10:00:00", "web"],
            ["C1", "case review", "2026-01-01 11:00:00", "web"],
            ["C1", "Approve", "2026-01-01 12:00:00", "web"],
            ["C1", "", "2026-01-01 13:00:00", "web"],
            ["C2", "Approve", "2026-01-01 09:00:00", "shop"],
            ["", "Case Review", "2026-01-01 09:30:00", "shop"],
        ])
        self.aliases = {
            "  Case  Review  ": "  Case Review  ",
            "case review": "Case Review",
        }

    def test_near_duplicate_activities_merge_and_invalid_rows_unchanged(self):
        baseline = validate(self.df, MAPPING)
        self.assertEqual(baseline["stats"]["unique_activities"], 4)
        self.assertEqual(baseline["stats"]["activities"], 4)
        self.assertEqual(baseline["stats"]["source_activities"], 4)
        self.assertEqual(baseline["stats"]["valid_events"], 5)
        self.assertEqual(baseline["stats"]["invalid_events"], 2)
        self.assertEqual(baseline["activity_aliases"], {})
        self.assertEqual(baseline["stats"]["activity_aliases_applied"], 0)

        report = validate(self.df, MAPPING, activity_aliases=self.aliases)
        cleaned = {
            "Case  Review": "Case Review",
            "case review": "Case Review",
        }
        self.assertEqual(report["activity_aliases"], cleaned)
        self.assertEqual(report["stats"]["activity_aliases_applied"], 2)
        self.assertEqual(report["import_summary"]["activity_aliases_applied"], 2)

        # Canonical names merge in counts; source_activities stays the
        # original cleaned unique count; invalid rows are untouched.
        self.assertEqual(report["stats"]["unique_activities"], 2)
        self.assertEqual(report["stats"]["activities"], 2)
        self.assertEqual(report["stats"]["source_activities"], 4)
        self.assertEqual(report["stats"]["valid_events"], 5)
        self.assertEqual(report["stats"]["invalid_events"], 2)
        self.assertEqual(report["invalid_rows"], baseline["invalid_rows"])
        self.assertEqual(report["warnings"], baseline["warnings"])
        self.assertEqual(report["ordering"], baseline["ordering"])

    def test_duplicate_events_are_detected_on_canonical_names(self):
        df = frame([
            ["C1", "Case Review", "2026-01-01 09:00:00", "web"],
            ["C1", "Case  Review", "2026-01-01 09:00:00", "web"],
        ])
        baseline_codes = {w["code"] for w in validate(df, MAPPING)["warnings"]}
        self.assertNotIn("duplicate_events", baseline_codes)
        report = validate(
            df, MAPPING,
            activity_aliases={"Case  Review": "Case Review"},
        )
        warnings = {w["code"]: w for w in report["warnings"]}
        self.assertIn("duplicate_events", warnings)
        self.assertEqual(warnings["duplicate_events"]["count"], 2)
        self.assertNotIn("identical_timestamps", warnings)


class ActivityAliasNormalizeTest(unittest.TestCase):
    def test_normalize_canonicalizes_and_preserves_order_rows_and_input(self):
        df = frame([
            ["C1", "Case  Review", "2026-01-01 11:00:00", "web"],
            ["C2", "case review", "2026-01-01 09:00:00", "shop"],
            ["C1", "Approve", "2026-01-01 09:00:00", "web"],
            ["C1", "Case Review", "2026-01-01 10:00:00", "web"],
            ["C1", "", "2026-01-01 12:00:00", "web"],
        ])
        before = df.copy(deep=True)
        aliases = {
            "Case  Review": "Case Review",
            "case review": "Case Review",
        }
        baseline = normalize(df, MAPPING)
        validate(df, MAPPING, activity_aliases=aliases)
        out = normalize(df, MAPPING, activity_aliases=aliases)

        pd.testing.assert_frame_equal(df, before)
        self.assertEqual(out["concept:name"].tolist(), [
            "Approve", "Case Review", "Case Review", "Case Review",
        ])
        # Stable chronological order and source rows match baseline.
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(), [3, 4, 1, 2])
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(),
                         baseline[SOURCE_ROW_COLUMN].tolist())
        self.assertEqual(out["case:concept:name"].tolist(),
                         ["C1", "C1", "C1", "C2"])
        self.assertEqual(out["Channel"].tolist(),
                         ["web", "web", "web", "shop"])
        self.assertEqual(out["time:timestamp"].tolist(), [
            pd.Timestamp("2026-01-01 09:00:00"),
            pd.Timestamp("2026-01-01 10:00:00"),
            pd.Timestamp("2026-01-01 11:00:00"),
            pd.Timestamp("2026-01-01 09:00:00"),
        ])


class ActivityAliasWithRowFixesTest(unittest.TestCase):
    def test_row_fix_to_alias_key_canonicalizes_to_target(self):
        df = frame([
            ["C1", "Alias Act", "2026-01-01 09:00:00", "web"],
            ["C1", "", "2026-01-01 10:00:00", "web"],
        ])
        aliases = {"Alias Act": "Canonical Act"}
        fixes = [{"row_index": 1, "activity": "Alias Act"}]

        report = validate(df, MAPPING, row_fixes=fixes,
                          activity_aliases=aliases)
        self.assertEqual(report["stats"]["fixed_rows"], 1)
        self.assertEqual(report["stats"]["valid_events"], 2)
        self.assertEqual(report["stats"]["invalid_events"], 0)
        self.assertEqual(report["stats"]["unique_activities"], 1)
        self.assertEqual(report["stats"]["activities"], 1)
        self.assertEqual(report["stats"]["source_activities"], 1)
        self.assertEqual(report["stats"]["activity_aliases_applied"], 1)
        self.assertEqual(report["import_summary"]["activity_aliases_applied"], 1)

        out = normalize(df, MAPPING, row_fixes=fixes,
                        activity_aliases=aliases)
        self.assertEqual(out["concept:name"].tolist(),
                         ["Canonical Act", "Canonical Act"])
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(), [1, 2])

    def test_blank_token_noop_overlong_and_blank_target_aliases_ignored(self):
        df = frame([
            ["C1", "Approve", "2026-01-01 09:00:00", "web"],
            ["C1", "", "2026-01-01 10:00:00", "web"],
            ["C1", "NA", "2026-01-01 11:00:00", "web"],
            ["C1", "Review", "2026-01-01 12:00:00", "web"],
        ])
        aliases = {
            "": "Approve",
            "   ": "Approve",
            "NA": "Approve",
            "Approve": "   ",
            "BadTarget": "null",
            "Same": "Same",
            " Review ": " Approve ",
            "x" * 201: "Approve",
            "LongTarget": "y" * 201,
        }
        report = validate(df, MAPPING, activity_aliases=aliases)
        self.assertEqual(report["activity_aliases"], {"Review": "Approve"})
        self.assertEqual(report["stats"]["activity_aliases_applied"], 1)
        self.assertEqual(report["stats"]["valid_events"], 2)
        self.assertEqual(report["stats"]["invalid_events"], 2)
        self.assertEqual(report["stats"]["unique_activities"], 1)
        self.assertEqual(report["stats"]["source_activities"], 2)
        self.assertEqual([r["row_index"] for r in report["invalid_rows"]],
                         [1, 2])
        self.assertTrue(all(r["reasons"] == ["missing_activity"]
                            for r in report["invalid_rows"]))

        # Unfixed blank/token rows stay missing and are dropped.
        out = normalize(df, MAPPING, activity_aliases=aliases)
        self.assertEqual(out["concept:name"].tolist(), ["Approve", "Approve"])
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(), [1, 4])

        # Fixing the blank row to an alias key canonicalizes too; the
        # token row stays invalid unless fixed.
        fixed = validate(
            df, MAPPING, activity_aliases=aliases,
            row_fixes=[{"row_index": 1, "activity": "Review"}],
        )
        self.assertEqual(fixed["stats"]["fixed_rows"], 1)
        self.assertEqual(fixed["stats"]["valid_events"], 3)
        self.assertEqual(fixed["stats"]["invalid_events"], 1)
        self.assertEqual(fixed["stats"]["unique_activities"], 1)
        self.assertEqual(fixed["stats"]["activity_aliases_applied"], 1)
        out = normalize(
            df, MAPPING, activity_aliases=aliases,
            row_fixes=[{"row_index": 1, "activity": "Review"}],
        )
        self.assertEqual(out["concept:name"].tolist(),
                         ["Approve", "Approve", "Approve"])
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(), [1, 2, 4])

        # A blank/token fix is still never accepted.
        for bogus in ("", "NA", "null", "   "):
            rejected = validate(
                df, MAPPING, activity_aliases=aliases,
                row_fixes=[{"row_index": 1, "activity": bogus}],
            )
            self.assertEqual(rejected["stats"]["fixed_rows"], 0, bogus)
            self.assertEqual(rejected["stats"]["invalid_events"], 2, bogus)


class ActivityAliasCacheTest(unittest.TestCase):
    def test_cache_key_isolates_alias_maps_and_lru_cap_is_two(self):
        df = frame([
            ["C1", "Case  Review", "2026-01-01 09:00:00", "web"],
            ["C1", "Case Review", "2026-01-01 10:00:00", "web"],
            ["C1", "case review", "2026-01-01 11:00:00", "web"],
            ["C1", "Approve", "2026-01-01 12:00:00", "web"],
        ])
        aliases_a = {
            "Case  Review": "Case Review",
            "case review": "Case Review",
        }
        aliases_a_reordered = {
            "case review": "Case Review",
            "Case  Review": "Case Review",
        }
        aliases_b = {"Approve": "Case  Review"}
        cache = {}

        rep_a = validate(df, MAPPING, cache=cache, activity_aliases=aliases_a)
        self.assertEqual(len(cache), 1)
        key_a = next(iter(cache))
        self.assertEqual(key_a, (
            "Case", "Activity", "TS", None,
            (("Case  Review", "Case Review"),
             ("case review", "Case Review")),
        ))
        self.assertEqual(rep_a["stats"]["unique_activities"], 2)
        self.assertEqual(rep_a["stats"]["activity_aliases_applied"], 2)
        base_a = cache[key_a]

        # Same cleaned map in a different key order reuses the same base.
        rep_a2 = validate(df, MAPPING, cache=cache,
                          activity_aliases=aliases_a_reordered)
        self.assertEqual(len(cache), 1)
        self.assertIs(cache[key_a], base_a)
        self.assertEqual(rep_a2, rep_a)

        # Different aliases -> separate base and separate results.
        rep_b = validate(df, MAPPING, cache=cache, activity_aliases=aliases_b)
        key_b = (
            "Case", "Activity", "TS", None,
            (("Approve", "Case  Review"),),
        )
        self.assertIn(key_b, cache)
        self.assertEqual(len(cache), 2)
        base_b = cache[key_b]
        self.assertIsNot(base_b, base_a)
        self.assertNotEqual(base_a["act_arr"].tolist(),
                            base_b["act_arr"].tolist())
        self.assertEqual(rep_b["stats"]["unique_activities"], 3)
        self.assertEqual(rep_b["stats"]["activity_aliases_applied"], 1)

        # No aliases -> separate base; LRU evicts the oldest (A).
        key_none = ("Case", "Activity", "TS", None, ())
        rep_none = validate(df, MAPPING, cache=cache)
        self.assertEqual(len(cache), 2)
        self.assertNotIn(key_a, cache)
        self.assertIn(key_b, cache)
        self.assertIn(key_none, cache)
        self.assertEqual(rep_none["stats"]["unique_activities"], 4)
        self.assertEqual(rep_none["stats"]["activity_aliases_applied"], 0)
        self.assertEqual(rep_none["activity_aliases"], {})

        # Re-requesting B reuses its base and keeps the LRU cap at 2.
        rep_b_again = validate(df, MAPPING, cache=cache,
                               activity_aliases=aliases_b)
        self.assertIs(cache[key_b], base_b)
        self.assertEqual(len(cache), 2)
        self.assertEqual(rep_b_again, rep_b)

        # A was evicted: recomputed fresh, same result, still capped at 2.
        rep_a_again = validate(df, MAPPING, cache=cache,
                               activity_aliases=aliases_a)
        self.assertEqual(len(cache), 2)
        self.assertIn(key_a, cache)
        self.assertIn(key_b, cache)
        self.assertNotIn(key_none, cache)
        self.assertIsNot(cache[key_a], base_a)
        self.assertEqual(rep_a_again, rep_a)


class ActivityAliasUndoTest(unittest.TestCase):
    def test_removing_aliases_restores_names_and_identical_report(self):
        df = frame([
            ["C1", "Case  Review", "2026-01-01 09:00:00", "web"],
            ["C1", "Case Review", "2026-01-01 10:00:00", "web"],
            ["C1", "Approve", "2026-01-01 11:00:00", "shop"],
            ["C1", "", "2026-01-01 12:00:00", "web"],
            ["C2", "Case  Review", "2026-01-01 09:00:00", "shop"],
        ])
        before = df.copy(deep=True)
        baseline_report = validate(df, MAPPING)
        baseline_out = normalize(df, MAPPING)

        aliases = {"Case  Review": "Case Review"}
        with_report = validate(df, MAPPING, activity_aliases=aliases)
        with_out = normalize(df, MAPPING, activity_aliases=aliases)
        self.assertEqual(with_report["stats"]["unique_activities"], 2)
        self.assertEqual(with_out["concept:name"].tolist(),
                         ["Case Review", "Case Review", "Approve",
                          "Case Review"])
        self.assertNotEqual(with_report, baseline_report)

        after_report = validate(df, MAPPING)
        after_out = normalize(df, MAPPING)
        self.assertEqual(after_report, baseline_report)
        pd.testing.assert_frame_equal(after_out, baseline_out)
        self.assertEqual(after_out["concept:name"].tolist(),
                         ["Case  Review", "Case Review", "Approve",
                          "Case  Review"])
        self.assertEqual(after_report["stats"]["unique_activities"], 3)
        pd.testing.assert_frame_equal(df, before)


class ActivityAliasInputFormsTest(unittest.TestCase):
    def test_list_of_dicts_and_pairs_with_malformed_entries(self):
        df = frame([
            ["C1", "A", "2026-01-01 09:00:00", "web"],
            ["C1", "B", "2026-01-01 10:00:00", "web"],
            ["C1", "C", "2026-01-01 11:00:00", "web"],
            ["C1", "D", "2026-01-01 12:00:00", "web"],
        ])
        aliases = [
            {"from": " A ", "to": " Target "},
            ["B", "Target"],
            ("C", "C"),
            {"from": "D"},
            ("D",),
            {"from": "MissingTarget", "to": "NA"},
            {"from": "BlankTarget", "to": "   "},
            "not-a-pair",
            None,
            42,
            ("TooLong", "y" * 201),
            ("x" * 201, "Target"),
        ]
        for container in (aliases, tuple(aliases)):
            report = validate(df, MAPPING, activity_aliases=container)
            self.assertEqual(report["activity_aliases"],
                             {"A": "Target", "B": "Target"})
            self.assertEqual(report["stats"]["activity_aliases_applied"], 2)
            self.assertEqual(report["stats"]["unique_activities"], 3)
            self.assertEqual(report["stats"]["valid_events"], 4)
            out = normalize(df, MAPPING, activity_aliases=container)
            self.assertEqual(out["concept:name"].tolist(),
                             ["Target", "Target", "C", "D"])

    def test_non_mapping_or_malformed_only_input_is_ignored(self):
        df = frame([
            ["C1", "Approve", "2026-01-01 09:00:00", "web"],
            ["C1", "Review", "2026-01-01 10:00:00", "web"],
        ])
        baseline_report = validate(df, MAPPING)
        baseline_out = normalize(df, MAPPING)
        bogus_inputs = [
            None, "", "Approve", 123, 4.5, object(),
            [None, 42, "x", ("a",), {"from": "A"}, {"to": "B"}],
        ]
        for bogus in bogus_inputs:
            report = validate(df, MAPPING, activity_aliases=bogus)
            self.assertEqual(report["activity_aliases"], {}, repr(bogus))
            self.assertEqual(report["stats"]["activity_aliases_applied"], 0)
            self.assertEqual(report, baseline_report)
            out = normalize(df, MAPPING, activity_aliases=bogus)
            pd.testing.assert_frame_equal(out, baseline_out)


if __name__ == "__main__":
    unittest.main()
