"""Synchronous HTTP client and shared-token handling for the local AI sidecar.

Every request carries ``Authorization: Bearer <token>`` and
``Accept: application/json`` (POST requests also send a JSON body and
``Content-Type: application/json``). The token comes from
``AI_SIDECAR_TOKEN`` when set and non-empty; otherwise it is read from the
``AI_TOKEN_FILE`` path (default ``<repo>/data/ai/token``) and generated on
first use with an exclusive-create token file.

Failures raise ``SidecarError`` (with ``.status`` set when an HTTP status is
known) or its subclass ``SidecarUnavailable`` (``.status is None``) when the
sidecar cannot be reached. Prompts, API keys and tokens are never logged and
never included in exception messages.
"""

import http.client
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SIDECAR_URL = "http://127.0.0.1:8091"
DEFAULT_TOKEN_FILE = REPO_ROOT / "data" / "ai" / "token"
SIDECAR_URL_ENV = "AI_SIDECAR_URL"
SIDECAR_TOKEN_ENV = "AI_SIDECAR_TOKEN"
TOKEN_FILE_ENV = "AI_TOKEN_FILE"

UNAVAILABLE_MESSAGE = (
    "AI sidecar is not reachable. Start it with: cd ai-service && bun run server.js "
    "(or run uv run python scripts/dev.py)."
)

_TOKEN_RETRY_ATTEMPTS = 20
_TOKEN_RETRY_DELAY = 0.025
_SECRET_BODY_FIELDS = frozenset({
    "api_key", "key", "token", "secret", "password",
    "credentials", "authorization", "headers",
})


class SidecarError(Exception):
    """A readable failure reported by (or while parsing) the AI sidecar."""

    def __init__(self, message: str, status: int | None = None, *, kind: str = "error") -> None:
        super().__init__(message)
        self.status = status
        self.kind = kind


class SidecarUnavailable(SidecarError):
    """The AI sidecar could not be reached (connection, DNS or timeout)."""

    def __init__(self, message: str = UNAVAILABLE_MESSAGE, *, kind: str = "unavailable") -> None:
        super().__init__(message, status=None, kind=kind)


def sidecar_url() -> str:
    """Return the sidecar base URL from ``AI_SIDECAR_URL`` or the default."""
    raw = os.environ.get(SIDECAR_URL_ENV, "").strip()
    return (raw or DEFAULT_SIDECAR_URL).rstrip("/")


def token_file_path() -> Path:
    """Return the token file path from ``AI_TOKEN_FILE`` or the default."""
    raw = os.environ.get(TOKEN_FILE_ENV, "").strip()
    if raw:
        return Path(raw).expanduser()
    return DEFAULT_TOKEN_FILE


def _best_effort_chmod(path: Path, mode: int = 0o600) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _read_token_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError:
        raise SidecarError(f"AI sidecar token file is not valid UTF-8: {path}") from None
    except OSError as exc:
        detail = exc.strerror or "I/O error"
        raise SidecarError(
            f"AI sidecar token file could not be read at {path}: {detail}"
        ) from None


def _create_token_file(path: Path, token: str) -> bool:
    """Exclusively create ``path`` with ``token``; False if it already exists."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        detail = exc.strerror or "I/O error"
        raise SidecarError(
            f"AI sidecar token directory could not be created at {path.parent}: {detail}"
        ) from None
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        return False
    except OSError as exc:
        detail = exc.strerror or "I/O error"
        raise SidecarError(
            f"AI sidecar token file could not be created at {path}: {detail}"
        ) from None

    try:
        payload = token.encode("ascii")
        written = 0
        while written < len(payload):
            written += os.write(fd, payload[written:])
        try:
            os.fsync(fd)
        except OSError:
            pass
    except OSError as exc:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        detail = exc.strerror or "I/O error"
        raise SidecarError(
            f"AI sidecar token file could not be written at {path}: {detail}"
        ) from None
    try:
        os.close(fd)
    except OSError:
        pass
    _best_effort_chmod(path, 0o600)
    return True


def get_sidecar_token(create: bool = True) -> str:
    """Return the shared sidecar token, generating the token file if needed.

    ``AI_SIDECAR_TOKEN`` wins when set and non-empty. Otherwise the token file
    is read; if missing or empty and ``create`` is true, parent directories are
    created and a random 32-byte hex token is written with exclusive create.
    If another process wins the create race, its token is read with brief
    retries while the winner finishes writing. With ``create=False`` a missing
    or empty token file yields ``""`` without creating anything.
    """
    env_token = os.environ.get(SIDECAR_TOKEN_ENV, "").strip()
    if env_token:
        return env_token

    path = token_file_path()
    existing = _read_token_file(path)
    if existing:
        _best_effort_chmod(path)
        return existing
    if not create:
        return ""

    token = secrets.token_hex(32)
    if _create_token_file(path, token):
        return token

    for attempt in range(_TOKEN_RETRY_ATTEMPTS):
        existing = _read_token_file(path)
        if existing:
            _best_effort_chmod(path)
            return existing
        if attempt + 1 < _TOKEN_RETRY_ATTEMPTS:
            time.sleep(_TOKEN_RETRY_DELAY)
    raise SidecarError(f"AI sidecar token file exists but is empty: {path}")


def _collect_secrets(token, body) -> list:
    found = []
    if isinstance(token, str) and token:
        found.append(token)
    if isinstance(body, dict):
        for key, value in body.items():
            if key in _SECRET_BODY_FIELDS and isinstance(value, str) and value:
                found.append(value)
    unique = set(found)
    return sorted(unique, key=len, reverse=True)


def _redact(text: str, secrets_list: list) -> str:
    for secret in secrets_list:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def _extract_error(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if isinstance(error, str) and error.strip():
            return error.strip()
        if error not in (None, ""):
            return str(error).strip()
        for key in ("message", "detail"):
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""
    return " ".join(text.split())[:300]


def _build_url(path: str) -> str:
    if not path.startswith("/"):
        path = "/" + path
    return sidecar_url() + path


def sidecar_request(
    method: str,
    path: str,
    body=None,
    timeout=10.0,
    token=None,
    allow_error_payload: bool = False,
) -> dict:
    """Send one JSON request to the sidecar and return the parsed dict.

    Raises ``SidecarError`` for HTTP errors, error payloads (unless
    ``allow_error_payload`` is true, for endpoints such as ``/plan`` whose
    normal result shape includes an ``error`` field), malformed JSON or
    unexpected response shapes, and ``SidecarUnavailable`` when the sidecar
    cannot be reached. ``body`` is sent as JSON for POST/PUT/PATCH requests.
    """
    verb = str(method).upper()
    url = _build_url(path)
    if token is None:
        token = get_sidecar_token(create=True)
    request_token = token if isinstance(token, str) else str(token)
    if (
        not request_token
        or not request_token.isascii()
        or any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in request_token)
    ):
        raise SidecarError("AI sidecar token is empty or contains invalid characters.")

    secrets_list = _collect_secrets(request_token, body)
    headers = {
        "Authorization": f"Bearer {request_token}",
        "Accept": "application/json",
    }
    data = None
    if body is not None or verb in {"POST", "PUT", "PATCH"}:
        payload = {} if body is None else body
        try:
            data = json.dumps(payload).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"AI sidecar request body is not JSON serializable: {exc}") from None
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(url, data=data, headers=headers, method=verb)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if status is None:
                status = response.getcode()
            raw = response.read()
    except urllib.error.HTTPError as exc:
        code = exc.code
        raw = b""
        try:
            raw = exc.read(65536)
        except Exception:
            raw = b""
        finally:
            try:
                exc.close()
            except Exception:
                pass
        detail = _extract_error(raw) or f"HTTP {code}"
        raise SidecarError(
            f"AI sidecar error: {_redact(detail, secrets_list)}",
            status=code,
            kind="http",
        ) from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError,
            http.client.HTTPException):
        raise SidecarUnavailable(UNAVAILABLE_MESSAGE) from None

    if not isinstance(status, int) or not 200 <= status < 300:
        detail = _extract_error(raw) or (
            f"HTTP {status}" if status is not None else "unexpected response"
        )
        raise SidecarError(
            f"AI sidecar error: {_redact(detail, secrets_list)}",
            status=status if isinstance(status, int) else None,
            kind="http",
        )

    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise SidecarError(
            "AI sidecar returned an invalid JSON response.",
            status=status,
            kind="invalid_response",
        ) from None
    if not isinstance(parsed, dict):
        raise SidecarError(
            "AI sidecar returned an unexpected response (expected a JSON object).",
            status=status,
            kind="invalid_response",
        )
    if (
        "error" in parsed
        and parsed["error"] not in (None, "")
        and not allow_error_payload
    ):
        error = parsed["error"]
        detail = error.strip() if isinstance(error, str) else str(error).strip()
        raise SidecarError(
            f"AI sidecar error: {_redact(detail, secrets_list)}",
            status=status,
            kind="sidecar",
        )
    return parsed


def health(timeout: float = 3.0) -> dict:
    """Check that the sidecar is up and return its health payload."""
    return sidecar_request("GET", "/health", timeout=timeout)


def providers(refresh: bool = False, timeout: float = 60.0) -> dict:
    """Fetch the provider/model catalog, optionally forcing a refresh."""
    path = "/providers?refresh=1" if refresh else "/providers"
    return sidecar_request("GET", path, timeout=timeout)


def refresh_providers(timeout: float = 60.0) -> dict:
    """Ask the sidecar to refresh its provider/model catalog."""
    return sidecar_request("POST", "/providers/refresh", body={}, timeout=timeout)


def _require_text(field: str, value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def save_provider_key(provider_id: str, api_key: str, timeout: float = 30.0) -> dict:
    """Send an API key to the sidecar; the key is never logged or echoed."""
    provider = _require_text("provider_id", provider_id)
    key = _require_text("api_key", api_key)
    return sidecar_request(
        "POST",
        "/providers/key",
        body={"provider_id": provider, "api_key": key},
        timeout=timeout,
    )


def test_connection(provider_id: str, model_id: str, timeout: float = 90.0) -> dict:
    """Ask the sidecar to test connectivity for a provider/model pair."""
    provider = _require_text("provider_id", provider_id)
    model = _require_text("model_id", model_id)
    return sidecar_request(
        "POST",
        "/test",
        body={"provider_id": provider, "model_id": model},
        timeout=timeout,
    )


def plan_request(body: dict, timeout=None) -> dict:
    """Run a plan/ask request on the sidecar.

    ``timeout=None`` uses the socket's blocking (no timeout) mode, matching
    the default infinite agent timeout. Cancellation goes through
    :func:`cancel_plan` with the same ``request_id``.
    """
    if not isinstance(body, dict):
        raise ValueError("plan request body must be a JSON object")
    return sidecar_request(
        "POST",
        "/plan",
        body=body,
        timeout=timeout,
        allow_error_payload=True,
    )


def plan_status(request_id: str, timeout: float = 5.0) -> dict:
    """Read live step/trace information for an active sidecar request."""
    rid = _require_text("request_id", request_id)
    query = urllib.parse.urlencode({"request_id": rid})
    return sidecar_request("GET", f"/plan/status?{query}", timeout=timeout)


def cancel_plan(request_id: str, timeout: float = 10.0) -> dict:
    """Ask the sidecar to cancel an active plan/ask request."""
    rid = _require_text("request_id", request_id)
    return sidecar_request("POST", "/cancel", body={"request_id": rid}, timeout=timeout)
