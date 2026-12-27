"""Thread-safe bounded LRU cache for generated AI plans (stdlib only).

Cache keys include the facts hash, provider, model, sharing level and prompt
version so changing any of them invalidates the previous plan.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from typing import Any


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_payload(obj: Any) -> str:
    """Deterministic SHA-256 hex digest of a JSON-serializable payload."""
    canonical = json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return _sha256_text(canonical)


def hash_facts(facts: Any) -> str:
    """Hash a facts list/dict deterministically (order of list retained)."""
    if isinstance(facts, (list, tuple)):
        facts = list(facts)
    return hash_payload(facts)


def _norm_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def plan_cache_key(
    facts_hash: str,
    provider_id: str,
    model_id: str,
    sharing_level: int | str,
    prompt_version: str,
) -> str:
    """Return a stable cache key covering every plan-affecting input."""
    payload = {
        "facts_hash": _norm_text(facts_hash),
        "provider_id": _norm_text(provider_id),
        "model_id": _norm_text(model_id),
        "sharing_level": _norm_text(sharing_level),
        "prompt_version": _norm_text(prompt_version),
    }
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return _sha256_text(canonical)


class PlanCache:
    """Thread-safe LRU cache bounded to ``maxsize`` entries."""

    def __init__(self, maxsize: int = 64):
        if isinstance(maxsize, bool) or not isinstance(maxsize, int) or maxsize < 1:
            raise ValueError("maxsize must be a positive integer")
        self.maxsize = maxsize
        self._data: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key):
        with self._lock:
            if key not in self._data:
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return self._data[key]

    def get_or_none(self, key):
        return self.get(key)

    def put(self, key, value) -> None:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = value
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def __contains__(self, key) -> bool:
        with self._lock:
            return key in self._data
