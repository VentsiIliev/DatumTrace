"""Qt-free single-worker orchestration for immutable project snapshots."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Generic, Literal, TypeVar

T = TypeVar("T")
Snapshot = TypeVar("Snapshot")
JobKind = Literal["preview", "explicit"]


@dataclass(frozen=True, slots=True)
class JobToken:
    request_id: int
    revision: int
    kind: JobKind


@dataclass(frozen=True, slots=True)
class JobOutcome(Generic[T]):
    token: JobToken
    status: Literal["completed", "cancelled", "obsolete"]
    value: T | None = None


@dataclass(slots=True)
class _Job(Generic[Snapshot, T]):
    token: JobToken
    snapshot: Snapshot
    operation: Callable[[Snapshot, threading.Event], T]
    cancelled: threading.Event
    future: Future[JobOutcome[T]]


class SingleWorker:
    """One background worker with replaceable debounced previews and FIFO jobs."""

    def __init__(self, *, preview_debounce_seconds: float = 0.25) -> None:
        if preview_debounce_seconds < 0:
            raise ValueError("Preview debounce must be nonnegative.")
        self._debounce = preview_debounce_seconds
        self._condition = threading.Condition()
        self._revision = 0
        self._request_id = 0
        self._latest_preview_id = 0
        self._explicit: deque[_Job[object, object]] = deque()
        self._preview: _Job[object, object] | None = None
        self._preview_due = 0.0
        self._running: _Job[object, object] | None = None
        self._closed = False
        self._thread = threading.Thread(
            target=self._work, name="datumtrace-worker", daemon=True
        )
        self._thread.start()

    @property
    def revision(self) -> int:
        with self._condition:
            return self._revision

    def submit_preview(
        self,
        snapshot: Snapshot,
        operation: Callable[[Snapshot, threading.Event], T],
        *,
        revision: int,
    ) -> Future[JobOutcome[T]]:
        with self._condition:
            self._ensure_open()
            self._request_id += 1
            token = JobToken(self._request_id, revision, "preview")
            self._latest_preview_id = token.request_id
            if self._preview is not None:
                self._cancel(self._preview, "cancelled")
            if self._running is not None and self._running.token.kind == "preview":
                self._running.cancelled.set()
            job: _Job[Snapshot, T] = _Job(
                token, snapshot, operation, threading.Event(), Future()
            )
            self._preview = job  # type: ignore[assignment]
            self._preview_due = time.monotonic() + self._debounce
            self._condition.notify_all()
            return job.future

    def submit_explicit(
        self,
        snapshot: Snapshot,
        operation: Callable[[Snapshot, threading.Event], T],
        *,
        revision: int,
        cancel_event: threading.Event | None = None,
    ) -> Future[JobOutcome[T]]:
        with self._condition:
            self._ensure_open()
            self._request_id += 1
            token = JobToken(self._request_id, revision, "explicit")
            if self._running is not None and self._running.token.kind == "preview":
                self._running.cancelled.set()
            job: _Job[Snapshot, T] = _Job(
                token,
                snapshot,
                operation,
                threading.Event() if cancel_event is None else cancel_event,
                Future(),
            )
            self._explicit.append(job)  # type: ignore[arg-type]
            self._condition.notify_all()
            return job.future

    def advance_revision(self, revision: int) -> None:
        """Invalidate old work and cooperatively cancel its active computation."""
        with self._condition:
            if revision <= self._revision:
                raise ValueError("Project revisions must increase monotonically.")
            self._revision = revision
            self._latest_preview_id = 0
            if self._preview is not None:
                self._cancel(self._preview, "obsolete")
                self._preview = None
            if self._running is not None and self._running.token.revision != revision:
                self._running.cancelled.set()
            self._condition.notify_all()

    def is_current(self, token: JobToken) -> bool:
        with self._condition:
            return token.revision == self._revision and (
                token.kind == "explicit" or token.request_id == self._latest_preview_id
            )

    def close(self, *, wait: bool = True) -> None:
        with self._condition:
            if self._closed:
                return
            self._closed = True
            if self._preview is not None:
                self._cancel(self._preview, "cancelled")
                self._preview = None
            for job in self._explicit:
                self._cancel(job, "cancelled")
            self._explicit.clear()
            if self._running is not None:
                self._running.cancelled.set()
            self._condition.notify_all()
        if wait:
            self._thread.join()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("The worker is closed.")

    @staticmethod
    def _cancel(
        job: _Job[object, object], status: Literal["cancelled", "obsolete"]
    ) -> None:
        job.cancelled.set()
        if not job.future.done():
            job.future.set_result(JobOutcome(job.token, status))

    def _work(self) -> None:
        while True:
            with self._condition:
                while True:
                    if self._closed and not self._explicit and self._preview is None:
                        return
                    if self._explicit:
                        job = self._explicit.popleft()
                        break
                    if self._preview is not None:
                        remaining = self._preview_due - time.monotonic()
                        if remaining <= 0:
                            job = self._preview
                            self._preview = None
                            break
                        self._condition.wait(remaining)
                    else:
                        self._condition.wait()
                self._running = job
            self._run(job)
            with self._condition:
                self._running = None
                self._condition.notify_all()

    def _run(self, job: _Job[object, object]) -> None:
        if job.future.done():
            return
        if job.token.revision != self.revision:
            self._cancel(job, "obsolete")
            return
        try:
            value = job.operation(job.snapshot, job.cancelled)
        except Exception as error:  # noqa: BLE001 - return worker failures through the Future.
            if not job.future.done():
                job.future.set_exception(error)
            return
        with self._condition:
            current = job.token.revision == self._revision and (
                job.token.kind == "explicit"
                or job.token.request_id == self._latest_preview_id
            )
            status: Literal["completed", "cancelled", "obsolete"] = (
                "obsolete"
                if job.token.revision != self._revision or not current
                else "cancelled"
                if job.cancelled.is_set()
                else "completed"
            )
            if not job.future.done():
                job.future.set_result(
                    JobOutcome(
                        job.token, status, value if status == "completed" else None
                    )
                )
