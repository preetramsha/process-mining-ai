"""Contract tests for the AI sidecar client and token handling.

Run: uv run python -m unittest tests.test_ai_client -v
     uv run python -m unittest discover -s tests -v

All "network" traffic stays on localhost: either FakeSidecar (a threaded
127.0.0.1:0 server) or a closed local port for the unavailable cases.
"""

import os
import socket
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ai import client as ai_client

try:
    from tests.fake_sidecar import FakeSidecar
except ImportError:  # running discovery with tests/ as top-level directory
    from fake_sidecar import FakeSidecar


class ClientTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.token_file = self.tmp_path / "data" / "ai" / "token"
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        for key in ("AI_SIDECAR_URL", "AI_SIDECAR_TOKEN", "AI_TOKEN_FILE"):
            os.environ.pop(key, None)
        os.environ["AI_TOKEN_FILE"] = str(self.token_file)

    def start_fake(self, *, token=None, handler=None):
        fake = FakeSidecar(token=token, handler=handler)
        fake.start()
        self.addCleanup(fake.stop)
        os.environ["AI_SIDECAR_URL"] = fake.base_url
        return fake


class TokenHandlingTest(ClientTestCase):
    def test_token_file_created_once_reused_and_chmod(self):
        self.assertEqual(ai_client.token_file_path(), self.token_file)
        token1 = ai_client.get_sidecar_token()
        self.assertRegex(token1, r"^[0-9a-f]{64}$")
        self.assertEqual(int(token1, 16).to_bytes(32, "big").hex(), token1)
        self.assertTrue(self.token_file.exists())
        self.assertEqual(self.token_file.read_text("utf-8").strip(), token1)

        token2 = ai_client.get_sidecar_token()
        self.assertEqual(token2, token1)
        self.assertEqual(self.token_file.read_text("utf-8").strip(), token1)
        if os.name == "posix":
            mode = stat.S_IMODE(self.token_file.stat().st_mode)
            self.assertEqual(mode, 0o600)

    def test_get_token_create_false_does_not_create_file(self):
        self.assertEqual(ai_client.get_sidecar_token(create=False), "")
        self.assertFalse(self.token_file.exists())
        self.assertFalse(self.token_file.parent.exists())

    def test_env_token_takes_precedence_and_needs_no_file(self):
        os.environ["AI_SIDECAR_TOKEN"] = "env-token-value"
        self.assertEqual(ai_client.get_sidecar_token(), "env-token-value")
        self.assertFalse(self.token_file.exists())
        self.assertFalse(self.token_file.parent.exists())

        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text("file-token-value", encoding="utf-8")
        self.assertEqual(ai_client.get_sidecar_token(), "env-token-value")

    def test_existing_token_file_is_read_and_trimmed(self):
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text("  file-token-123  \n", encoding="utf-8")
        self.assertEqual(ai_client.get_sidecar_token(), "file-token-123")
        self.assertEqual(
            ai_client.get_sidecar_token(create=False), "file-token-123"
        )
        self.assertEqual(self.token_file.read_text("utf-8"), "  file-token-123  \n")

    def test_sidecar_url_and_token_file_path_env_helpers(self):
        self.assertEqual(ai_client.sidecar_url(), "http://127.0.0.1:8091")
        os.environ["AI_SIDECAR_URL"] = "http://127.0.0.1:9999/"
        self.assertEqual(ai_client.sidecar_url(), "http://127.0.0.1:9999")
        os.environ["AI_SIDECAR_URL"] = "   "
        self.assertEqual(ai_client.sidecar_url(), "http://127.0.0.1:8091")

        repo_root = Path(ai_client.__file__).resolve().parent.parent
        self.assertEqual(
            ai_client.token_file_path(),
            self.token_file,
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AI_TOKEN_FILE", None)
            self.assertEqual(
                ai_client.token_file_path(),
                repo_root / "data" / "ai" / "token",
            )

    def test_concurrent_token_creation_yields_single_shared_token(self):
        workers = 8
        barrier = threading.Barrier(workers)
        tokens = []
        errors = []
        lock = threading.Lock()

        def worker():
            try:
                barrier.wait(timeout=5)
                value = ai_client.get_sidecar_token()
                with lock:
                    tokens.append(value)
            except Exception as exc:  # pragma: no cover - surfaced below
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(len(tokens), workers)
        self.assertEqual(len(set(tokens)), 1)
        self.assertEqual(self.token_file.read_text("utf-8").strip(), tokens[0])


class FakeSidecarIntegrationTest(ClientTestCase):
    def test_health_sends_auth_and_accept_headers(self):
        token = "health-token-123"
        os.environ["AI_SIDECAR_TOKEN"] = token
        fake = self.start_fake(token=token)

        result = ai_client.health()
        self.assertEqual(result, {"status": "ok"})
        self.assertEqual(len(fake.requests), 1)
        req = fake.requests[0]
        self.assertEqual(req.method, "GET")
        self.assertEqual(req.path, "/health")
        self.assertEqual(req.headers.get("authorization"), f"Bearer {token}")
        self.assertEqual(req.headers.get("accept"), "application/json")
        self.assertIsNone(req.body)
        self.assertNotIn("content-type", req.headers)

    def test_client_reads_token_from_generated_token_file(self):
        token = ai_client.get_sidecar_token()
        self.assertNotIn("AI_SIDECAR_TOKEN", os.environ)
        fake = self.start_fake(token=token)

        self.assertEqual(ai_client.health(), {"status": "ok"})
        req = fake.requests[0]
        self.assertEqual(req.headers.get("authorization"), f"Bearer {token}")

    def test_explicit_token_argument_overrides_env_token(self):
        os.environ["AI_SIDECAR_TOKEN"] = "env-token"
        fake = self.start_fake(token="explicit-token")
        self.assertEqual(
            ai_client.sidecar_request("GET", "/health", token="explicit-token"),
            {"status": "ok"},
        )
        req = fake.requests[0]
        self.assertEqual(req.headers.get("authorization"), "Bearer explicit-token")
        self.assertNotIn("env-token", req.headers.get("authorization"))

    def test_providers_and_refresh_query(self):
        token = "providers-token"
        os.environ["AI_SIDECAR_TOKEN"] = token
        fake = self.start_fake(token=token)

        self.assertEqual(ai_client.providers(), {"providers": []})
        self.assertEqual(ai_client.providers(refresh=True), {"providers": []})
        self.assertEqual(ai_client.providers(refresh=False), {"providers": []})
        self.assertEqual(
            [req.path for req in fake.requests],
            ["/providers", "/providers?refresh=1", "/providers"],
        )
        for req in fake.requests:
            self.assertEqual(req.method, "GET")
            self.assertIsNone(req.body)
            self.assertEqual(req.headers.get("authorization"), f"Bearer {token}")
            self.assertEqual(req.headers.get("accept"), "application/json")

    def test_refresh_providers_posts_empty_json_object(self):
        token = "refresh-token"
        os.environ["AI_SIDECAR_TOKEN"] = token
        fake = self.start_fake(token=token)

        result = ai_client.refresh_providers()
        self.assertEqual(result, {"providers": []})
        req = fake.requests[0]
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.path, "/providers/refresh")
        self.assertEqual(req.body, {})
        self.assertEqual(req.headers.get("content-type"), "application/json")
        self.assertEqual(req.headers.get("authorization"), f"Bearer {token}")
        self.assertEqual(req.headers.get("accept"), "application/json")

    def test_save_provider_key_posts_exact_json_body(self):
        token = "key-token"
        os.environ["AI_SIDECAR_TOKEN"] = token
        fake = self.start_fake(token=token)

        result = ai_client.save_provider_key("openai", "sk-test-key-123")
        self.assertEqual(result, {"ok": True})
        req = fake.requests[0]
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.path, "/providers/key")
        self.assertEqual(
            req.body,
            {"provider_id": "openai", "api_key": "sk-test-key-123"},
        )
        self.assertEqual(set(req.body), {"provider_id", "api_key"})
        self.assertEqual(req.headers.get("content-type"), "application/json")
        self.assertEqual(req.headers.get("authorization"), f"Bearer {token}")
        self.assertEqual(req.headers.get("accept"), "application/json")

    def test_test_connection_posts_exact_json_body(self):
        token = "test-token"
        os.environ["AI_SIDECAR_TOKEN"] = token
        fake = self.start_fake(token=token)

        result = ai_client.test_connection("openai", "gpt-4o")
        self.assertEqual(result, {"ok": True})
        req = fake.requests[0]
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.path, "/test")
        self.assertEqual(req.body, {"provider_id": "openai", "model_id": "gpt-4o"})
        self.assertEqual(req.headers.get("content-type"), "application/json")
        self.assertEqual(req.headers.get("authorization"), f"Bearer {token}")
        self.assertEqual(req.headers.get("accept"), "application/json")

    def test_fake_sidecar_records_requests_and_handles_unknown_route(self):
        fake = self.start_fake()
        with self.assertRaises(ai_client.SidecarError) as ctx:
            ai_client.sidecar_request("POST", "/nope", body={"x": 1})
        self.assertEqual(ctx.exception.status, 404)
        self.assertIn("Not found", str(ctx.exception))
        self.assertEqual(fake.requests[0].path, "/nope")
        self.assertEqual(fake.requests[0].body, {"x": 1})


class SidecarErrorTest(ClientTestCase):
    def test_http_error_statuses_raise_sidecar_error_with_status_and_message(self):
        token = "error-token-secret"
        os.environ["AI_SIDECAR_TOKEN"] = token
        cases = [
            (400, "Missing provider"),
            (401, "Unauthorized"),
            (500, "Sidecar exploded"),
        ]
        for code, message in cases:
            with self.subTest(code=code):
                fake = self.start_fake(
                    token=token,
                    handler=lambda call, c=code, m=message: (c, {"error": m}),
                )
                with self.assertRaises(ai_client.SidecarError) as ctx:
                    ai_client.health()
                exc = ctx.exception
                self.assertNotIsInstance(exc, ai_client.SidecarUnavailable)
                self.assertEqual(exc.status, code)
                self.assertEqual(str(exc), f"AI sidecar error: {message}")
                self.assertNotIn(token, str(exc))
                self.assertEqual(len(fake.requests), 1)

    def test_auth_mismatch_is_401_and_never_leaks_either_token(self):
        os.environ["AI_SIDECAR_TOKEN"] = "wrong-token-abc"
        fake = self.start_fake(token="right-token-xyz")
        with self.assertRaises(ai_client.SidecarError) as ctx:
            ai_client.health()
        exc = ctx.exception
        self.assertEqual(exc.status, 401)
        self.assertIn("Unauthorized", str(exc))
        self.assertNotIn("wrong-token-abc", str(exc))
        self.assertNotIn("right-token-xyz", str(exc))
        self.assertEqual(
            fake.requests[0].headers.get("authorization"), "Bearer wrong-token-abc"
        )

    def test_error_object_in_success_response_raises_sidecar_error(self):
        token = "payload-token-secret"
        os.environ["AI_SIDECAR_TOKEN"] = token
        self.start_fake(
            token=token,
            handler=lambda call: (200, {"error": "Provider is not configured"}),
        )
        with self.assertRaises(ai_client.SidecarError) as ctx:
            ai_client.health()
        self.assertEqual(ctx.exception.status, 200)
        self.assertEqual(
            str(ctx.exception), "AI sidecar error: Provider is not configured"
        )
        self.assertNotIn(token, str(ctx.exception))

    def test_invalid_json_and_non_object_success_responses(self):
        token = "json-token-secret"
        os.environ["AI_SIDECAR_TOKEN"] = token
        cases = [
            (b"{not valid json", "invalid JSON"),
            (b"", "invalid JSON"),
            ("plain text", "invalid JSON"),
            ([1, 2, 3], "JSON object"),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload):
                self.start_fake(
                    token=token,
                    handler=lambda call, p=payload: (200, p),
                )
                with self.assertRaises(ai_client.SidecarError) as ctx:
                    ai_client.health()
                exc = ctx.exception
                self.assertEqual(exc.status, 200)
                self.assertIn(expected, str(exc))
                self.assertNotIn(token, str(exc))

    def test_non_json_error_body_is_readable_and_redacted(self):
        token = "badgateway-token-secret"
        os.environ["AI_SIDECAR_TOKEN"] = token
        self.start_fake(
            token=token,
            handler=lambda call: (502, b"Bad Gateway"),
        )
        with self.assertRaises(ai_client.SidecarError) as ctx:
            ai_client.health()
        exc = ctx.exception
        self.assertEqual(exc.status, 502)
        self.assertIn("Bad Gateway", str(exc))
        self.assertNotIn(token, str(exc))


class AvailabilityTest(ClientTestCase):
    @staticmethod
    def _closed_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def test_closed_port_raises_unavailable_without_leaking_token(self):
        port = self._closed_port()
        token = "unavailable-token-secret"
        api_key = "sk-unavailable-secret"
        os.environ["AI_SIDECAR_URL"] = f"http://127.0.0.1:{port}"
        os.environ["AI_SIDECAR_TOKEN"] = token
        calls = [
            ("health", lambda: ai_client.health(timeout=0.5)),
            ("providers", lambda: ai_client.providers(timeout=0.5)),
            ("refresh", lambda: ai_client.refresh_providers(timeout=0.5)),
            ("test", lambda: ai_client.test_connection("p", "m", timeout=0.5)),
            ("save_key", lambda: ai_client.save_provider_key("p", api_key, timeout=0.5)),
        ]
        for name, call in calls:
            with self.subTest(name=name):
                with self.assertRaises(ai_client.SidecarUnavailable) as ctx:
                    call()
                exc = ctx.exception
                self.assertIsInstance(exc, ai_client.SidecarError)
                self.assertIsNone(exc.status)
                message = str(exc)
                self.assertIn("AI sidecar is not reachable", message)
                self.assertIn("ai-service", message)
                self.assertIn("scripts/dev.py", message)
                self.assertNotIn(token, message)
                self.assertNotIn(api_key, message)

    def test_timeout_raises_unavailable_without_leaking_token(self):
        token = "timeout-token-secret"
        os.environ["AI_SIDECAR_TOKEN"] = token

        def slow_handler(call):
            time.sleep(0.3)
            return 200, {"status": "ok"}

        self.start_fake(token=token, handler=slow_handler)
        with self.assertRaises(ai_client.SidecarUnavailable) as ctx:
            ai_client.health(timeout=0.05)
        exc = ctx.exception
        self.assertIsNone(exc.status)
        self.assertIn("not reachable", str(exc))
        self.assertNotIn(token, str(exc))


class KeySafetyTest(ClientTestCase):
    def test_save_provider_key_rejects_blank_values_without_requests(self):
        token = "validation-token"
        os.environ["AI_SIDECAR_TOKEN"] = token
        fake = self.start_fake(token=token)
        cases = [
            ("", "sk-must-not-leak"),
            ("   ", "sk-must-not-leak"),
            (None, "sk-must-not-leak"),
            (123, "sk-must-not-leak"),
            ("openai", ""),
            ("openai", "   "),
            ("openai", None),
            ("openai", 456),
            ("openai", ["sk"]),
            ("", ""),
        ]
        for provider_id, api_key in cases:
            with self.subTest(provider_id=provider_id, api_key=api_key):
                with self.assertRaises(ValueError) as ctx:
                    ai_client.save_provider_key(provider_id, api_key)
                self.assertNotIn("sk-must-not-leak", str(ctx.exception))
                self.assertIn("provider_id" if not provider_id or not isinstance(provider_id, str) or not provider_id.strip() else "api_key",
                              str(ctx.exception))
        self.assertEqual(fake.requests, [])

    def test_test_connection_rejects_blank_values_without_requests(self):
        token = "validation-token"
        os.environ["AI_SIDECAR_TOKEN"] = token
        fake = self.start_fake(token=token)
        for provider_id, model_id in [("", "gpt"), ("  ", "gpt"), ("openai", ""),
                                      ("openai", "  "), (None, None)]:
            with self.subTest(provider_id=provider_id, model_id=model_id):
                with self.assertRaises(ValueError):
                    ai_client.test_connection(provider_id, model_id)
        self.assertEqual(fake.requests, [])

    def test_sidecar_error_never_echoes_api_key_or_token(self):
        token = "echo-token-secret-999"
        api_key = "sk-echo-secret-888"
        os.environ["AI_SIDECAR_TOKEN"] = token

        def echo_handler(call):
            return 500, {
                "error": "bad key {} with {}".format(
                    call.body.get("api_key"), call.headers.get("authorization")
                )
            }

        self.start_fake(token=token, handler=echo_handler)
        with self.assertRaises(ai_client.SidecarError) as ctx:
            ai_client.save_provider_key("openai", api_key)
        exc = ctx.exception
        message = str(exc)
        self.assertEqual(exc.status, 500)
        self.assertIn("AI sidecar error:", message)
        self.assertNotIn(api_key, message)
        self.assertNotIn(token, message)
        self.assertIn("[redacted]", message)


if __name__ == "__main__":
    unittest.main()
