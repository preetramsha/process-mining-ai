"""Validation/normalization contract for the import wizard.

Run: uv run python -m unittest discover -s tests -v
"""

import time
import unittest

import numpy as np
import pandas as pd

from ingestion import SOURCE_ROW_COLUMN, detect_columns, normalize, parse_upload, suggest_mappings, validate

MAPPING = {"case_id": "Case", "activity": "Activity", "timestamp": "TS"}


def frame(rows):
    return pd.DataFrame(rows, columns=["Case", "Activity", "TS", "Channel"])


class MissingActivityTest(unittest.TestCase):
    def setUp(self):
        self.df = frame([
            ["C1", "Order Received", "2026-01-01 09:00:00", "web"],
            ["C1", "", "2026-01-01 09:05:00", "web"],
            ["C1", "Product Shipped", "2026-01-01 10:00:00", "web"],
        ])

    def test_reports_exact_row_case_and_original_values(self):
        report = validate(self.df, MAPPING)
        self.assertFalse(report["blocking"])
        self.assertEqual(report["stats"]["total_source_rows"], 3)
        self.assertEqual(report["stats"]["valid_events"], 2)
        self.assertEqual(report["stats"]["invalid_events"], 1)
        self.assertEqual(report["stats"]["excluded_events"], 0)

        (row,) = report["invalid_rows"]
        self.assertEqual(row["row_index"], 1)
        self.assertEqual(row["source_row"], 2)
        self.assertEqual(row["file_row"], 3)
        self.assertEqual(row["case_id"], "C1")
        self.assertEqual(row["reasons"], ["missing_activity"])
        self.assertTrue(row["fixable_activity"])
        self.assertEqual(row["values"], {
            "Case": "C1", "Activity": "", "TS": "2026-01-01 09:05:00", "Channel": "web",
        })

    def test_manual_fix_revalidates_and_imports_in_chronological_place(self):
        fixes = [{"row_index": 1, "activity": "Payment Processed"}]
        report = validate(self.df, MAPPING, row_fixes=fixes)
        self.assertEqual(report["stats"]["invalid_events"], 0)
        self.assertEqual(report["stats"]["valid_events"], 3)
        self.assertEqual(report["stats"]["fixed_rows"], 1)
        self.assertEqual(report["stats"]["unique_activities"], 3)

        out = normalize(self.df, MAPPING, row_fixes=fixes)
        self.assertEqual(out["concept:name"].tolist(),
                         ["Order Received", "Payment Processed", "Product Shipped"])
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(), [1, 2, 3])

    def test_explicit_exclusion_counts_and_drops_only_that_row(self):
        report = validate(self.df, MAPPING, excluded_rows=[1])
        self.assertEqual(report["stats"]["invalid_events"], 0)
        self.assertEqual(report["stats"]["excluded_events"], 1)
        self.assertEqual(report["stats"]["valid_events"], 2)

        out = normalize(self.df, MAPPING, excluded_rows=[1])
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(), [1, 3])

    def test_blank_or_token_fix_is_never_accepted(self):
        for bogus in ("", "NA", "null", "  "):
            report = validate(self.df, MAPPING,
                              row_fixes=[{"row_index": 1, "activity": bogus}])
            self.assertEqual(report["stats"]["invalid_events"], 1, bogus)
            self.assertEqual(report["stats"]["fixed_rows"], 0, bogus)

    def test_fix_does_not_overwrite_a_present_activity(self):
        fixes = [{"row_index": 0, "activity": "Invented"}]
        out = normalize(self.df, MAPPING, row_fixes=fixes)
        self.assertNotIn("Invented", out["concept:name"].tolist())


class OtherInvalidRowsTest(unittest.TestCase):
    def test_missing_case_id_is_reported_and_excludable_but_not_fixable(self):
        df = frame([
            ["C1", "A", "2026-01-01 09:00:00", "web"],
            ["", "B", "2026-01-01 09:05:00", "web"],
        ])
        report = validate(df, MAPPING)
        (row,) = report["invalid_rows"]
        self.assertEqual(row["reasons"], ["missing_case_id"])
        self.assertEqual(row["case_id"], "")
        self.assertFalse(row["fixable_activity"])

        report = validate(df, MAPPING, row_fixes=[{"row_index": 1, "activity": "B"}])
        self.assertEqual(report["stats"]["invalid_events"], 1)

        out = normalize(df, MAPPING, excluded_rows=[1])
        self.assertEqual(len(out), 1)

    def test_invalid_timestamp_is_reported_and_excludable(self):
        df = frame([
            ["C1", "A", "2026-01-01 09:00:00", "web"],
            ["C1", "B", "not-a-date", "web"],
            ["C1", "C", "", "web"],
        ])
        report = validate(df, MAPPING)
        self.assertEqual(report["stats"]["invalid_events"], 2)
        self.assertEqual([r["reasons"] for r in report["invalid_rows"]],
                         [["invalid_timestamp"], ["invalid_timestamp"]])
        codes = {w["code"] for w in report["warnings"]}
        self.assertIn("invalid_timestamps", codes)

        out = normalize(df, MAPPING, exclude_all_invalid=True)
        self.assertEqual(out["concept:name"].tolist(), ["A"])
        report = validate(df, MAPPING, exclude_all_invalid=True)
        self.assertEqual(report["stats"]["invalid_events"], 0)
        self.assertEqual(report["stats"]["excluded_events"], 2)
        self.assertEqual(report["stats"]["valid_events"], 1)


class ChronologicalOrderingTest(unittest.TestCase):
    def test_out_of_order_counts_examples_and_stable_normalization(self):
        df = frame([
            ["C1", "C", "2026-01-01 11:00:00", "web"],
            ["C1", "A", "2026-01-01 09:00:00", "web"],
            ["C2", "X", "2026-01-01 09:00:00", "shop"],
            ["C1", "B", "2026-01-01 10:00:00", "web"],
            ["C2", "Y", "2026-01-01 08:00:00", "shop"],
        ])
        report = validate(df, MAPPING)
        ordering = report["ordering"]
        self.assertEqual(ordering["out_of_order_events"], 2)
        self.assertEqual(ordering["affected_cases"], 2)
        self.assertTrue(ordering["auto_sort"])
        self.assertFalse(ordering["deletes_events"])
        self.assertEqual(ordering["affected_case_ids_sample"], ["C1", "C2"])

        example = ordering["examples"][0]
        self.assertEqual(example["case_id"], "C1")
        self.assertEqual([e["source_row"] for e in example["events"]], [1, 2, 4])
        self.assertEqual([e["out_of_order"] for e in example["events"]],
                         [False, True, False])

        out = normalize(df, MAPPING)
        self.assertEqual(len(out), 5)  # nothing lost
        self.assertEqual(sorted(out[SOURCE_ROW_COLUMN]), [1, 2, 3, 4, 5])  # nothing duplicated
        c1 = out[out["case:concept:name"] == "C1"]
        self.assertEqual(c1["concept:name"].tolist(), ["A", "B", "C"])
        self.assertEqual(c1[SOURCE_ROW_COLUMN].tolist(), [2, 4, 1])

    def test_identical_timestamps_keep_relative_source_order(self):
        df = frame([
            ["C1", "Second", "2026-01-01 09:00:00", "web"],
            ["C1", "First", "2026-01-01 09:00:00", "web"],
            ["C1", "Third", "2026-01-01 10:00:00", "web"],
        ])
        out = normalize(df, MAPPING)
        self.assertEqual(out["concept:name"].tolist(), ["Second", "First", "Third"])
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(), [1, 2, 3])

    def test_duplicate_events_are_preserved_not_deduplicated(self):
        df = frame([
            ["C1", "A", "2026-01-01 09:00:00", "web"],
            ["C1", "A", "2026-01-01 09:00:00", "web"],
        ])
        report = validate(df, MAPPING)
        dup = next(w for w in report["warnings"] if w["code"] == "duplicate_events")
        self.assertEqual(dup["count"], 2)
        self.assertEqual(len(normalize(df, MAPPING)), 2)

    def test_custom_attributes_preserved_and_input_frame_untouched(self):
        df = frame([
            ["C1", "B", "2026-01-01 10:00:00", "web"],
            ["C1", "A", "2026-01-01 09:00:00", "shop"],
        ])
        before = df.copy(deep=True)
        report = validate(df, MAPPING)
        self.assertEqual(report["stats"]["preserved_custom_attributes"], ["Channel"])
        out = normalize(df, MAPPING)
        self.assertEqual(out["Channel"].tolist(), ["shop", "web"])
        pd.testing.assert_frame_equal(df, before)  # uploaded data never mutated


class CacheTest(unittest.TestCase):
    """Row fixes/exclusions must reuse the parsed base, not reprocess."""

    def test_cached_base_is_reused_and_adjusted_per_row_change(self):
        df = frame([
            ["C1", "A", "2026-01-01 09:00:00", "web"],
            ["C1", "", "2026-01-01 10:00:00", "web"],
            ["C2", "B", "2026-01-01 09:30:00", "shop"],
        ])
        cache = {}
        first = validate(df, MAPPING, cache=cache)
        self.assertEqual(len(cache), 1)
        (base_key,) = cache
        base_before = cache[base_key]

        fixed = validate(df, MAPPING, cache=cache,
                         row_fixes=[{"row_index": 1, "activity": "New Act"}])
        self.assertIs(cache[base_key], base_before)  # same parsed base reused
        self.assertEqual(fixed["stats"]["valid_events"], 3)
        self.assertEqual(fixed["stats"]["unique_activities"], 3)

        excluded = validate(df, MAPPING, cache=cache, excluded_rows=[2])
        self.assertIs(cache[base_key], base_before)
        self.assertEqual(excluded["stats"]["valid_events"], 1)
        self.assertEqual(excluded["stats"]["total_cases"], 1)

        # A different timestamp column is a different mapping: new base.
        other = dict(MAPPING, timestamp="Channel")
        validate(df, other, cache=cache)
        self.assertEqual(len(cache), 2)
        self.assertEqual(first["stats"]["valid_events"], 2)


class AnalyzeIntegrationTest(unittest.TestCase):
    def test_analyze_sorts_chronologically_and_hides_source_row_attribute(self):
        from api import analyze

        df = pd.DataFrame([
            ["C1", "B", "2026-01-01 10:00:00"],
            ["C1", "A", "2026-01-01 09:00:00"],
            ["C1", "A2", "2026-01-01 09:00:00"],
        ], columns=["case_id", "activity", "timestamp"])
        result = analyze(df)
        self.assertEqual(result["summary"]["events"], 3)
        self.assertEqual(result["cases"][0]["activities"], ["A", "A2", "B"])
        self.assertNotIn(SOURCE_ROW_COLUMN, result["attributes"])
        self.assertTrue(result["summary"]["source_rows_preserved"])


def large_frame(n_cases=25_000, per_case=10):
    """250,000 events, deterministically shuffled, one bad Activity."""
    cases = np.repeat([f"Case-{i:06d}" for i in range(n_cases)], per_case)
    activities = np.tile([f"Act-{j}" for j in range(per_case)], n_cases)
    start = pd.Timestamp("2026-01-01 00:00:00")
    minutes = np.tile(np.arange(per_case) * 10, n_cases)
    timestamps = (start + pd.to_timedelta(minutes, unit="min")).strftime("%Y-%m-%d %H:%M:%S")
    df = pd.DataFrame({
        "Case": cases, "Activity": activities, "TS": timestamps,
        "Channel": np.tile(["web", "shop"], len(cases) // 2 + 1)[:len(cases)],
    })
    df = df.sample(frac=1.0, random_state=42).reset_index(drop=True)
    df.loc[123_456, "Activity"] = ""
    return df


class LargeDatasetTest(unittest.TestCase):
    def test_250k_events_validate_fix_and_normalize_without_loss(self):
        df = large_frame()
        self.assertEqual(len(df), 250_000)
        cache = {}
        started = time.perf_counter()
        report = validate(df, MAPPING, cache=cache)
        first_seconds = time.perf_counter() - started

        self.assertEqual(report["stats"]["total_source_rows"], 250_000)
        self.assertEqual(report["stats"]["valid_events"], 249_999)
        self.assertEqual(report["stats"]["invalid_events"], 1)
        self.assertGreater(report["stats"]["out_of_order_events"], 0)
        self.assertGreater(report["stats"]["affected_cases"], 0)
        (row,) = report["invalid_rows"]
        self.assertEqual(row["row_index"], 123_456)
        self.assertEqual(row["source_row"], 123_457)

        # One row decision revalidates from the cached base.
        started = time.perf_counter()
        excluded = validate(df, MAPPING, cache=cache, excluded_rows=[123_456])
        revalidate_seconds = time.perf_counter() - started
        self.assertEqual(excluded["stats"]["invalid_events"], 0)
        self.assertEqual(excluded["stats"]["excluded_events"], 1)
        self.assertEqual(excluded["stats"]["valid_events"], 249_999)

        started = time.perf_counter()
        out = normalize(df, MAPPING, excluded_rows=[123_456])
        normalize_seconds = time.perf_counter() - started

        self.assertEqual(len(out), 249_999)
        self.assertEqual(set(out[SOURCE_ROW_COLUMN]), set(range(1, 250_001)) - {123_457})
        # Chronological within every case after normalization.
        diffs = out.groupby("case:concept:name")["time:timestamp"].diff().dropna()
        self.assertTrue((diffs >= pd.Timedelta(0)).all())

        print(f"\n250k rows: first validate {first_seconds:.2f}s, "
              f"cached revalidate {revalidate_seconds:.2f}s, "
              f"normalize {normalize_seconds:.2f}s")
        self.assertLess(revalidate_seconds, first_seconds)
        self.assertLess(first_seconds + normalize_seconds, 60)


INCIDENT_HEADER = (
    "Case ID;Variant;Priority;Reporter;Timestamp;Event;Issue Type;Resolver;"
    "Report Channel;Short Description;Customer Satisfaction"
)
INCIDENT_ROWS = [
    "INC0001;Variant 4;Medium;Alice;17/11/2023 11:17;Ticket created;Performance Issue;;Website;Application crash;3",
    "INC0001;Variant 4;Medium;Alice;17/11/2023 13:30;Ticket assigned to level 1 support;Performance Issue;Sam;Website;Application crash;3",
    "INC0001;Variant 4;Medium;Alice;17/11/2023 21:28;Ticket closed;Performance Issue;;Website;Application crash;3",
    "INC0002;Variant 3;High;Charlie;15/08/2023 7:08;Ticket created;Performance Issue;;App;Data loss issue;3",
]
INCIDENT_MAPPING = {"case_id": "Case ID", "activity": "Event", "timestamp": "Timestamp"}


def incident_df(extra_text=""):
    text = INCIDENT_HEADER + "\n" + "\n".join(INCIDENT_ROWS) + "\n" + extra_text
    return parse_upload("Incident_Management_CSV.csv", text.encode())


class IncidentCsvRegressionTest(unittest.TestCase):
    """Regression for the semicolon incident log (DD/MM/YYYY HH:MM,
    empty optional Resolver). The one genuinely invalid row in the
    full 242,901-row file is INC0305 at file line 2336, whose Event
    cell is a single space -- see test_whitespace_activity_diagnostic."""

    def test_supplied_records_parse_map_and_pass(self):
        df, fmt, delim = incident_df()
        self.assertEqual(fmt, "csv")
        self.assertEqual(delim, ";")
        self.assertEqual(df.shape, (4, 11))

        suggestions = suggest_mappings(detect_columns(df))
        self.assertEqual(suggestions["case_id"], "Case ID")
        self.assertEqual(suggestions["activity"], "Event")
        self.assertEqual(suggestions["timestamp"], "Timestamp")

        report = validate(df, INCIDENT_MAPPING)
        self.assertEqual(report["stats"]["valid_events"], 4)
        self.assertEqual(report["stats"]["invalid_events"], 0)  # empty Resolver is fine

        out = normalize(df, INCIDENT_MAPPING)
        self.assertEqual(len(out), 4)  # no valid record discarded
        self.assertEqual(out["concept:name"].tolist(), [
            "Ticket created", "Ticket assigned to level 1 support",
            "Ticket closed", "Ticket created",
        ])
        self.assertEqual(out["time:timestamp"].tolist(), [
            pd.Timestamp("2023-11-17 11:17"), pd.Timestamp("2023-11-17 13:30"),
            pd.Timestamp("2023-11-17 21:28"), pd.Timestamp("2023-08-15 07:08"),
        ])
        self.assertEqual(out["Resolver"].iloc[1], "Sam")
        self.assertTrue(out["Resolver"].drop(index=1).isna().all())
        self.assertEqual(out[SOURCE_ROW_COLUMN].tolist(), [1, 2, 3, 4])

    def test_dayfirst_parsing_of_ambiguous_dates(self):
        row = ("INC0009;Variant 1;Low;Bob;05/08/2023 7:08;Ticket created;"
               "Performance Issue;;App;Data loss issue;3")
        df, _fmt, _delim = parse_upload(
            "x.csv", (INCIDENT_HEADER + "\n" + row + "\n").encode())
        out = normalize(df, INCIDENT_MAPPING)
        # 05/08/2023 is 5 August, not May 8.
        self.assertEqual(out["time:timestamp"].iloc[0], pd.Timestamp("2023-08-05 07:08"))

    def test_blank_and_whitespace_lines_are_ignored_not_events(self):
        for extra in ("\n", "   \n", ";;;;;;;;;;\n", "\n\n   \n"):
            df, _fmt, delim = incident_df(extra)
            self.assertEqual(delim, ";", repr(extra))
            self.assertEqual(len(df), 4, repr(extra))
            self.assertEqual(len(normalize(df, INCIDENT_MAPPING)), 4, repr(extra))

    def test_blank_lines_do_not_shift_later_source_row_numbers(self):
        bad = ("INC0305;Variant 10;High;Bob;14/06/2023 9:37; ;Performance Issue;"
               "Sam;Website;Data loss issue;1")
        text = "\n".join([INCIDENT_HEADER, INCIDENT_ROWS[0], "", "   ", bad]) + "\n"
        df, _fmt, _delim = parse_upload("x.csv", text.encode())
        self.assertEqual(len(df), 2)
        (row,) = validate(df, INCIDENT_MAPPING)["invalid_rows"]
        self.assertEqual(row["row_index"], 1)      # position in parsed frame
        self.assertEqual(row["source_row"], 4)     # data row in file (blanks counted)
        self.assertEqual(row["file_row"], 5)       # physical CSV line

    def test_whitespace_activity_diagnostic(self):
        # The actual offending pattern from the full dataset (line 2336):
        # Event is a single space, Resolver is legitimately 'Sam'.
        bad = ("INC0305;Variant 10;High;Bob;14/06/2023 9:37; ;Performance Issue;"
               "Sam;Website;Data loss issue;1")
        df, _fmt, _delim = parse_upload(
            "x.csv", (INCIDENT_HEADER + "\n" + bad + "\n").encode())
        report = validate(df, INCIDENT_MAPPING)
        (row,) = report["invalid_rows"]
        self.assertEqual(row["error"], "Missing activity")
        self.assertEqual(row["case_id"], "INC0305")
        self.assertEqual(row["mapped_column"], "Event")
        self.assertEqual(row["raw_value"], " ")
        self.assertIsNone(row["parsed_value"])
        self.assertEqual(row["missing_kind"], "whitespace_only")
        self.assertEqual(row["values"]["Resolver"], "Sam")
        warning = next(w for w in report["warnings"] if w["code"] == "missing_activity")
        self.assertEqual(warning["first_offending_row"]["raw_value"], " ")
        # Identified, not invented: still invalid until fixed/excluded.
        self.assertEqual(report["stats"]["invalid_events"], 1)

    def test_mapping_resolution_is_case_and_whitespace_tolerant(self):
        df, _fmt, _delim = incident_df()
        sloppy = {"case_id": " case id ", "activity": "EVENT", "timestamp": "Timestamp"}
        report = validate(df, sloppy)
        self.assertEqual(report["stats"]["valid_events"], 4)
        self.assertEqual(len(normalize(df, sloppy)), 4)


class MissingKindClassificationTest(unittest.TestCase):
    def test_null_nan_empty_whitespace_and_token_are_distinguished(self):
        df = pd.DataFrame({
            "Case": [f"C{i}" for i in range(5)],
            "Activity": pd.Series([None, np.nan, "", "   ", "NA"], dtype=object),
            "TS": ["2026-01-01 09:00:00"] * 5,
        })
        report = validate(df, MAPPING)
        self.assertEqual(report["stats"]["invalid_events"], 5)
        kinds = [r["missing_kind"] for r in report["invalid_rows"]]
        self.assertEqual(kinds, ["null", "NaN", "empty_string", "whitespace_only", "missing_token"])
        self.assertEqual([r["raw_value"] for r in report["invalid_rows"]],
                         [None, None, "", "   ", "NA"])
        self.assertTrue(all(r["parsed_value"] is None for r in report["invalid_rows"]))


if __name__ == "__main__":
    unittest.main()
