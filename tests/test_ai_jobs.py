"""Tests for the bounded background AI job manager (no real model calls)."""

import threading
import time
import unittest

from ai.jobs import JobCancelled, JobManager


def wait_until(predicate, timeout=2.0, interval=0.005):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class JobLifecycleTest(unittest.TestCase):
    def test_state_transitions_and_steps(self):
        manager = JobManager()
        gate = threading.Event()

        def runner(ctx):
            ctx.set_step("Preparing facts")
            gate.wait(2)
            ctx.set_step("Contacting model")
            ctx.raise_if_cancelled()
            return {"answer": 42}

        snap = manager.start("plan", "an_1", runner)
        self.assertEqual(snap["state"] in {"queued", "running"}, True)
        self.assertTrue(wait_until(lambda: manager.get(snap["job_id"])["step"] == "Preparing facts"))
        gate.set()
        done = manager.wait(snap["job_id"], timeout=2)
        self.assertEqual(done["state"], "done")
        self.assertEqual(done["result"], {"answer": 42})
        self.assertEqual(done["step"], "Done")
        self.assertIsNotNone(done["started_at"])
        self.assertIsNotNone(done["finished_at"])
        self.assertGreaterEqual(done["elapsed_ms"], 0)

    def test_runner_failure_marks_failed(self):
        manager = JobManager()

        def runner(ctx):
            ctx.set_step("Calling model")
            raise RuntimeError("provider exploded")

        snap = manager.start("plan", "an_err", runner)
        done = manager.wait(snap["job_id"], timeout=2)
        self.assertEqual(done["state"], "failed")
        self.assertIn("provider exploded", done["error"])
        self.assertIsNone(done["result"])

    def test_job_cancelled_exception_marks_cancelled(self):
        manager = JobManager()

        def runner(ctx):
            raise JobCancelled("stop")

        snap = manager.start("plan", "an_cancel_exc", runner)
        done = manager.wait(snap["job_id"], timeout=2)
        self.assertEqual(done["state"], "cancelled")
        self.assertEqual(done["error"], "Cancelled")

    def test_cancel_running_job_aborts_immediately_and_ignores_late_result(self):
        manager = JobManager()
        started = threading.Event()
        release = threading.Event()

        def runner(ctx):
            started.set()
            release.wait(2)
            return {"late": True}  # even if the runner ignores cancellation

        hook_calls = []
        snap = manager.start(
            "plan",
            "an_cancel",
            runner,
            cancel_hook=lambda job: hook_calls.append(job["job_id"]),
        )
        self.assertTrue(started.wait(2))
        cancelled = manager.cancel(snap["job_id"])
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertTrue(cancelled["cancel_requested"])
        self.assertEqual(hook_calls, [snap["job_id"]])
        release.set()
        # Let the worker finish; the job must remain cancelled without a result.
        time.sleep(0.05)
        final = manager.get(snap["job_id"])
        self.assertEqual(final["state"], "cancelled")
        self.assertIsNone(final["result"])

    def test_cancel_running_runner_observes_event(self):
        manager = JobManager()
        started = threading.Event()
        seen_cancel = threading.Event()

        def runner(ctx):
            started.set()
            if ctx.cancel_event.wait(2):
                seen_cancel.set()
                ctx.raise_if_cancelled()
            return {"ok": True}

        snap = manager.start("plan", "an_cancel_observe", runner)
        self.assertTrue(started.wait(2))
        manager.cancel(snap["job_id"])
        self.assertTrue(seen_cancel.wait(2))
        self.assertEqual(manager.get(snap["job_id"])["state"], "cancelled")

    def test_runner_publishes_live_trace(self):
        manager = JobManager()
        started = threading.Event()
        release = threading.Event()

        def runner(ctx):
            ctx.set_trace([{
                "tool": "compare_variants",
                "label": "Comparing variants…",
                "status": "completed",
                "detail": "",
            }])
            started.set()
            release.wait(2)
            return {"ok": True}

        snap = manager.start("plan", "an_trace", runner)
        self.assertTrue(started.wait(2))
        running = manager.get(snap["job_id"])
        self.assertEqual(running["trace"][0]["label"], "Comparing variants…")
        release.set()
        done = manager.wait(snap["job_id"], timeout=2)
        self.assertEqual(done["state"], "done")
        self.assertEqual(done["trace"][0]["tool"], "compare_variants")

    def test_cancel_finished_job_is_noop(self):
        manager = JobManager()
        snap = manager.start("plan", "an_done", lambda ctx: {"ok": True})
        done = manager.wait(snap["job_id"], timeout=2)
        self.assertEqual(done["state"], "done")
        again = manager.cancel(snap["job_id"])
        self.assertEqual(again["state"], "done")
        self.assertFalse(again["cancel_requested"])

    def test_unknown_job_lookups_return_none(self):
        manager = JobManager()
        self.assertIsNone(manager.get("missing"))
        self.assertIsNone(manager.cancel("missing"))
        self.assertIsNone(manager.wait("missing", timeout=0.01))


class JobExclusivityTest(unittest.TestCase):
    def test_duplicate_start_returns_existing_job(self):
        manager = JobManager()
        calls = []
        gate = threading.Event()

        def runner(ctx):
            calls.append(ctx.job_id)
            gate.wait(2)
            return {"n": len(calls)}

        first = manager.start("plan", "an_same", runner)
        second = manager.start("plan", "an_same", runner)
        self.assertEqual(second["job_id"], first["job_id"])
        self.assertTrue(second["deduped"])
        self.assertFalse(first["deduped"])
        gate.set()
        manager.wait(first["job_id"], timeout=2)
        self.assertEqual(len(calls), 1)

    def test_different_analyses_run_independently(self):
        manager = JobManager()
        a = manager.start("plan", "an_a", lambda ctx: {"a": 1})
        b = manager.start("plan", "an_b", lambda ctx: {"b": 2})
        self.assertNotEqual(a["job_id"], b["job_id"])
        self.assertEqual(manager.wait(a["job_id"], timeout=2)["result"], {"a": 1})
        self.assertEqual(manager.wait(b["job_id"], timeout=2)["result"], {"b": 2})

    def test_new_job_allowed_after_completion(self):
        manager = JobManager()
        first = manager.start("plan", "an_reuse", lambda ctx: {"v": 1})
        manager.wait(first["job_id"], timeout=2)
        second = manager.start("plan", "an_reuse", lambda ctx: {"v": 2})
        self.assertNotEqual(first["job_id"], second["job_id"])
        self.assertEqual(manager.wait(second["job_id"], timeout=2)["result"], {"v": 2})

    def test_non_exclusive_jobs_can_run_together(self):
        manager = JobManager()
        gate = threading.Event()

        def runner(ctx):
            gate.wait(2)
            return {"id": ctx.job_id}

        a = manager.start("ask", "an_same", runner, exclusive=False)
        b = manager.start("ask", "an_same", runner, exclusive=False)
        self.assertNotEqual(a["job_id"], b["job_id"])
        gate.set()
        self.assertEqual(manager.wait(a["job_id"], timeout=2)["state"], "done")
        self.assertEqual(manager.wait(b["job_id"], timeout=2)["state"], "done")


class JobBoundsTest(unittest.TestCase):
    def test_bounded_lru_evicts_oldest_finished(self):
        manager = JobManager(max_jobs=3)
        ids = []
        for i in range(4):
            snap = manager.start("plan", f"an_{i}", lambda ctx, i=i: {"i": i})
            manager.wait(snap["job_id"], timeout=2)
            ids.append(snap["job_id"])
        self.assertEqual(manager.count(), 3)
        self.assertIsNone(manager.get(ids[0]))
        for kept in ids[1:]:
            self.assertIsNotNone(manager.get(kept))

    def test_get_refreshes_recency(self):
        manager = JobManager(max_jobs=2)
        a = manager.start("plan", "an_1", lambda ctx: {"i": 1})
        manager.wait(a["job_id"], timeout=2)
        b = manager.start("plan", "an_2", lambda ctx: {"i": 2})
        manager.wait(b["job_id"], timeout=2)
        manager.get(a["job_id"])  # touch a, so b is now the oldest
        c = manager.start("plan", "an_3", lambda ctx: {"i": 3})
        manager.wait(c["job_id"], timeout=2)
        self.assertIsNone(manager.get(b["job_id"]))
        self.assertIsNotNone(manager.get(a["job_id"]))

    def test_active_job_is_not_evicted(self):
        manager = JobManager(max_jobs=2)
        gate = threading.Event()
        active = manager.start("plan", "an_active", lambda ctx: gate.wait(2) and {"ok": True})
        self.assertTrue(wait_until(lambda: manager.get(active["job_id"])["state"] == "running"))
        first = manager.start("plan", "an_x", lambda ctx: {"x": 1})
        manager.wait(first["job_id"], timeout=2)
        second = manager.start("plan", "an_y", lambda ctx: {"y": 2})
        manager.wait(second["job_id"], timeout=2)
        self.assertIsNotNone(manager.get(active["job_id"]))
        self.assertLessEqual(manager.count(), 2)
        gate.set()

    def test_concurrent_starts_are_thread_safe(self):
        manager = JobManager(max_jobs=100)
        results = []
        errors = []
        lock = threading.Lock()

        def worker(i):
            try:
                snap = manager.start("plan", f"an_{i}", lambda ctx: {"i": ctx.analysis_id})
                done = manager.wait(snap["job_id"], timeout=3)
                with lock:
                    results.append(done)
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 12)
        self.assertTrue(all(r["state"] == "done" for r in results))


if __name__ == "__main__":
    unittest.main()
