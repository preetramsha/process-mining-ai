"""Bounded, thread-safe background jobs for AI requests.

Job lifecycle::

    queued -> running (with a current step) -> done | failed | cancelled

Each job runs in a daemon thread so slow model calls never block the Robyn
request handlers (``/api/health``, imports and job polling stay responsive).
At most one exclusive job (for example a dashboard plan) may be active per
``(kind, analysis_id)``; starting a duplicate returns the existing job
instead of launching another call.

The job manager knows nothing about OpenCode or HTTP: callers pass a
``runner(context)`` callable and an optional ``cancel_hook(job)`` used to
abort the underlying sidecar request. Results are kept in a bounded LRU map
so memory stays predictable like the other caches in ``api.py``.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone

TERMINAL_STATES = frozenset({"done", "failed", "cancelled"})
DEFAULT_MAX_JOBS = 50


class JobCancelled(Exception):
    """Raised by a runner when it observes that its job was cancelled."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobContext:
    """Handed to a job runner to report progress and observe cancellation."""

    def __init__(self, manager: "JobManager", job: dict):
        self._manager = manager
        self._job = job
        self.job_id: str = job["job_id"]
        self.kind: str = job["kind"]
        self.analysis_id: str = job["analysis_id"]
        self.params: dict = job["params"]
        self.cancel_event: threading.Event = job["cancel_event"]

    def set_step(self, step: str) -> None:
        """Record the current human-readable step (only while running)."""
        self._manager._set_step(self.job_id, str(step)[:200])

    def set_trace(self, trace: list) -> None:
        """Publish a bounded activity trace while the job is running."""
        if not isinstance(trace, list):
            return
        cleaned = []
        for entry in trace[:50]:
            if not isinstance(entry, dict):
                continue
            item = {
                "tool": str(entry.get("tool") or "")[:80],
                "label": str(entry.get("label") or "")[:200],
                "status": str(entry.get("status") or "completed")[:40],
                "detail": str(entry.get("detail") or "")[:240],
            }
            # run_python entries carry capped input/result for expandable tool
            # calls in the chat UI; everything else stays label/detail only.
            for key in ("input", "result"):
                if entry.get(key) is not None:
                    try:
                        encoded = json.dumps(entry[key], ensure_ascii=False, default=str)
                    except (TypeError, ValueError):
                        continue
                    if len(encoded) > 6000:
                        encoded = encoded[:5999] + "…"
                    try:
                        item[key] = json.loads(encoded)
                    except ValueError:
                        item[key] = encoded
            cleaned.append(item)
        self._manager._set_trace(self.job_id, cleaned)

    def raise_if_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise JobCancelled("Job was cancelled")

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


class JobManager:
    """Create, track, cancel and read bounded background jobs."""

    def __init__(self, max_jobs: int = DEFAULT_MAX_JOBS):
        self.max_jobs = max(1, int(max_jobs))
        self._lock = threading.RLock()
        self._jobs: "OrderedDict[str, dict]" = OrderedDict()
        self._active: dict[tuple[str, str], str] = {}
        self._threads: dict[str, threading.Thread] = {}

    # -- creation ---------------------------------------------------------
    def start(
        self,
        kind: str,
        analysis_id: str,
        runner,
        *,
        params: dict | None = None,
        exclusive: bool = True,
        cancel_hook=None,
    ) -> dict:
        """Start a background job and return its snapshot.

        When ``exclusive`` is true and a non-terminal job with the same
        ``(kind, analysis_id)`` is already active, the existing job snapshot
        is returned (with ``deduped: True``) and ``runner`` is not called.
        """
        key = (str(kind), str(analysis_id))
        with self._lock:
            if exclusive:
                existing_id = self._active.get(key)
                if existing_id and existing_id in self._jobs:
                    existing = self._jobs[existing_id]
                    if existing["state"] not in TERMINAL_STATES:
                        snap = self._snapshot_locked(existing)
                        snap["deduped"] = True
                        return snap
            job_id = uuid.uuid4().hex
            job = {
                "job_id": job_id,
                "kind": str(kind),
                "analysis_id": str(analysis_id),
                "state": "queued",
                "step": None,
                "trace": None,
                "error": None,
                "result": None,
                "cancel_requested": False,
                "created_at": _now_iso(),
                "started_at": None,
                "finished_at": None,
                "created_monotonic": time.monotonic(),
                "started_monotonic": None,
                "finished_monotonic": None,
                "params": dict(params or {}),
                "cancel_event": threading.Event(),
                "cancel_hook": cancel_hook,
                "done_event": threading.Event(),
                "runner": runner,
                "active_key": key if exclusive else None,
            }
            self._jobs[job_id] = job
            if exclusive:
                self._active[key] = job_id
            self._evict_locked()
            thread = threading.Thread(
                target=self._run,
                args=(job,),
                name=f"ai-job-{str(kind)}-{job_id[:8]}",
                daemon=True,
            )
            self._threads[job_id] = thread
            thread.start()
            return self._snapshot_locked(job)

    # -- execution --------------------------------------------------------
    def _run(self, job: dict) -> None:
        job_id = job["job_id"]
        try:
            with self._lock:
                if job["state"] == "cancelled" or job["cancel_event"].is_set():
                    self._finish_locked(job, "cancelled")
                    return
                job["state"] = "running"
                job["started_at"] = _now_iso()
                job["started_monotonic"] = time.monotonic()
                job["step"] = "Starting"
            context = JobContext(self, job)
            try:
                result = job["runner"](context)
            except JobCancelled:
                with self._lock:
                    self._finish_locked(job, "cancelled")
                return
            except BaseException as exc:  # noqa: BLE001 - report runner failure
                message = str(exc) or exc.__class__.__name__
                with self._lock:
                    if job["state"] == "cancelled" or job["cancel_event"].is_set():
                        self._finish_locked(job, "cancelled")
                    else:
                        job["error"] = message[:2000]
                        self._finish_locked(job, "failed")
                return
            with self._lock:
                if job["state"] == "cancelled" or job["cancel_event"].is_set():
                    self._finish_locked(job, "cancelled")
                else:
                    job["result"] = result
                    job["step"] = "Done"
                    self._finish_locked(job, "done")
        finally:
            with self._lock:
                self._threads.pop(job_id, None)
                active_key = job.get("active_key")
                if active_key and self._active.get(active_key) == job_id:
                    self._active.pop(active_key, None)

    def _finish_locked(self, job: dict, state: str) -> None:
        if job["state"] in TERMINAL_STATES:
            job["done_event"].set()
            return
        job["state"] = state
        job["finished_at"] = _now_iso()
        job["finished_monotonic"] = time.monotonic()
        if state == "cancelled":
            job["error"] = job.get("error") or "Cancelled"
        job["done_event"].set()

    def _set_step(self, job_id: str, step: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job["state"] != "running":
                return
            job["step"] = step

    def _set_trace(self, job_id: str, trace: list) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job["state"] not in {"queued", "running"}:
                return
            job["trace"] = trace

    # -- reading / cancelling --------------------------------------------
    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                return None
            self._jobs.move_to_end(str(job_id))
            return self._snapshot_locked(job)

    def cancel(self, job_id: str) -> dict | None:
        """Cancel a job. Returns its snapshot (terminal states are unchanged)."""
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                return None
            if job["state"] in TERMINAL_STATES:
                return self._snapshot_locked(job)
            was_queued = job["state"] == "queued"
            job["cancel_requested"] = True
            job["cancel_event"].set()
            hook = job.get("cancel_hook")
            if was_queued:
                job["error"] = "Cancelled"
            # Mark cancelled immediately so callers never wait on a slow
            # provider call; any late result from the runner is ignored.
            self._finish_locked(job, "cancelled")
            active_key = job.get("active_key")
            if active_key and self._active.get(active_key) == job["job_id"]:
                self._active.pop(active_key, None)
            snapshot = self._snapshot_locked(job)
        if hook is not None:
            try:
                hook(job)
            except Exception:  # noqa: BLE001 - cancellation hook is best-effort
                pass
        return snapshot

    def wait(self, job_id: str, timeout: float | None = None) -> dict | None:
        """Block until a job finishes (or timeout); returns its snapshot."""
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                return None
            event = job["done_event"]
            thread = self._threads.get(str(job_id))
        event.wait(timeout)
        if thread is not None and thread.is_alive() and timeout is None:
            thread.join()
        return self.get(job_id)

    def active_job(self, kind: str, analysis_id: str) -> dict | None:
        with self._lock:
            job_id = self._active.get((str(kind), str(analysis_id)))
            if not job_id:
                return None
            job = self._jobs.get(job_id)
            if job is None or job["state"] in TERMINAL_STATES:
                return None
            return self._snapshot_locked(job)

    def count(self) -> int:
        with self._lock:
            return len(self._jobs)

    # -- housekeeping -----------------------------------------------------
    def _snapshot_locked(self, job: dict) -> dict:
        snap = {
            "job_id": job["job_id"],
            "kind": job["kind"],
            "analysis_id": job["analysis_id"],
            "state": job["state"],
            "step": job["step"],
            "trace": job.get("trace"),
            "error": job["error"],
            "result": job["result"],
            "cancel_requested": job["cancel_requested"],
            "created_at": job["created_at"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
            "deduped": False,
        }
        if job["started_monotonic"] is not None:
            end = job["finished_monotonic"] or time.monotonic()
            snap["elapsed_ms"] = max(0, int(round((end - job["started_monotonic"]) * 1000)))
        else:
            snap["elapsed_ms"] = 0
        return snap

    def _evict_locked(self) -> None:
        while len(self._jobs) > self.max_jobs:
            victim_id = None
            for candidate_id, candidate in self._jobs.items():
                if candidate["state"] in TERMINAL_STATES:
                    victim_id = candidate_id
                    break
            if victim_id is None:
                break
            self._jobs.pop(victim_id, None)
