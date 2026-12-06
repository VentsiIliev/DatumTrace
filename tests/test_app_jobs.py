from __future__ import annotations

from threading import Event

from datumtrace.app_jobs import JobOutcome, SingleWorker


def test_newer_preview_replaces_debounced_preview() -> None:
    worker = SingleWorker(preview_debounce_seconds=0.05)
    seen: list[str] = []
    first = worker.submit_preview(
        "first", lambda value, _cancel: seen.append(value), revision=0
    )
    latest = worker.submit_preview(
        "latest", lambda value, _cancel: seen.append(value), revision=0
    )
    try:
        assert first.result(timeout=1).status == "cancelled"
        assert latest.result(timeout=1).status == "completed"
        assert seen == ["latest"]
    finally:
        worker.close()


def test_explicit_job_is_not_displaced_by_preview() -> None:
    worker = SingleWorker(preview_debounce_seconds=1)
    started = Event()
    release = Event()

    def explicit(value: str, _cancel: Event) -> str:
        started.set()
        assert release.wait(2)
        return value

    explicit_future = worker.submit_explicit("publish", explicit, revision=0)
    try:
        assert started.wait(1)
        preview = worker.submit_preview(
            "preview", lambda value, _cancel: value, revision=0
        )
        release.set()
        assert explicit_future.result(timeout=1).value == "publish"
        preview_outcome = preview.result(timeout=2)
        assert preview_outcome.status == "completed"
        assert preview_outcome.value == "preview"
    finally:
        release.set()
        worker.close()


def test_revision_advance_cancels_active_preview_and_drops_result() -> None:
    worker = SingleWorker(preview_debounce_seconds=0)
    started = Event()
    finished = Event()

    def preview(value: str, cancel: Event) -> str:
        started.set()
        while not cancel.wait(0.005):
            pass
        finished.set()
        return value

    future = worker.submit_preview("obsolete", preview, revision=0)
    try:
        assert started.wait(1)
        worker.advance_revision(1)
        outcome: JobOutcome[str] = future.result(timeout=1)
        assert finished.is_set()
        assert outcome.status == "obsolete"
        assert outcome.value is None
    finally:
        worker.close()


def test_explicit_job_accepts_dialog_cancellation_event() -> None:
    worker = SingleWorker(preview_debounce_seconds=0)
    cancel = Event()
    started = Event()

    def operation(_value: None, cancelled: Event) -> str:
        started.set()
        assert cancelled.wait(1)
        return "discarded"

    future = worker.submit_explicit(None, operation, revision=0, cancel_event=cancel)
    try:
        assert started.wait(1)
        cancel.set()
        outcome = future.result(timeout=1)
        assert outcome.status == "cancelled"
        assert outcome.value is None
    finally:
        cancel.set()
        worker.close()
