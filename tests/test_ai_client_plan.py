"""Tests for plan/status/cancel client helpers against the fake sidecar."""

import os
import unittest
import urllib.parse
from unittest import mock

from ai import client as ai_client
from tests.fake_sidecar import FakeSidecar


class ClientPlanHelpersTest(unittest.TestCase):
    def test_plan_status_and_cancel_round_trip(self):
        seen = []

        def handler(call):
            seen.append(call)
            path = urllib.parse.urlsplit(call.path)
            if call.method == "POST" and path.path == "/plan":
                return 200, {"ok": True, "text": "{}", "trace": [], "tokens": {}}
            if call.method == "GET" and path.path == "/plan/status":
                query = urllib.parse.parse_qs(path.query)
                return 200, {
                    "active": True,
                    "request_id": query.get("request_id", [""])[0],
                    "step": "Comparing variants…",
                    "trace": [{"tool": "compare_variants", "label": "Comparing variants…",
                               "status": "completed", "detail": ""}],
                    "tool_calls": 1,
                }
            if call.method == "POST" and path.path == "/cancel":
                return 200, {"ok": True, "cancelled": True,
                             "request_id": (call.body or {}).get("request_id")}
            return 404, {"error": "Not found"}

        token = "token-plan-helpers"
        with FakeSidecar(token=token, handler=handler) as sidecar:
            with mock.patch.dict(os.environ, {
                "AI_SIDECAR_URL": sidecar.base_url,
                "AI_SIDECAR_TOKEN": token,
            }):
                result = ai_client.plan_request({
                    "request_id": "req-1",
                    "provider_id": "p",
                    "model_id": "m",
                    "text": "hello",
                    "timeout_ms": None,
                })
                self.assertTrue(result["ok"])
                status = ai_client.plan_status("req-1")
                self.assertEqual(status["step"], "Comparing variants…")
                self.assertEqual(status["trace"][0]["tool"], "compare_variants")
                cancelled = ai_client.cancel_plan("req-1")
                self.assertTrue(cancelled["cancelled"])
        self.assertEqual([c.method for c in seen], ["POST", "GET", "POST"])
        for call in seen:
            self.assertEqual(call.headers.get("authorization"), f"Bearer {token}")
        self.assertEqual(seen[0].body["request_id"], "req-1")
        self.assertIn("request_id=req-1", seen[1].path)
        self.assertEqual(seen[2].body, {"request_id": "req-1"})

    def test_plan_request_validates_body_and_ids(self):
        with self.assertRaises(ValueError):
            ai_client.plan_request(["not", "an", "object"])
        with self.assertRaises(ValueError):
            ai_client.cancel_plan("  ")
        with self.assertRaises(ValueError):
            ai_client.plan_status("")

    def test_plan_failure_result_with_error_field_is_returned_not_raised(self):
        def handler(call):
            if call.method == "POST" and call.path == "/plan":
                return 200, {
                    "ok": False, "cancelled": False, "timed_out": True,
                    "kind": "timeout", "error": "Request timed out",
                    "text": "", "trace": [],
                }
            return 404, {"error": "Not found"}

        with FakeSidecar(token="tok", handler=handler) as sidecar:
            with mock.patch.dict(os.environ, {
                "AI_SIDECAR_URL": sidecar.base_url,
                "AI_SIDECAR_TOKEN": "tok",
            }):
                result = ai_client.plan_request({
                    "request_id": "r", "provider_id": "p", "model_id": "m", "text": "x",
                })
        self.assertFalse(result["ok"])
        self.assertTrue(result["timed_out"])
        self.assertEqual(result["error"], "Request timed out")

    def test_other_endpoints_still_raise_on_error_payload(self):
        def handler(call):
            return 200, {"error": "unexpected failure"}

        with FakeSidecar(token="tok", handler=handler) as sidecar:
            with mock.patch.dict(os.environ, {
                "AI_SIDECAR_URL": sidecar.base_url,
                "AI_SIDECAR_TOKEN": "tok",
            }):
                with self.assertRaises(ai_client.SidecarError):
                    ai_client.health()


if __name__ == "__main__":
    unittest.main()
