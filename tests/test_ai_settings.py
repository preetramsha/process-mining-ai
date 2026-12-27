"""Contract tests for non-secret AI settings in ``ai/settings.py``.

Run: uv run python -m unittest tests.test_ai_settings -v
     uv run python -m unittest discover -s tests -v
"""

import json
import os
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from ai import settings as ai_settings

EXPECTED_DEFAULTS = {
    "enabled": False,
    "provider_id": "",
    "model_id": "",
    "auto_generate": False,
    "timeout_seconds": 0,
    "max_agent_steps": 8,
    "sharing_level": 1,
    "category_columns": [],
    "sample_columns": [],
    "sample_rows": 20,
    "debug_logging": False,
}


class SettingsTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.settings_file = self.tmp_path / "ai-settings.json"
        self._env = mock.patch.dict(
            os.environ, {"AI_SETTINGS_PATH": str(self.settings_file)}
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def _assert_rejected(self, patch, field, path=None):
        before_exists = (
            (self.settings_file if path is None else Path(path)).exists()
        )
        before = (
            (self.settings_file if path is None else Path(path)).read_bytes()
            if before_exists
            else None
        )
        with self.assertRaises(ValueError) as ctx:
            ai_settings.save_settings(patch, path=path)
        self.assertIn(field, str(ctx.exception))
        target = self.settings_file if path is None else Path(path)
        self.assertEqual(target.exists(), before_exists)
        if before_exists:
            self.assertEqual(target.read_bytes(), before)


class DefaultsAndRoundTripTest(SettingsTestCase):
    def test_defaults_match_contract(self):
        self.assertEqual(ai_settings.default_settings(), EXPECTED_DEFAULTS)
        self.assertFalse(EXPECTED_DEFAULTS["enabled"])
        self.assertFalse(EXPECTED_DEFAULTS["auto_generate"])
        self.assertEqual(EXPECTED_DEFAULTS["timeout_seconds"], 0)
        self.assertEqual(EXPECTED_DEFAULTS["sharing_level"], 1)
        self.assertEqual(EXPECTED_DEFAULTS["max_agent_steps"], 8)
        self.assertEqual(EXPECTED_DEFAULTS["sample_rows"], 20)

    def test_default_settings_returns_fresh_copies(self):
        first = ai_settings.default_settings()
        first["category_columns"].append("Dept")
        first["sample_columns"].append("Case")
        first["enabled"] = True
        second = ai_settings.default_settings()
        self.assertEqual(second, EXPECTED_DEFAULTS)
        self.assertEqual(second["category_columns"], [])
        self.assertEqual(second["sample_columns"], [])
        self.assertFalse(second["enabled"])

    def test_load_missing_file_returns_defaults_without_creating_it(self):
        nested = self.tmp_path / "missing" / "ai-settings.json"
        self.assertEqual(ai_settings.load_settings(nested), EXPECTED_DEFAULTS)
        self.assertFalse(nested.exists())
        self.assertEqual(ai_settings.load_settings(), EXPECTED_DEFAULTS)
        self.assertFalse(self.settings_file.exists())

    def test_save_load_round_trip_all_fields(self):
        patch = {
            "enabled": True,
            "provider_id": "  openai  ",
            "model_id": "\tgpt-4o\n",
            "auto_generate": True,
            "timeout_seconds": 0,
            "max_agent_steps": 12,
            "sharing_level": 2,
            "category_columns": ["Dept", " Team ", "Dept"],
            "sample_columns": ["Case ID"],
            "sample_rows": 30,
            "debug_logging": True,
        }
        saved = ai_settings.save_settings(patch)
        expected = {
            "enabled": True,
            "provider_id": "openai",
            "model_id": "gpt-4o",
            "auto_generate": True,
            "timeout_seconds": 0,
            "max_agent_steps": 12,
            "sharing_level": 2,
            "category_columns": ["Dept", "Team"],
            "sample_columns": ["Case ID"],
            "sample_rows": 30,
            "debug_logging": True,
        }
        self.assertEqual(saved, expected)
        self.assertEqual(ai_settings.load_settings(), expected)
        self.assertEqual(ai_settings.load_settings(self.settings_file), expected)
        on_disk = json.loads(self.settings_file.read_text("utf-8"))
        self.assertEqual(on_disk, expected)

    def test_partial_patch_merges_over_existing_settings(self):
        ai_settings.save_settings({"enabled": True, "provider_id": "deepseek"})
        saved = ai_settings.save_settings({"sharing_level": 3, "sample_rows": 50})
        self.assertEqual(saved["sharing_level"], 3)
        self.assertEqual(saved["sample_rows"], 50)
        self.assertTrue(saved["enabled"])
        self.assertEqual(saved["provider_id"], "deepseek")
        self.assertEqual(ai_settings.load_settings(), saved)

    def test_accepts_boundary_values(self):
        saved = ai_settings.save_settings({
            "timeout_seconds": 604800,
            "max_agent_steps": 1,
            "sharing_level": 1,
            "sample_rows": 1,
            "provider_id": "p" * 200,
            "model_id": "m" * 200,
            "category_columns": [f"c{i}" for i in range(100)],
            "sample_columns": [f"s{i}" for i in range(100)],
        })
        self.assertEqual(saved["timeout_seconds"], 604800)
        self.assertEqual(saved["max_agent_steps"], 1)
        self.assertEqual(saved["sharing_level"], 1)
        self.assertEqual(saved["sample_rows"], 1)
        self.assertEqual(len(saved["provider_id"]), 200)
        self.assertEqual(len(saved["category_columns"]), 100)
        saved = ai_settings.save_settings({
            "max_agent_steps": 50,
            "sharing_level": 3,
            "sample_rows": 50,
        })
        self.assertEqual(saved["max_agent_steps"], 50)
        self.assertEqual(saved["sharing_level"], 3)
        self.assertEqual(saved["sample_rows"], 50)


class ValidationTest(SettingsTestCase):
    def test_timeout_seconds_zero_is_infinite_and_other_values(self):
        self.assertEqual(ai_settings.save_settings({"timeout_seconds": 0})["timeout_seconds"], 0)
        self.assertEqual(ai_settings.save_settings({"timeout_seconds": 3600})["timeout_seconds"], 3600)
        for bad in (-1, 604801, 1.5, 1.0, "10", None, True, False, [], {}):
            with self.subTest(bad=bad):
                self._assert_rejected({"timeout_seconds": bad}, "timeout_seconds")

    def test_invalid_int_settings_rejected_and_file_unchanged(self):
        ai_settings.save_settings({"max_agent_steps": 9, "sharing_level": 2, "sample_rows": 21})
        cases = [
            ("max_agent_steps", 0),
            ("max_agent_steps", 51),
            ("max_agent_steps", True),
            ("max_agent_steps", 8.0),
            ("max_agent_steps", "8"),
            ("sharing_level", 0),
            ("sharing_level", 4),
            ("sharing_level", False),
            ("sharing_level", "1"),
            ("sample_rows", 0),
            ("sample_rows", 51),
            ("sample_rows", True),
            ("sample_rows", 20.0),
            ("sample_rows", "20"),
        ]
        for field, bad in cases:
            with self.subTest(field=field, bad=bad):
                self._assert_rejected({field: bad}, field)
        self.assertEqual(ai_settings.load_settings()["max_agent_steps"], 9)
        self.assertEqual(ai_settings.load_settings()["sharing_level"], 2)
        self.assertEqual(ai_settings.load_settings()["sample_rows"], 21)

    def test_bool_fields_reject_strings_and_ints(self):
        ai_settings.save_settings({})
        for field in ("enabled", "auto_generate", "debug_logging"):
            for bad in ("true", "false", 1, 0, None, [], 1.0):
                with self.subTest(field=field, bad=bad):
                    self._assert_rejected({field: bad}, field)
            self.assertIs(ai_settings.save_settings({field: True})[field], True)
            self.assertIs(ai_settings.save_settings({field: False})[field], False)

    def test_provider_model_trim_and_length(self):
        saved = ai_settings.save_settings({
            "provider_id": "  openai  ",
            "model_id": "\tdeepseek-v4-pro \n",
        })
        self.assertEqual(saved["provider_id"], "openai")
        self.assertEqual(saved["model_id"], "deepseek-v4-pro")
        self.assertEqual(ai_settings.save_settings({"provider_id": "  "})["provider_id"], "")
        self._assert_rejected({"provider_id": "p" * 201}, "provider_id")
        self._assert_rejected({"model_id": "m" * 201}, "model_id")
        for bad in (123, None, ["x"], {"a": 1}, True):
            with self.subTest(bad=bad):
                self._assert_rejected({"provider_id": bad}, "provider_id")
                self._assert_rejected({"model_id": bad}, "model_id")

    def test_columns_dedupe_trim_preserve_order(self):
        saved = ai_settings.save_settings({
            "category_columns": [" Dept ", "Team", "Dept", "  Team  ", "Region"],
            "sample_columns": ("Case ID", " Activity ", "Case ID"),
        })
        self.assertEqual(saved["category_columns"], ["Dept", "Team", "Region"])
        self.assertEqual(saved["sample_columns"], ["Case ID", "Activity"])
        # Dedupe happens before the 100-entry limit.
        saved = ai_settings.save_settings({"category_columns": ["Only"] * 150})
        self.assertEqual(saved["category_columns"], ["Only"])

    def test_columns_validation_rejects_bad_shapes_and_entries(self):
        ai_settings.save_settings({"category_columns": ["Dept"], "sample_columns": ["Case"]})
        bad_values = [
            "Dept",
            {"Dept": True},
            123,
            None,
            ["ok", ""],
            ["ok", "   "],
            ["ok", 3],
            ["ok", None],
            ["ok", ["nested"]],
            ["x" * 201],
            [f"col{i}" for i in range(101)],
        ]
        for field in ("category_columns", "sample_columns"):
            for bad in bad_values:
                with self.subTest(field=field, bad=bad if not isinstance(bad, list) or len(bad) < 5 else "long"):
                    self._assert_rejected({field: bad}, field)
        self.assertEqual(ai_settings.load_settings()["category_columns"], ["Dept"])
        self.assertEqual(ai_settings.load_settings()["sample_columns"], ["Case"])

    def test_non_dict_patch_rejected_without_writing(self):
        for bad in ([], "enabled", 1, None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    ai_settings.save_settings(bad)
                self.assertFalse(self.settings_file.exists())


class SecretsAndRobustnessTest(SettingsTestCase):
    def test_unknown_and_secret_like_keys_ignored_on_save(self):
        patch = {
            "enabled": True,
            "not_a_setting": 123,
            "api_key": "sk-super-secret-value",
            "key": "key-secret-value",
            "token": "token-secret-value",
            "secret": "secret-value",
            "password": "password-secret-value",
            "credentials": {"user": "cred-secret-value"},
            "authorization": "Bearer header-secret-value",
            "headers": {"X-Api-Key": "header-secret-value"},
        }
        saved = ai_settings.save_settings(patch)
        self.assertEqual(set(saved), set(EXPECTED_DEFAULTS))
        self.assertTrue(saved["enabled"])
        for forbidden in (
            "not_a_setting", "api_key", "sk-super-secret-value",
            "key-secret-value", "token-secret-value", "secret-value",
            "password-secret-value", "cred-secret-value", "header-secret-value",
        ):
            self.assertNotIn(forbidden, json.dumps(saved))
            self.assertNotIn(forbidden, self.settings_file.read_text("utf-8"))
        self.assertEqual(json.loads(self.settings_file.read_text("utf-8")), saved)
        self.assertEqual(ai_settings.load_settings(), saved)

    def test_secret_like_keys_never_returned_on_load(self):
        raw = {
            "enabled": True,
            "api_key": "sk-file-secret",
            "token": "tok-file-secret",
            "password": "pw-file-secret",
            "credentials": "cred-file-secret",
            "unknown": "unknown-value",
        }
        self.settings_file.write_text(json.dumps(raw), encoding="utf-8")
        loaded = ai_settings.load_settings()
        self.assertEqual(set(loaded), set(EXPECTED_DEFAULTS))
        self.assertTrue(loaded["enabled"])
        serialized = json.dumps(loaded)
        for secret in ("sk-file-secret", "tok-file-secret", "pw-file-secret",
                       "cred-file-secret", "unknown-value"):
            self.assertNotIn(secret, serialized)

    def test_corrupt_non_dict_and_unreadable_files_fall_back_to_defaults(self):
        for content in ("{not json", "", "[]", '"just a string"', "null", "42"):
            with self.subTest(content=content):
                self.settings_file.write_text(content, encoding="utf-8")
                self.assertEqual(ai_settings.load_settings(), EXPECTED_DEFAULTS)
        self.settings_file.write_bytes(b"\xff\xfe\x00bad utf8")
        self.assertEqual(ai_settings.load_settings(), EXPECTED_DEFAULTS)
        # Passing a directory path is unreadable and also yields defaults.
        self.assertEqual(ai_settings.load_settings(self.tmp_path), EXPECTED_DEFAULTS)

    def test_stored_valid_and_invalid_fields_merge_individually(self):
        raw = {
            "enabled": "yes",
            "auto_generate": True,
            "debug_logging": 1,
            "timeout_seconds": -5,
            "max_agent_steps": 10,
            "sharing_level": 9,
            "sample_rows": 25,
            "provider_id": 123,
            "model_id": "  gpt-4o  ",
            "category_columns": "bad",
            "sample_columns": ["ok", 1],
        }
        self.settings_file.write_text(json.dumps(raw), encoding="utf-8")
        loaded = ai_settings.load_settings()
        self.assertEqual(loaded, {
            "enabled": False,
            "provider_id": "",
            "model_id": "gpt-4o",
            "auto_generate": True,
            "timeout_seconds": 0,
            "max_agent_steps": 10,
            "sharing_level": 1,
            "category_columns": [],
            "sample_columns": [],
            "sample_rows": 25,
            "debug_logging": False,
        })

    def test_stored_values_are_normalized_on_load(self):
        raw = {
            "provider_id": "  deepseek ",
            "category_columns": [" Dept ", "Dept", "Team"],
            "sample_columns": ["Case", " Case "],
        }
        self.settings_file.write_text(json.dumps(raw), encoding="utf-8")
        loaded = ai_settings.load_settings()
        self.assertEqual(loaded["provider_id"], "deepseek")
        self.assertEqual(loaded["category_columns"], ["Dept", "Team"])
        self.assertEqual(loaded["sample_columns"], ["Case"])


class AtomicWriteAndPathsTest(SettingsTestCase):
    def test_save_creates_file_via_env_override_without_temp_leftovers(self):
        saved = ai_settings.save_settings({"enabled": True})
        self.assertTrue(self.settings_file.exists())
        self.assertEqual(json.loads(self.settings_file.read_text("utf-8")), saved)
        self.assertEqual([p.name for p in self.tmp_path.iterdir()], ["ai-settings.json"])
        if os.name == "posix":
            mode = stat.S_IMODE(self.settings_file.stat().st_mode)
            self.assertEqual(mode, 0o600)

    def test_explicit_path_overrides_env_and_creates_parents(self):
        explicit = self.tmp_path / "nested" / "dir" / "custom.json"
        saved = ai_settings.save_settings({"sharing_level": 2}, path=explicit)
        self.assertEqual(saved["sharing_level"], 2)
        self.assertTrue(explicit.exists())
        self.assertFalse(self.settings_file.exists())
        self.assertEqual(ai_settings.load_settings(explicit), saved)
        self.assertEqual(ai_settings.load_settings(), EXPECTED_DEFAULTS)
        self.assertEqual([p.name for p in explicit.parent.iterdir()], ["custom.json"])

    def test_settings_path_honors_env_at_call_time_and_default(self):
        self.assertEqual(ai_settings.settings_path(), self.settings_file)
        other = self.tmp_path / "other" / "settings.json"
        with mock.patch.dict(os.environ, {"AI_SETTINGS_PATH": str(other)}):
            self.assertEqual(ai_settings.settings_path(), other)
            ai_settings.save_settings({"enabled": True})
            self.assertTrue(other.exists())
            self.assertFalse(self.settings_file.exists())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AI_SETTINGS_PATH", None)
            expected_default = (
                Path(ai_settings.__file__).resolve().parent.parent / "ai-settings.json"
            )
            self.assertEqual(ai_settings.settings_path(), expected_default)

    def test_failed_replace_keeps_original_and_cleans_up_temp_file(self):
        ai_settings.save_settings({"enabled": True, "provider_id": "original"})
        original = self.settings_file.read_bytes()
        with mock.patch.object(ai_settings.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                ai_settings.save_settings({"enabled": False, "provider_id": "changed"})
        self.assertEqual(self.settings_file.read_bytes(), original)
        self.assertEqual([p.name for p in self.tmp_path.iterdir()], ["ai-settings.json"])
        saved = ai_settings.save_settings({"enabled": False})
        self.assertFalse(saved["enabled"])
        self.assertEqual(saved["provider_id"], "original")

    def test_concurrent_saves_are_serialized_without_lost_updates(self):
        ai_settings.save_settings({})
        patches = [
            {"enabled": True},
            {"provider_id": "deepseek"},
            {"max_agent_steps": 12},
            {"sharing_level": 3},
            {"sample_rows": 33},
        ]
        errors = []

        def worker(patch):
            try:
                for _ in range(3):
                    ai_settings.save_settings(patch, path=self.settings_file)
            except Exception as exc:  # pragma: no cover - surfaced by assertion
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(p,)) for p in patches]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(errors, [])
        final = ai_settings.load_settings(self.settings_file)
        self.assertTrue(final["enabled"])
        self.assertEqual(final["provider_id"], "deepseek")
        self.assertEqual(final["max_agent_steps"], 12)
        self.assertEqual(final["sharing_level"], 3)
        self.assertEqual(final["sample_rows"], 33)
        self.assertEqual([p.name for p in self.tmp_path.iterdir()], ["ai-settings.json"])


if __name__ == "__main__":
    unittest.main()
