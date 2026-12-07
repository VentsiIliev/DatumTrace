"""Linux V4L2 inventory, negotiated capture, and raw diagnostics."""

import os
import re
import stat
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from fcntl import ioctl
from pathlib import Path
from struct import Struct
from subprocess import TimeoutExpired, run
from typing import Protocol, TypeAlias
from uuid import uuid4

import cv2
import numpy as np
from numpy.typing import NDArray

from datumtrace.capture.model import CameraControls, Size, SourceCapture
from datumtrace.capture.sources import grayscale8, snapshot_camera
from datumtrace.capture.stats import RawPreviewStats, raw_preview_stats
from datumtrace.diagnostics import ContractError, Diagnostic, diagnostic
from datumtrace.project.wire import canonical_bytes, strict_json

# Kernel control IDs are stable across v4l2-ctl naming changes.
_FOCUS = 0x009A090A
_FOCUS_AUTO = 0x009A090C
_EXPOSURE = 0x009A0902
_EXPOSURE_AUTO = 0x009A0901
_GAIN = 0x00980913
_WHITE_BALANCE = 0x0098091A
_WHITE_BALANCE_AUTO = 0x0098090C

_CONTROL = re.compile(r"^\s*(\w+)\s+(0x[0-9a-fA-F]+)\s+\(([^)]+)\)\s*:\s*(.*)$")
_INTEGER_ATTRIBUTE = re.compile(r"\b(min|max|step|default|value)=(-?\d+)(?=\s|$)")
_FLAGS = re.compile(r"\bflags=(.*)$")
_MENU_ITEM = re.compile(r"^\s+(\d+):\s+(.+?)\s*$")
_RAW_FORMATS = frozenset(
    {"YUYV", "UYVY", "GREY", "RGB3", "BGR3", "NV12", "NV21", "YU12", "YV12"}
)

# Linux videodev2.h, using the asm-generic ioctl encoding.
_CAPABILITY = Struct("=16s32s32sIII12x")
_QUERYCAP = (2 << 30) | (_CAPABILITY.size << 16) | (ord("V") << 8)
_VIDEO_CAPTURE = 0x00000001 | 0x00001000
_DEVICE_CAPS = 0x80000000


@dataclass(frozen=True, slots=True)
class CameraDevice:
    path: Path
    name: str


def _capture_name(node: Path) -> str | None:
    try:
        descriptor = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
        try:
            data = ioctl(descriptor, _QUERYCAP, bytes(_CAPABILITY.size))
        finally:
            os.close(descriptor)
    except OSError:
        return None
    _, card, _, _, capabilities, device_caps = _CAPABILITY.unpack(data)
    flags = device_caps if capabilities & _DEVICE_CAPS else capabilities
    if not flags & _VIDEO_CAPTURE:
        return None
    return (
        card.split(b"\0", 1)[0].decode("utf-8", errors="replace").strip() or node.name
    )


def list_camera_devices(dev_root: Path = Path("/dev")) -> tuple[CameraDevice, ...]:
    """Query image-capture nodes without starting streams or changing modes."""
    aliases: dict[Path, Path] = {}
    for folder in ("by-path", "by-id"):
        for alias in sorted((dev_root / "v4l" / folder).glob("*")):
            try:
                aliases.setdefault(alias.resolve(strict=True), alias)
            except (OSError, RuntimeError):
                continue

    devices = []
    for candidate in sorted(dev_root.glob("video[0-9]*")):
        try:
            node = _device_path(candidate)
        except ContractError:
            continue
        name = _capture_name(node)
        if name is not None:
            devices.append(CameraDevice(aliases.get(node, node), name))
    return tuple(devices)


@dataclass(frozen=True, slots=True)
class ControlReadback:
    name: str
    id: int
    kind: str
    minimum: int | None
    maximum: int | None
    step: int | None
    default: int | None
    value: int | None
    flags: tuple[str, ...]
    choices: tuple[tuple[int, str], ...] = ()


def control_editable(control: ControlReadback) -> bool:
    return (
        control.kind in {"int", "bool", "menu", "intmenu"}
        and control.value is not None
        and (control.kind not in {"menu", "intmenu"} or bool(control.choices))
        and not {
            "inactive",
            "disabled",
            "read-only",
            "write-only",
            "grabbed",
        }.intersection(control.flags)
    )


@dataclass(frozen=True, slots=True)
class CameraDiagnostics:
    device: str
    devices: tuple[str, ...]
    requested_size: Size | None
    image_size: Size
    pixel_format: str | None
    controls: tuple[ControlReadback, ...]
    camera_controls: CameraControls
    capture: SourceCapture | None
    stats: RawPreviewStats | None


@dataclass(frozen=True, slots=True)
class CameraPreset:
    device: str
    image_size: Size
    pixel_format: str
    controls: tuple[tuple[str, int], ...]

    def to_settings(self) -> str:
        return canonical_bytes(asdict(self)).decode("utf-8")

    @classmethod
    def from_settings(cls, data: str) -> "CameraPreset":
        try:
            value = strict_json(data.encode("utf-8"))
            device, size, pixel_format, entries = (
                value["device"],
                value["image_size"],
                value["pixel_format"],
                value["controls"],
            )
            if (
                not isinstance(device, str)
                or not device
                or not isinstance(size, list)
                or len(size) != 2
                or any(
                    type(dimension) is not int or dimension <= 0 for dimension in size
                )
                or not isinstance(pixel_format, str)
                or pixel_format not in _RAW_FORMATS
                or not isinstance(entries, list)
                or not entries
            ):
                raise ValueError("Invalid camera preset values.")
            controls: dict[str, int] = {}
            for name, setting in entries:
                if (
                    not isinstance(name, str)
                    or not re.fullmatch(r"\w+", name)
                    or type(setting) is not int
                    or name in controls
                ):
                    raise ValueError("Invalid camera preset control.")
                controls[name] = setting
            return cls(
                device, (size[0], size[1]), pixel_format, tuple(controls.items())
            )
        except (
            KeyError,
            TypeError,
            ValueError,
            RecursionError,
            OverflowError,
        ) as error:
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    "The saved camera preset is invalid. Save the settings again.",
                )
            ) from error


def parse_controls(output: str) -> tuple[ControlReadback, ...]:
    controls: list[ControlReadback] = []
    choices: list[tuple[int, str]] = []
    for line in output.splitlines():
        match = _CONTROL.fullmatch(line)
        if not match:
            item = _MENU_ITEM.fullmatch(line)
            if item and controls and controls[-1].kind in {"menu", "intmenu"}:
                choices.append((int(item[1]), item[2]))
            continue
        if choices:
            controls[-1] = replace(controls[-1], choices=tuple(choices))
            choices.clear()
        name, control_id, kind, attributes = match.groups()
        values = {
            key: int(value) for key, value in _INTEGER_ATTRIBUTE.findall(attributes)
        }
        flags = _FLAGS.search(attributes)
        controls.append(
            ControlReadback(
                name,
                int(control_id, 16),
                kind.strip(),
                values.get("min"),
                values.get("max"),
                values.get("step"),
                values.get("default"),
                values.get("value"),
                ()
                if flags is None
                else tuple(flag.strip() for flag in flags[1].split(",")),
            )
        )
    if choices:
        controls[-1] = replace(controls[-1], choices=tuple(choices))
    return tuple(controls)


def _controls(device: Path) -> tuple[ControlReadback, ...]:
    try:
        result = run(
            ["v4l2-ctl", "--device", str(device), "--list-ctrls-menus"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, TimeoutExpired):
        return ()
    return parse_controls(result.stdout) if result.returncode == 0 else ()


def _typed_controls(readbacks: tuple[ControlReadback, ...]) -> CameraControls:
    values = {
        record.id: record.value
        for record in readbacks
        if not {"inactive", "disabled", "write-only"}.intersection(record.flags)
    }

    def number(control_id: int) -> float | None:
        value = values.get(control_id)
        return None if value is None else float(value)

    def toggle(control_id: int) -> bool | None:
        value = values.get(control_id)
        return bool(value) if value in (0, 1) else None

    exposure_mode = values.get(_EXPOSURE_AUTO)
    return CameraControls(
        focus=number(_FOCUS),
        focus_auto=toggle(_FOCUS_AUTO),
        exposure=number(_EXPOSURE),
        exposure_auto=None if exposure_mode not in (0, 1, 2, 3) else exposure_mode != 1,
        gain=number(_GAIN),
        white_balance=number(_WHITE_BALANCE),
        white_balance_auto=toggle(_WHITE_BALANCE_AUTO),
    )


def _device_path(device: Path) -> Path:
    try:
        node = device.resolve(strict=True)
        if not stat.S_ISCHR(node.stat().st_mode) or not re.fullmatch(
            r"video[0-9]+", node.name
        ):
            raise OSError("Expected a V4L2 video character device.")
    except (OSError, RuntimeError) as error:
        raise _unavailable(device, "The V4L2 video device is unavailable.") from error
    return node


def _unavailable(device: Path, message: str) -> ContractError:
    return ContractError(
        diagnostic("CAMERA_UNAVAILABLE", "capture", message, artifact=str(device))
    )


class CameraStream(Protocol):
    """The stream operations needed by the diagnostics adapter."""

    def isOpened(self) -> bool: ...
    def get_properties(self) -> Mapping[str, object]: ...
    def capture(self) -> NDArray[np.integer | np.floating] | None: ...
    def close(self) -> None: ...


CameraFactory: TypeAlias = Callable[[Path, Size | None, bool], CameraStream]


def _integer(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _fourcc(value: object) -> str | None:
    number = _integer(value)
    if number is None or not 0 < number < 2**32:
        return None
    return number.to_bytes(4, "little").decode("ascii", errors="replace")


def _size(properties: Mapping[str, object], device: Path) -> Size:
    width = _integer(properties.get("width"))
    height = _integer(properties.get("height"))
    if width is None or height is None or width <= 0 or height <= 0:
        raise _unavailable(
            device, "The driver did not report a valid negotiated resolution."
        )
    return width, height


class _OpenCVStream:
    def __init__(
        self,
        device: Path,
        size: Size | None,
        capture: bool,
        *,
        preview_only: bool = False,
    ) -> None:
        self._camera = cv2.VideoCapture(str(device), cv2.CAP_V4L2)
        try:
            if self._camera.isOpened():
                if preview_only:
                    self._camera.set(
                        cv2.CAP_PROP_FOURCC, int.from_bytes(b"MJPG", "little")
                    )
                elif (
                    capture
                    and _fourcc(self._camera.get(cv2.CAP_PROP_FOURCC))
                    not in _RAW_FORMATS
                ):
                    self._camera.set(
                        cv2.CAP_PROP_FOURCC, int.from_bytes(b"YUYV", "little")
                    )
                if size is not None:
                    self._camera.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
                    self._camera.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
                if preview_only:
                    self._camera.set(cv2.CAP_PROP_BUFFERSIZE, 2)
                    self._camera.set(cv2.CAP_PROP_FPS, 30)
        except cv2.error:
            self._camera.release()
            raise

    def isOpened(self) -> bool:
        return self._camera.isOpened()

    def get_properties(self) -> Mapping[str, object]:
        return {
            "width": self._camera.get(cv2.CAP_PROP_FRAME_WIDTH),
            "height": self._camera.get(cv2.CAP_PROP_FRAME_HEIGHT),
            "fourcc": self._camera.get(cv2.CAP_PROP_FOURCC),
            "backend_name": "V4L2",
        }

    def capture(self) -> NDArray[np.integer | np.floating] | None:
        ok, pixels = self._camera.read()
        return pixels if ok else None

    def close(self) -> None:
        self._camera.release()


def _negotiate(
    camera: CameraStream,
    device: Path,
    requested_size: Size | None,
    capture: bool,
    *,
    preview_only: bool = False,
) -> tuple[Size, str | None]:
    if not camera.isOpened():
        raise _unavailable(device, "Could not open the V4L2 capture device.")
    properties = camera.get_properties()
    if properties.get("backend_name") != "V4L2":
        raise _unavailable(device, "The camera stream did not use the V4L2 backend.")
    size = _size(properties, device)
    if requested_size is not None and size != requested_size:
        raise _unavailable(
            device, f"The camera negotiated {size}, requested {requested_size}."
        )
    pixel_format = _fourcc(properties.get("fourcc"))
    if preview_only and pixel_format != "MJPG":
        raise _unavailable(device, "Could not negotiate MJPG for fast preview.")
    if capture and not preview_only and pixel_format not in _RAW_FORMATS:
        raise _unavailable(device, "Could not negotiate an uncompressed camera mode.")
    return size, pixel_format


def _read_pixels(
    camera: CameraStream, device: Path, size: Size
) -> NDArray[np.integer | np.floating]:
    pixels = camera.capture()
    if pixels is None or pixels.shape[:2] != (size[1], size[0]):
        raise _unavailable(device, "The read failed or the frame size changed.")
    return pixels


@dataclass(frozen=True, slots=True)
class CameraPreview:
    image_size: Size
    gray8: bytes


class LiveCamera:
    """One acquisition session. Open, read and close on the same worker."""

    def __init__(
        self,
        device: Path,
        requested_size: Size | None,
        open_camera: CameraFactory | None,
        *,
        preview_only: bool = False,
    ) -> None:
        node = _device_path(device)
        try:
            camera = (
                _OpenCVStream(node, requested_size, True, preview_only=True)
                if preview_only and open_camera is None
                else (_OpenCVStream if open_camera is None else open_camera)(
                    node, requested_size, True
                )
            )
            try:
                self.image_size, self.pixel_format = _negotiate(
                    camera, device, requested_size, True, preview_only=preview_only
                )
            except BaseException:
                camera.close()
                raise
        except (cv2.error, OSError) as error:
            raise _unavailable(
                device, "Could not open the V4L2 capture device."
            ) from error
        self.device = device
        self.preview_only = preview_only
        self.session_id = uuid4().hex
        self._camera: CameraStream | None = camera

    def control_readbacks(self) -> tuple[ControlReadback, ...]:
        return _controls(_device_path(self.device))

    def setup(self) -> CameraDiagnostics:
        readbacks = self.control_readbacks()
        return CameraDiagnostics(
            str(self.device),
            (),
            self.image_size,
            self.image_size,
            self.pixel_format,
            readbacks,
            _typed_controls(readbacks),
            None,
            None,
        )

    def save_preset(self) -> CameraPreset:
        if self.preview_only or self.pixel_format is None:
            raise _unavailable(
                self.device,
                "Start an uncompressed measurement session to save a camera preset.",
            )
        setup = self.setup()
        if any(
            value is True
            for name, value in asdict(setup.camera_controls).items()
            if name.endswith("_auto")
        ):
            raise _unavailable(
                self.device,
                "Set autofocus, auto exposure and auto white balance to manual before saving a preset.",
            )
        controls = tuple(
            (control.name, control.value)
            for control in setup.controls
            if control.value is not None and control_editable(control)
        )
        if not controls:
            raise _unavailable(
                self.device, "The camera has no adjustable controls available to save."
            )
        return CameraPreset(
            str(self.device), self.image_size, self.pixel_format, controls
        )

    def apply_preset(self, preset: CameraPreset) -> CameraDiagnostics:
        if self.preview_only or (
            preset.device,
            preset.image_size,
            preset.pixel_format,
        ) != (str(self.device), self.image_size, self.pixel_format):
            raise _unavailable(
                self.device,
                "This preset belongs to a different camera or capture mode.",
            )
        controls = dict(preset.controls)
        setup = self.setup()
        before = {control.name: control.value for control in setup.controls}
        manual_values = {_FOCUS_AUTO: 0, _EXPOSURE_AUTO: 1, _WHITE_BALANCE_AUTO: 0}
        auto_names = {
            control.name: manual_values[control.id]
            for control in setup.controls
            if control.id in manual_values
        }
        if any(
            name in controls and controls[name] != manual
            for name, manual in auto_names.items()
        ):
            raise _unavailable(
                self.device,
                "Camera presets require fixed focus, exposure and white balance.",
            )
        modes = {
            name: value
            for name, value in controls.items()
            if name in auto_names and before.get(name) != value
        }
        if modes:
            setup = self.set_controls(modes)
        effective = {control.name: control.value for control in setup.controls}
        remaining = {
            name: value
            for name, value in controls.items()
            if effective.get(name) != value
        }
        if remaining:
            setup = self.set_controls(remaining)
        if modes or remaining:
            for _ in range(3):
                try:
                    self._read()
                except (cv2.error, OSError) as error:
                    raise _unavailable(
                        self.device,
                        "Could not read fresh frames after applying the preset.",
                    ) from error
            setup = self.setup()
            verified = {control.name: control.value for control in setup.controls}
            if any(verified.get(name) != value for name, value in controls.items()):
                raise _unavailable(
                    self.device,
                    "The preset values did not remain fixed after the stream settled.",
                )
        return setup

    def set_controls(self, changes: Mapping[str, int]) -> CameraDiagnostics:
        available = {control.name: control for control in self.control_readbacks()}
        for name, value in changes.items():
            control = available.get(name)
            minimum: int | None
            maximum: int | None
            if control is not None and control.kind == "bool":
                minimum, maximum = 0, 1
            else:
                minimum = None if control is None else control.minimum
                maximum = None if control is None else control.maximum
            if (
                control is None
                or not re.fullmatch(r"\w+", name)
                or not control_editable(control)
                or minimum is None
                or maximum is None
                or type(value) is not int
                or not minimum <= value <= maximum
                or (value - minimum) % (control.step or 1)
                or (control.choices and value not in dict(control.choices))
            ):
                raise _unavailable(
                    self.device,
                    f"The driver does not accept the requested value for {name}.",
                )
        if changes:
            # Even a failed driver write can change part of a multi-control request.
            self.session_id = uuid4().hex
            node = _device_path(self.device)
            for name, value in changes.items():
                try:
                    result = run(
                        [
                            "v4l2-ctl",
                            "--device",
                            str(node),
                            "--set-ctrl",
                            f"{name}={value}",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )
                    if result.returncode:
                        raise OSError(
                            result.stderr.strip() or "The camera rejected the setting."
                        )
                except (OSError, TimeoutExpired) as error:
                    raise _unavailable(
                        self.device, f"Could not set {name.replace('_', ' ')}: {error}"
                    ) from error
        setup = self.setup()
        effective = {control.name: control.value for control in setup.controls}
        for name, value in changes.items():
            if effective.get(name) != value:
                raise _unavailable(
                    self.device,
                    f"The driver did not read back the requested {name.replace('_', ' ')} value.",
                )
        return setup

    def _read(self) -> NDArray[np.integer | np.floating]:
        if self._camera is None:
            raise _unavailable(self.device, "The camera session is closed.")
        return _read_pixels(self._camera, self.device, self.image_size)

    def preview(self) -> CameraPreview:
        try:
            return CameraPreview(self.image_size, grayscale8(self._read()).tobytes())
        except (cv2.error, OSError, ValueError) as error:
            raise _unavailable(
                self.device, "Could not read the camera preview."
            ) from error

    def capture(self) -> SourceCapture:
        if self.preview_only:
            raise ContractError(
                diagnostic(
                    "SETUP_NOT_CONFIRMED",
                    "capture",
                    "Start an uncompressed measurement session before capturing an image.",
                )
            )
        try:
            pixels = self._read()
            return snapshot_camera(
                pixels, source_id=str(self.device), captured_at=datetime.now(UTC)
            )
        except (cv2.error, OSError) as error:
            raise _unavailable(self.device, "Could not read a camera image.") from error

    def close(self) -> None:
        if self._camera is not None:
            camera, self._camera = self._camera, None
            camera.close()


def inspect_camera(
    device: Path,
    *,
    requested_size: Size | None,
    capture: bool,
    clock: Callable[[], datetime],
    open_camera: CameraFactory | None = None,
) -> tuple[CameraDiagnostics, tuple[Diagnostic, ...]]:
    node = _device_path(device)
    factory = _OpenCVStream if open_camera is None else open_camera
    try:
        camera = factory(node, requested_size, capture)
        try:
            size, pixel_format = _negotiate(camera, device, requested_size, capture)
            snapshot = None
            if capture:
                pixels = _read_pixels(camera, device, size)
                acquired_at = clock()
                if acquired_at.utcoffset() is None:
                    raise ValueError(
                        "Camera acquisition requires a timezone-aware clock."
                    )
                snapshot = snapshot_camera(
                    pixels, source_id=str(device), captured_at=acquired_at
                )
            readbacks = _controls(node)
        finally:
            camera.close()
    except (cv2.error, OSError) as error:
        raise _unavailable(device, "The V4L2 capture operation failed.") from error

    typed_controls = _typed_controls(readbacks)
    diagnostics = []
    for field in CameraControls.__dataclass_fields__:
        if getattr(typed_controls, field) is None:
            diagnostics.append(
                diagnostic(
                    "CONTROL_UNKNOWN",
                    "capture",
                    f"Camera control {field} is unknown.",
                    pointer=f"/camera_controls/{field}",
                    artifact=str(device),
                )
            )
    stats = raw_preview_stats(snapshot.frame) if snapshot is not None else None
    if stats is not None and (
        stats.empty_panel_uniformity is None
        or stats.empty_panel_uniformity > 0.10
        or not 230 <= stats.median <= 250
    ):
        message = (
            "Zero median prevents an empty-panel uniformity measurement."
            if stats.empty_panel_uniformity is None
            else "The raw full-frame statistics are outside the recommended empty-panel range."
        )
        diagnostics.append(
            diagnostic("EXPOSURE_WARNING", "capture", message, artifact=str(device))
        )
    inspection = CameraDiagnostics(
        str(device),
        tuple(sorted(map(str, Path("/dev").glob("video[0-9]*")))),
        requested_size,
        size,
        pixel_format,
        readbacks,
        typed_controls,
        snapshot,
        stats,
    )
    return inspection, tuple(diagnostics)
