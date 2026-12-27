"""Phase 1 API tests: AI guard, settings, status, test connection, key proxy.

No real model calls or real sidecar are used; the Python client calls are
mocked or hit a fake localhost server in test_ai_client.py.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import api
from ai import client as ai_client
from robyn.testing import TestClient


class AiApiTestCase(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(api.app)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings_path = str(Path(self._tmp.name) / "ai-settings.json")
        self._env = mock.patch.dict(
            os.environ,
            {
                "AI_SETTINGS_PATH": self.settings_path,
                "AI_TOKEN_FILE": str(Path(self._tmp.name) / "token"),
            },
        )
        self._env.start()
        self.addCleanup(self._env.stop)


class AiRequestGuardTest(AiApiTestCase):
    def test_post_requires_json_content_type(self):
        response = self.client.post(
            "/api/ai/settings",
            body=json.dumps({"enabled": True}),
            headers={"Content-Type": "text/plain"},
        )
        body = response.json()
        self.assertIn("error", body)
        self.assertIn("application/json", body["error"])

    def test_post_rejects_missing_content_type(self):
        response = self.client.post("/api/ai/settings", body=json.dumps({"enabled": True}))
        self.assertIn("application/json", response.json()["error"])

    def test_post_rejects_unexpected_origin(self):
        response = self.client.post(
            "/api/ai/settings",
            body=json.dumps({"enabled": True}),
            headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
        )
        self.assertIn("Unexpected Origin", response.json()["error"])

    def test_post_accepts_allowed_origins_and_no_origin(self):
        for origin in ("http://localhost:5173", "http://127.0.0.1:5173", None):
            headers = {"Content-Type": "application/json; charset=utf-8"}
            if origin:
                headers["Origin"] = origin
            response = self.client.post(
                "/api/ai/settings",
                body=json.dumps({"enabled": True}),
                headers=headers,
            )
            self.assertIn("settings", response.json())
            self.assertTrue(response.json()["settings"]["enabled"])

    def test_guard_applies_to_other_state_changing_ai_routes(self):
        for path in ("/api/ai/test", "/api/ai/provider-key", "/api/ai/providers/refresh"):
            response = self.client.post(
                path,
                body=json.dumps({}),
                headers={"Content-Type": "text/plain", "Origin": "http://evil.example"},
            )
            self.assertIn("Unexpected Origin", response.json()["error"], path)
            response = self.client.post(
                path,
                body=json.dumps({}),
                headers={"Content-Type": "text/plain"},
            )
            self.assertIn("application/json", response.json()["error"], path)
            response = self.client.post(
                path,
                body=json.dumps({}),
                headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
            )
            self.assertIn("Unexpected Origin", response.json()["error"], path)


class AiSettingsApiTest(AiApiTestCase):
    def test_settings_round_trip_and_defaults(self):
        initial = self.client.get("/api/ai/settings").json()["settings"]
        self.assertFalse(initial["enabled"])
        self.assertFalse(initial["auto_generate"])
        self.assertEqual(initial["timeout_seconds"], 0)  # infinite timeout default
        self.assertEqual(initial["sharing_level"], 1)

        response = self.client.post(
            "/api/ai/settings",
            json_data={
                "enabled": True,
                "provider_id": "deepseek",
                "model_id": "deepseek-v4-pro",
                "timeout_seconds": 0,
                "max_agent_steps": 10,
                "api_key": "sk-must-never-be-stored",
            },
        )
        saved = response.json()["settings"]
        self.assertTrue(saved["enabled"])
        self.assertEqual(saved["provider_id"], "deepseek")
        self.assertEqual(saved["timeout_seconds"], 0)
        self.assertEqual(saved["max_agent_steps"], 10)
        self.assertNotIn("api_key", saved)
        self.assertNotIn("sk-must-never-be-stored", Path(self.settings_path).read_text("utf-8"))

    def test_invalid_settings_are_rejected(self):
        response = self.client.post("/api/ai/settings", json_data={"timeout_seconds": -5})
        self.assertIn("error", response.json())
        self.assertFalse(Path(self.settings_path).exists())


class AiStatusAndProxyTest(AiApiTestCase):
    def test_status_reports_sidecar_down_without_failing(self):
        with mock.patch.object(
            api.ai_client,
            "health",
            side_effect=ai_client.SidecarUnavailable("AI sidecar is not reachable"),
        ):
            body = self.client.get("/api/ai/status").json()
        self.assertFalse(body["sidecar_reachable"])
        self.assertFalse(body["sidecar_ready"])
        self.assertFalse(body["enabled"])
        self.assertEqual(body["provider_id"], "")
        self.assertIn("not reachable", body["sidecar_error"])

    def test_status_reports_reachable_and_ready(self):
        with mock.patch.object(
            api.ai_client,
            "health",
            return_value={"ok": True, "host": {"ready": True, "error": None}},
        ):
            body = self.client.get("/api/ai/status").json()
        self.assertTrue(body["sidecar_reachable"])
        self.assertTrue(body["sidecar_ready"])

    def test_providers_when_sidecar_down_returns_readable_error(self):
        with mock.patch.object(
            api.ai_client,
            "providers",
            side_effect=ai_client.SidecarUnavailable("AI sidecar is not reachable"),
        ):
            body = self.client.get("/api/ai/providers").json()
        self.assertIn("not reachable", body["error"])
        self.assertFalse(body["sidecar_reachable"])
        self.assertEqual(body["providers"], [])

    def test_providers_proxy_returns_catalog(self):
        catalog = {"providers": [{"id": "p", "models": []}], "totalModels": 0, "refreshedAt": "x"}
        with mock.patch.object(api.ai_client, "providers", return_value=catalog) as mocked:
            body = self.client.get("/api/ai/providers").json()
        self.assertEqual(body["providers"][0]["id"], "p")
        mocked.assert_called_once()

    def test_refresh_proxy_requires_guard_and_calls_client(self):
        with mock.patch.object(
            api.ai_client,
            "refresh_providers",
            return_value={"providers": [], "totalModels": 0, "refreshedAt": "x"},
        ) as mocked:
            response = self.client.post("/api/ai/providers/refresh", json_data={})
        self.assertIn("providers", response.json())
        mocked.assert_called_once()

    def test_test_endpoint_uses_saved_selection_when_body_empty(self):
        self.client.post(
            "/api/ai/settings",
            json_data={"provider_id": "deepseek", "model_id": "deepseek-v4-pro"},
        )
        result = {
            "ok": True,
            "kind": None,
            "message": None,
            "reply": "OK",
            "latencyMs": 12,
            "providerID": "deepseek",
            "modelID": "deepseek-v4-pro",
            "tokens": {"input": 1, "output": 1, "reasoning": 0},
            "costUsd": 0.0,
        }
        with mock.patch.object(api.ai_client, "test_connection", return_value=dict(result)) as mocked:
            body = self.client.post("/api/ai/test", json_data={}).json()
        self.assertTrue(body["ok"])
        self.assertIn("testedAt", body)
        self.assertEqual(mocked.call_args.args[:2], ("deepseek", "deepseek-v4-pro"))

    def test_test_endpoint_without_selection_returns_config_error(self):
        body = self.client.post("/api/ai/test", json_data={}).json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["kind"], "config")

    def test_test_endpoint_sidecar_down_returns_error_body(self):
        with mock.patch.object(
            api.ai_client,
            "test_connection",
            side_effect=ai_client.SidecarUnavailable("AI sidecar is not reachable"),
        ):
            body = self.client.post(
                "/api/ai/test",
                json_data={"provider_id": "deepseek", "model_id": "deepseek-v4-pro"},
            ).json()
        self.assertIn("not reachable", body["error"])
        self.assertFalse(body["sidecar_reachable"])

    def test_provider_key_proxy_never_echoes_key(self):
        secret = "sk-very-secret-key-1234567890"
        saved = {
            "saved": {"providerID": "deepseek", "integrationID": "deepseek", "label": "Process Mining AI", "last4": "7890"},
            "catalog": {"providers": [], "totalModels": 0, "refreshedAt": "x"},
        }
        with mock.patch.object(api.ai_client, "save_provider_key", return_value=saved) as mocked:
            response = self.client.post(
                "/api/ai/provider-key",
                json_data={"provider_id": "deepseek", "api_key": secret},
            )
        self.assertNotIn(secret, response.text)
        self.assertEqual(response.json()["saved"]["last4"], "7890")
        self.assertEqual(mocked.call_args.args[:2], ("deepseek", secret))

    def test_provider_key_requires_values(self):
        body = self.client.post(
            "/api/ai/provider-key",
            json_data={"provider_id": "deepseek", "api_key": "   "},
        ).json()
        self.assertIn("error", body)


if __name__ == "__main__":
    unittest.main()
