"""ChArUco identification and measured board coordinates."""

from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray

from datumtrace.capture.model import Frame
from datumtrace.diagnostics import ContractError, diagnostic

Points = NDArray[np.float64]
MIN_CORNERS = 12


def board_dictionaries() -> tuple[str, ...]:
    return tuple(
        name
        for name in dir(cv2.aruco)
        if name.startswith("DICT_") and type(getattr(cv2.aruco, name)) is int
    )


@dataclass(frozen=True, slots=True)
class Board:
    squares_x: int
    squares_y: int
    square_x_mm: float
    square_y_mm: float
    marker_mm: float
    dictionary: str
    measurement_id: str


@dataclass(frozen=True, slots=True, eq=False)
class Correspondences:
    ids: tuple[int, ...]
    object_points: Points
    pixels: Points


class CharucoTarget:
    def __init__(self, board: Board) -> None:
        dictionary_id = getattr(cv2.aruco, board.dictionary, None)
        if not board.dictionary.startswith("DICT_") or type(dictionary_id) is not int:
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    "Unknown ArUco dictionary.",
                    pointer="/board/dictionary",
                )
            )
        dictionary = cv2.aruco.getPredefinedDictionary(dictionary_id)
        corner_count = (board.squares_x - 1) * (board.squares_y - 1)
        if (
            corner_count < MIN_CORNERS
            or board.squares_x * board.squares_y // 2 > dictionary.bytesList.shape[0]
        ):
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    "Board grid and dictionary cannot supply the required corners.",
                    pointer="/board",
                )
            )
        pitch = min(board.square_x_mm, board.square_y_mm)
        try:
            target = cv2.aruco.CharucoBoard(
                (board.squares_x, board.squares_y), pitch, board.marker_mm, dictionary
            )
            target.setLegacyPattern(False)
            self._detector = cv2.aruco.CharucoDetector(target)
        except cv2.error as error:
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA",
                    "project",
                    "Could not construct the declared ChArUco board.",
                    pointer="/board",
                )
            ) from error

        # OpenCV supplies the corner-ID lookup in detector coordinates. Apply
        # the two measured pitches only after recovering its integer grid.
        nominal = np.asarray(target.getChessboardCorners(), dtype=np.float64)
        grid = np.rint(nominal[:, :2] / pitch)
        self._points = np.column_stack(
            (
                grid[:, 0] * board.square_x_mm,
                (board.squares_y - grid[:, 1]) * board.square_y_mm,
                np.zeros(len(grid), dtype=np.float64),
            )
        )
        self._points.setflags(write=False)

    def match(
        self, ids: NDArray[np.integer | np.floating], corners: Points
    ) -> Correspondences | None:
        """Return sorted, owned correspondences for a valid set of corner IDs."""
        ids = ids.reshape(-1)
        if not np.issubdtype(ids.dtype, np.integer) or corners.size != 2 * len(ids):
            return None
        corners = np.asarray(corners, dtype=np.float64).reshape(-1, 2)
        if (
            len(ids) < MIN_CORNERS
            or not np.isfinite(corners).all()
            or len(np.unique(ids)) != len(ids)
            or np.any(ids < 0)
            or np.any(ids >= len(self._points))
        ):
            return None
        order = np.argsort(ids)
        sorted_ids = ids[order].astype(np.intp)
        measured = self._points[sorted_ids]
        pixels = corners[order]
        measured.setflags(write=False)
        pixels.setflags(write=False)
        return Correspondences(tuple(map(int, sorted_ids)), measured, pixels)

    def detect(self, frame: Frame) -> Correspondences | None:
        width, height = frame.image_size
        gray = np.frombuffer(frame.gray8, dtype=np.uint8).reshape((height, width))
        corners, ids, _, _ = self._detector.detectBoard(gray)
        if ids is None or corners is None:
            return None
        return self.match(ids, corners.astype(np.float64))
