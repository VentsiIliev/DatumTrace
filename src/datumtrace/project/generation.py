"""Immutable project generations with revision-checked manifest commits."""

from __future__ import annotations

import fcntl
import os
import shutil
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from uuid import uuid4

from datumtrace.diagnostics import (
    ContractError,
    Failure,
    Ok,
    Result,
    diagnostic,
)
from datumtrace.project.wire import Slot, WireDocument, encode_document, read_document

_ASSET_FIELDS = frozenset(
    {
        "source_path",
        "capture_path",
        "profile_path",
        "settings_path",
        "work_area_path",
        "rings_path",
        "report_path",
    }
)


@dataclass(frozen=True, slots=True)
class ProjectSnapshot:
    root: Path
    revision: int
    manifest: WireDocument

    def asset_path(self, field: str) -> Path | None:
        if field not in _ASSET_FIELDS:
            raise ValueError(f"Unsupported project asset field: {field}")
        value = self.manifest.as_dict()[field]
        return None if value is None else _confined_path(self.root, value)

    def camera_metadata_path(self) -> Path | None:
        value = self.manifest.as_dict()["source_path"]
        if value is None or PurePosixPath(value).name != "source.png":
            return None
        return _confined_path(
            self.root, str(PurePosixPath(value).with_name("camera.json"))
        )

    def reference_path(self) -> Path | None:
        profile = self.asset_path("profile_path")
        if profile is None:
            return None
        path = _confined_path(
            self.root, str(profile.with_name("reference.json").relative_to(self.root))
        )
        return path if path.is_file() else None


@dataclass(frozen=True, slots=True)
class RevisionGuard:
    current: bool
    snapshot: ProjectSnapshot


def _utc_timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Project timestamps must be timezone aware.")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _confined_path(root: Path, relative: str) -> Path:
    candidate = PurePosixPath(relative)
    if candidate.is_absolute() or ".." in candidate.parts or not candidate.parts:
        raise ContractError(diagnostic("INVALID_PATH", "project"))
    root_resolved = root.resolve()
    path = root_resolved.joinpath(*candidate.parts)
    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError) as error:
        raise ContractError(
            diagnostic("INVALID_PATH", "project", str(error))
        ) from error
    if not resolved.is_relative_to(root_resolved):
        raise ContractError(diagnostic("INVALID_PATH", "project"))
    return path


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class ProjectStore:
    """Filesystem-backed project storage. All edits advance one manifest revision."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.manifest_path = self.root / "manifest.json"
        self.lock_path = self.root / ".project.lock"

    @classmethod
    def create(cls, root: Path, *, created_at: datetime) -> ProjectStore:
        root.mkdir(parents=True, exist_ok=True)
        store = cls(root)
        store.root.joinpath("generations").mkdir(exist_ok=True)
        store.root.joinpath(".project.lock").touch(exist_ok=True)
        manifest = encode_document(
            Slot.MANIFEST,
            {
                "schema": 1,
                "revision": 0,
                "created_at": _utc_timestamp(created_at),
                "review_sha256": None,
                **{field: None for field in _ASSET_FIELDS},
            },
        )
        with store.lock_path.open("a+b") as lock_stream:
            fcntl.flock(lock_stream.fileno(), fcntl.LOCK_EX)
            try:
                if store.manifest_path.exists():
                    raise FileExistsError(store.manifest_path)
                store._publish_manifest(manifest.data)
            finally:
                fcntl.flock(lock_stream.fileno(), fcntl.LOCK_UN)
        return store

    @classmethod
    def open(cls, root: Path) -> ProjectStore:
        """Open an existing project after validating its current manifest."""
        store = cls(root)
        store.snapshot()
        return store

    def snapshot(self) -> ProjectSnapshot:
        manifest_path = _confined_path(self.root, "manifest.json")
        document = read_document(Slot.MANIFEST, manifest_path)
        return ProjectSnapshot(self.root, document.as_dict()["revision"], document)

    @contextmanager
    def revision_guard(self, expected_revision: int) -> Iterator[RevisionGuard]:
        """Hold the project lock through a caller's final publication step."""
        with self.lock_path.open("a+b") as lock_stream:
            fcntl.flock(lock_stream.fileno(), fcntl.LOCK_EX)
            try:
                current = self.snapshot()
                yield RevisionGuard(current.revision == expected_revision, current)
            finally:
                fcntl.flock(lock_stream.fileno(), fcntl.LOCK_UN)

    def commit(
        self,
        *,
        expected_revision: int,
        assets: Mapping[str, bytes | None] | None = None,
        review_sha256: str | None = None,
        camera_metadata: bytes | None = None,
        reference_document: bytes | None = None,
    ) -> Result[ProjectSnapshot]:
        """Commit new immutable asset bytes and switch the manifest atomically."""
        assets = {} if assets is None else assets
        if (
            set(assets) - _ASSET_FIELDS
            or (camera_metadata is not None and not assets.get("source_path"))
            or (reference_document is not None and not assets.get("profile_path"))
        ):
            return Failure((diagnostic("INVALID_SCHEMA", "project"),))
        try:
            with self.lock_path.open("a+b") as lock_stream:
                fcntl.flock(lock_stream.fileno(), fcntl.LOCK_EX)
                try:
                    current = self.snapshot()
                    if current.revision != expected_revision:
                        return Failure((diagnostic("OBSOLETE_REVISION", "app"),))
                    next_revision = current.revision + 1
                    generation_root = self.root / "generations"
                    generation_root.mkdir(exist_ok=True)
                    stage = generation_root / f".stage-{uuid4().hex}"
                    final = generation_root / f"{next_revision:08d}"
                    stage.mkdir()
                    try:
                        updates: dict[str, str | None] = {
                            key: value
                            for key, value in current.manifest.as_dict().items()
                            if key in _ASSET_FIELDS
                        }
                        for field, data in assets.items():
                            if data is None:
                                updates[field] = None
                                continue
                            name = (
                                "source.png"
                                if field == "source_path"
                                and camera_metadata is not None
                                else f"{field.removesuffix('_path')}.bin"
                            )
                            path = stage / name
                            with path.open("xb") as stream:
                                stream.write(data)
                                stream.flush()
                                os.fsync(stream.fileno())
                            updates[field] = f"generations/{next_revision:08d}/{name}"
                        for name, data in (
                            ("camera.json", camera_metadata),
                            ("reference.json", reference_document),
                        ):
                            if data is None:
                                continue
                            with (stage / name).open("xb") as stream:
                                stream.write(data)
                                stream.flush()
                                os.fsync(stream.fileno())
                        _fsync_directory(stage)
                        os.rename(stage, final)
                        _fsync_directory(generation_root)
                    except BaseException:
                        shutil.rmtree(stage, ignore_errors=True)
                        raise
                    manifest_values = current.manifest.as_dict()
                    manifest_values.update(
                        {
                            "revision": next_revision,
                            "review_sha256": review_sha256,
                            **updates,
                        }
                    )
                    document = encode_document(Slot.MANIFEST, manifest_values)
                    self._publish_manifest(document.data)
                    return Ok(ProjectSnapshot(self.root, next_revision, document))
                finally:
                    fcntl.flock(lock_stream.fileno(), fcntl.LOCK_UN)
        except ContractError as error:
            return Failure((error.detail,))
        except OSError as error:
            return Failure((diagnostic("WRITE_FAILED", "project", str(error)),))

    def _publish_manifest(self, data: bytes) -> None:
        staged: Path | None = None
        try:
            with NamedTemporaryFile(
                dir=self.root, prefix=".manifest-", delete=False
            ) as stream:
                staged = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(staged, self.manifest_path)
            staged = None
            _fsync_directory(self.root)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
