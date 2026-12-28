"""Versioned prompt files for the local AI analyst."""

from __future__ import annotations

import re
from pathlib import Path

PROMPT_VERSION = "v1"
PLAN_PROMPT_VERSION = "v2"
ASK_PROMPT_VERSION = "v1"
CHAT_PROMPT_VERSION = "v1"
FIXES_PROMPT_VERSION = "v1"
PROMPTS_DIR = Path(__file__).resolve().parent
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _read_prompt_file(prefix: str, version: str) -> str:
    if not isinstance(version, str) or not _VERSION_RE.match(version):
        raise ValueError(f"Invalid {prefix} prompt version: {version!r}")
    path = PROMPTS_DIR / f"{prefix}_{version}.txt"
    if not path.is_file():
        raise FileNotFoundError(f"Prompt {prefix}_{version}.txt was not found")
    return path.read_text(encoding="utf-8")


def load_prompt(version: str = PROMPT_VERSION) -> str:
    """Read ``plan_<version>.txt`` next to this module (UTF-8).

    Raises FileNotFoundError for unknown or invalid versions.
    """
    if not isinstance(version, str) or not _VERSION_RE.match(version) or ".." in version:
        raise FileNotFoundError(f"Unknown prompt version: {version!r}")
    path = PROMPTS_DIR / f"plan_{version}.txt"
    if not path.is_file():
        raise FileNotFoundError(f"Unknown prompt version: {version!r}")
    return path.read_text(encoding="utf-8")


def load_plan_prompt(version: str = PLAN_PROMPT_VERSION) -> str:
    """Read the agentic dashboard-plan prompt ``plan_<version>.txt``."""
    return _read_prompt_file("plan", version)


def load_ask_prompt(version: str = ASK_PROMPT_VERSION) -> str:
    """Read the question-answering prompt ``ask_<version>.txt``."""
    return _read_prompt_file("ask", version)


def load_chat_prompt(version: str = CHAT_PROMPT_VERSION) -> str:
    """Read the conversational chat prompt ``chat_<version>.txt``."""
    return _read_prompt_file("chat", version)


def load_fixes_prompt(version: str = FIXES_PROMPT_VERSION) -> str:
    """Read the import-fix review prompt ``fixes_<version>.txt``."""
    return _read_prompt_file("fixes", version)


def list_prompt_versions() -> list[str]:
    """Return available prompt versions sorted ascending (e.g. ['v1'])."""
    versions = []
    for path in PROMPTS_DIR.glob("plan_*.txt"):
        version = path.stem[len("plan_"):]
        if version:
            versions.append(version)
    return sorted(versions)
