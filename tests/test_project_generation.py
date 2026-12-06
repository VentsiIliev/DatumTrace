from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

from datumtrace.diagnostics import Failure, Ok
from datumtrace.project.generation import ProjectStore


def test_project_commits_immutable_asset_generations_and_clears_review(
    tmp_path: Path,
) -> None:
    store = ProjectStore.create(
        tmp_path / "project", created_at=datetime(2026, 12, 6, tzinfo=UTC)
    )
    initial = store.snapshot()
    assert initial.revision == 0

    first = store.commit(
        expected_revision=0,
        assets={"source_path": b"original-image", "settings_path": b"settings-v1"},
        review_sha256="a" * 64,
    )
    assert isinstance(first, Ok)
    assert first.value.revision == 1
    assert first.value.manifest.as_dict()["review_sha256"] == "a" * 64
    old_source = first.value.asset_path("source_path")
    assert old_source is not None and old_source.read_bytes() == b"original-image"

    second = store.commit(
        expected_revision=1,
        assets={"settings_path": b"settings-v2", "rings_path": b"rings"},
    )
    assert isinstance(second, Ok)
    assert second.value.revision == 2
    assert second.value.manifest.as_dict()["review_sha256"] is None
    assert old_source.read_bytes() == b"original-image"
    assert second.value.asset_path("source_path") == old_source
    current_settings = second.value.asset_path("settings_path")
    assert (
        current_settings is not None and current_settings.read_bytes() == b"settings-v2"
    )
    assert current_settings != first.value.asset_path("settings_path")

    third = store.commit(expected_revision=2, assets={"rings_path": None})
    assert isinstance(third, Ok)
    assert third.value.revision == 3
    assert third.value.asset_path("rings_path") is None
    assert second.value.asset_path("rings_path") is not None


def test_open_existing_project_validates_and_returns_current_snapshot(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    created = ProjectStore.create(root, created_at=datetime.now(UTC))
    committed = created.commit(expected_revision=0, assets={"source_path": b"image"})
    assert isinstance(committed, Ok)

    reopened = ProjectStore.open(root)

    assert reopened.snapshot().revision == 1
    assert reopened.snapshot().asset_path("source_path") == committed.value.asset_path(
        "source_path"
    )


def test_stale_revision_cannot_commit_and_guard_reports_current_revision(
    tmp_path: Path,
) -> None:
    store = ProjectStore.create(tmp_path / "project", created_at=datetime.now(UTC))
    committed = store.commit(expected_revision=0, assets={"source_path": b"image"})
    assert isinstance(committed, Ok)

    stale = store.commit(expected_revision=0, assets={"rings_path": b"rings"})
    assert isinstance(stale, Failure)
    assert stale.diagnostics[0].code == "OBSOLETE_REVISION"
    assert store.snapshot().revision == 1
    assert not list((store.root / "generations").glob("00000002"))

    with store.revision_guard(0) as guard:
        assert not guard.current
        assert guard.snapshot.revision == 1
    with store.revision_guard(1) as guard:
        assert guard.current


def test_revision_guard_serializes_against_project_edits(tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "project", created_at=datetime.now(UTC))
    acquired = Event()
    release = Event()

    def guarded_publication() -> None:
        with store.revision_guard(0) as guard:
            assert guard.current
            acquired.set()
            assert release.wait(2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        publication = pool.submit(guarded_publication)
        assert acquired.wait(2)
        edit_started = Event()

        def edit() -> object:
            edit_started.set()
            return store.commit(expected_revision=0, assets={"source_path": b"image"})

        editing = pool.submit(edit)
        assert edit_started.wait(2)
        release.set()
        publication.result(timeout=2)
        result = editing.result(timeout=2)
    assert isinstance(result, Ok)
    assert result.value.revision == 1
