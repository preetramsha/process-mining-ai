"""Non-secret AI assistant settings persisted in a local JSON file.

Settings live at ``<repo>/ai-settings.json`` by default; override the path
with the ``AI_SETTINGS_PATH`` environment variable (evaluated at call time) or
an explicit ``path`` argument. Only the known settings keys are ever read,
validated, returned or written -- secrets such as API keys, tokens, passwords
and credentials are ignored even if present in a patch or in the file.

Reads are defensive: a missing, corrupt or non-object file yields defaults,
and an individually invalid stored field falls back to that field's default
instead of raising. Saves are strict: invalid known values raise a readable
``ValueError`` and nothing is written. Writes are atomic (temp file in the
same directory, flush, fsync, ``os.replace``) and serialized by a module lock.
"""

import json
import os
import tempfile
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILENAME = "ai-settings.json"
SETTINGS_PATH_ENV = "AI_SETTINGS_PATH"

MAX_TEXT_LENGTH = 200
MAX_COLUMNS = 100
MAX_TIMEOUT_SECONDS = 604800

_DEFAULTS = {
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

KNOWN_KEYS = tuple(_DEFAULTS)
BOOL_FIELDS = ("enabled", "auto_generate", "debug_logging")
STRING_FIELDS = ("provider_id", "model_id")
COLUMN_FIELDS = ("category_columns", "sample_columns")
INT_RANGES = {
    "timeout_seconds": (0, MAX_TIMEOUT_SECONDS),
    "max_agent_steps": (1, 50),
    "sharing_level": (1, 3),
    "sample_rows": (1, 50),
}

_LOCK = threading.RLock()


def default_settings() -> dict:
    """Return a fresh copy of the default non-secret AI settings."""
    return {key: (list(value) if isinstance(value, list) else value)
            for key, value in _DEFAULTS.items()}


def settings_path() -> Path:
    """Return the active settings path, honoring ``AI_SETTINGS_PATH`` now."""
    raw = os.environ.get(SETTINGS_PATH_ENV, "").strip()
    if raw:
        return Path(raw).expanduser()
    return REPO_ROOT / DEFAULT_FILENAME


def _resolve_path(path) -> Path:
    if path is None:
        return settings_path()
    return Path(path).expanduser()


def _validate_bool(field: str, value) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field}: expected true or false")
    return value


def _validate_text(field: str, value) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected a string")
    cleaned = value.strip()
    if len(cleaned) > MAX_TEXT_LENGTH:
        raise ValueError(f"{field}: must be at most {MAX_TEXT_LENGTH} characters")
    return cleaned


def _validate_int(field: str, value, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field}: expected an integer")
    if not minimum <= value <= maximum:
        suffix = " (0 means no timeout)" if field == "timeout_seconds" else ""
        raise ValueError(f"{field}: must be between {minimum} and {maximum}{suffix}")
    return value


def _validate_columns(field: str, value) -> list:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{field}: expected a list of column names")
    cleaned = []
    seen = set()
    for index, entry in enumerate(value):
        if not isinstance(entry, str):
            raise ValueError(f"{field}[{index}]: expected a non-empty string")
        name = entry.strip()
        if not name:
            raise ValueError(f"{field}[{index}]: column name must not be empty")
        if len(name) > MAX_TEXT_LENGTH:
            raise ValueError(
                f"{field}[{index}]: column name must be at most {MAX_TEXT_LENGTH} characters"
            )
        if name not in seen:
            seen.add(name)
            cleaned.append(name)
    if len(cleaned) > MAX_COLUMNS:
        raise ValueError(f"{field}: must contain at most {MAX_COLUMNS} entries")
    return cleaned


def _validate_field(field: str, value):
    if field in BOOL_FIELDS:
        return _validate_bool(field, value)
    if field in STRING_FIELDS:
        return _validate_text(field, value)
    if field in COLUMN_FIELDS:
        return _validate_columns(field, value)
    if field in INT_RANGES:
        minimum, maximum = INT_RANGES[field]
        return _validate_int(field, value, minimum, maximum)
    raise ValueError(f"{field}: unknown setting")


def _read_file(path: Path) -> dict:
    """Load known, valid settings from ``path``; never raise on bad data."""
    settings = default_settings()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return settings
    try:
        raw = json.loads(text)
    except ValueError:
        return settings
    if not isinstance(raw, dict):
        return settings
    for key in KNOWN_KEYS:
        if key not in raw:
            continue
        try:
            settings[key] = _validate_field(key, raw[key])
        except ValueError:
            # Invalid stored value: keep this field's default.
            continue
    return settings


def load_settings(path=None) -> dict:
    """Return validated settings from disk, falling back per field to defaults."""
    with _LOCK:
        return _read_file(_resolve_path(path))


def _best_effort_chmod(path: Path, mode: int = 0o600) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _atomic_write(path: Path, data: dict) -> None:
    """Write JSON atomically to ``path``, cleaning up the temp file on error."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _best_effort_chmod(tmp_path)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    _best_effort_chmod(path)


def save_settings(patch: dict, path=None) -> dict:
    """Validate known ``patch`` keys, merge over stored settings, write atomically.

    Unknown keys (including secret-like keys such as ``api_key``) are ignored
    and never persisted. Invalid known values raise ``ValueError`` before any
    file is touched.
    """
    if not isinstance(patch, dict):
        raise ValueError("settings patch must be a JSON object")
    with _LOCK:
        target = _resolve_path(path)
        updated = _read_file(target)
        for key in KNOWN_KEYS:
            if key in patch:
                updated[key] = _validate_field(key, patch[key])
        ordered = {key: updated[key] for key in KNOWN_KEYS}
        _atomic_write(target, ordered)
        return {key: (list(value) if isinstance(value, list) else value)
                for key, value in ordered.items()}
