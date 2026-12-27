"""Tests for the bounded thread-safe plan cache and cache keys (ai/cache.py)."""

import threading
import unittest

from ai.cache import PlanCache, hash_facts, hash_payload, plan_cache_key


class CacheKeyTest(unittest.TestCase):
    def _key(self, **overrides):
        params = {
            "facts_hash": "facts-abc",
            "provider_id": "deepseek",
            "model_id": "deepseek-v4-pro",
            "sharing_level": 1,
            "prompt_version": "v1",
        }
        params.update(overrides)
        return plan_cache_key(**params)

    def test_key_is_stable_hex_and_changes_with_every_field(self):
        base = self._key()
        self.assertEqual(len(base), 64)
        self.assertTrue(all(ch in "0123456789abcdef" for ch in base))
        self.assertEqual(base, self._key())
        for field, value in (
            ("facts_hash", "facts-xyz"),
            ("provider_id", "openai"),
            ("model_id", "gpt-other"),
            ("sharing_level", 2),
            ("sharing_level", 3),
            ("prompt_version", "v2"),
        ):
            with self.subTest(field=field, value=value):
                self.assertNotEqual(base, self._key(**{field: value}))

    def test_provider_model_and_level_normalization(self):
        base = self._key()
        self.assertEqual(base, self._key(provider_id=" deepseek ", model_id=" deepseek-v4-pro "))
        self.assertEqual(self._key(sharing_level=2), self._key(sharing_level="2"))
        self.assertNotEqual(self._key(sharing_level=1), self._key(sharing_level=2))
        self.assertNotEqual(
            self._key(facts_hash="a"), self._key(facts_hash="b")
        )

    def test_hash_helpers_are_deterministic(self):
        first = hash_payload({"b": 1, "a": [1, 2, 3]})
        second = hash_payload({"a": [1, 2, 3], "b": 1})
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotEqual(first, hash_payload({"a": [3, 2, 1], "b": 1}))
        facts = [{"id": "f1", "score": 1.0}, {"id": "f2", "score": 2.0}]
        self.assertEqual(hash_facts(facts), hash_payload(facts))
        self.assertEqual(hash_facts(tuple(facts)), hash_facts(facts))
        self.assertNotEqual(hash_facts(facts), hash_facts(list(reversed(facts))))
        self.assertEqual(hash_facts([]), hash_payload([]))


class PlanCacheTest(unittest.TestCase):
    def test_put_get_lru_eviction_and_recency(self):
        cache = PlanCache(maxsize=3)
        self.assertEqual(len(cache), 0)
        self.assertIsNone(cache.get("missing"))
        cache.put("a", 1)
        cache.put("b", 2)
        cache.put("c", 3)
        self.assertEqual(len(cache), 3)
        self.assertEqual(cache.get("a"), 1)  # a becomes most recent
        self.assertEqual(cache.get_or_none("a"), 1)
        cache.put("d", 4)  # evicts b, the least recently used
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("a"), 1)
        self.assertEqual(cache.get("c"), 3)
        self.assertEqual(cache.get("d"), 4)
        self.assertEqual(len(cache), 3)
        self.assertNotIn("b", cache)
        self.assertIn("a", cache)

    def test_updating_existing_key_refreshes_recency_and_value(self):
        cache = PlanCache(maxsize=3)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.put("c", 3)
        cache.put("a", 10)  # order is now b, c, a
        cache.put("d", 4)   # evicts b
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("a"), 10)
        self.assertEqual(cache.get("c"), 3)
        self.assertEqual(cache.get("d"), 4)
        self.assertEqual(len(cache), 3)

    def test_contains_does_not_refresh_recency(self):
        cache = PlanCache(maxsize=3)
        for key in ("a", "b", "c"):
            cache.put(key, key)
        self.assertIn("a", cache)
        cache.put("d", 4)
        self.assertIsNone(cache.get("a"))
        self.assertEqual(len(cache), 3)

    def test_bounds_never_exceeded(self):
        cache = PlanCache(maxsize=5)
        for i in range(100):
            cache.put(f"k{i}", i)
            self.assertLessEqual(len(cache), 5)
        self.assertEqual(len(cache), 5)
        self.assertEqual(cache.get("k0"), None)
        self.assertEqual(cache.get("k99"), 99)

    def test_clear(self):
        cache = PlanCache(maxsize=4)
        cache.put("a", 1)
        cache.put("b", 2)
        self.assertEqual(len(cache), 2)
        cache.clear()
        self.assertEqual(len(cache), 0)
        self.assertIsNone(cache.get("a"))
        self.assertNotIn("a", cache)
        cache.put("c", 3)
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache.get("c"), 3)

    def test_default_and_invalid_maxsize(self):
        self.assertEqual(PlanCache().maxsize, 64)
        for bad in (0, -1, -100, True, False, 1.5, "4", None):
            with self.subTest(maxsize=bad):
                with self.assertRaises(ValueError):
                    PlanCache(maxsize=bad)

    def test_thread_safety_smoke(self):
        cache = PlanCache(maxsize=32)
        errors = []
        barrier = threading.Barrier(8)
        keys = [f"key-{i}" for i in range(64)]

        def worker(seed):
            try:
                barrier.wait(timeout=5)
                for step in range(300):
                    key = keys[(seed * 7 + step) % len(keys)]
                    cache.put(key, (seed, step))
                    value = cache.get(key)
                    if value is not None and not (
                        isinstance(value, tuple) and len(value) == 2
                    ):
                        raise AssertionError(f"corrupted cache value: {value!r}")
                    if step % 50 == 0:
                        cache.get_or_none(f"missing-{seed}")
                    if step % 100 == 99:
                        self.assertLessEqual(len(cache), 32)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive(), "worker thread hung")
        self.assertEqual(errors, [])
        self.assertLessEqual(len(cache), 32)
        cache.clear()
        self.assertEqual(len(cache), 0)


if __name__ == "__main__":
    unittest.main()
