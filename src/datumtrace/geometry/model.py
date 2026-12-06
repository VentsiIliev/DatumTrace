"""Immutable geometry values shared by the application and presentation layers."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, floor, isfinite
from typing import Literal, cast

from datumtrace.diagnostics import ContractError, diagnostic
from datumtrace.project.wire import (
    Digest,
    JsonObject,
    Slot,
    WireDocument,
    encode_document,
)

Size = tuple[int, int]
PointPx = tuple[float, float]


@dataclass(frozen=True, slots=True)
class WorkArea:
    enabled: bool
    coordinate_frame: Literal["undistorted_image_px"]
    image_size: Size
    selection_mode: Literal["rectangle", "quadrilateral"]
    vertices_px: tuple[PointPx, PointPx, PointPx, PointPx]
    boundary_margin_px: int = 10
    imaging_signature: Digest | None = None
    pose_id: str | None = None

    @classmethod
    def create(
        cls,
        *,
        enabled: bool,
        coordinate_frame: Literal["undistorted_image_px"] = "undistorted_image_px",
        image_size: Size,
        vertices_px: tuple[PointPx, PointPx, PointPx, PointPx],
        selection_mode: Literal["rectangle", "quadrilateral"] = "quadrilateral",
        boundary_margin_px: int = 10,
        imaging_signature: Digest | None = None,
        pose_id: str | None = None,
    ) -> WorkArea:
        """Validate and canonicalize an undistorted pixel selection."""
        try:
            width, height = image_size
            if coordinate_frame != "undistorted_image_px":
                raise ValueError("Work Area coordinates must be undistorted_image_px.")
            if (
                type(width) is not int
                or type(height) is not int
                or min(width, height) < 1
            ):
                raise ValueError("Image size must contain positive integers.")
            if type(boundary_margin_px) is not int or boundary_margin_px < 0:
                raise ValueError("Boundary margin must be a nonnegative integer.")
            if selection_mode not in ("rectangle", "quadrilateral"):
                raise ValueError("Unknown Work Area selection mode.")
            points = cast(
                tuple[PointPx, PointPx, PointPx, PointPx],
                tuple((float(x), float(y)) for x, y in vertices_px),
            )
            if len(points) != 4 or any(not isfinite(c) for p in points for c in p):
                raise ValueError("Work Area requires four finite pixel vertices.")
            if len(set(points)) != 4:
                raise ValueError("Work Area vertices must be distinct.")
            if any(
                not (-0.5 <= x <= width - 0.5 and -0.5 <= y <= height - 0.5)
                for x, y in points
            ):
                raise ValueError(
                    "Work Area vertices must lie inside pixel-edge bounds."
                )
            area2 = sum(
                x1 * y2 - x2 * y1
                for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1])
            )
            if area2 == 0:
                raise ValueError("Work Area must have nonzero area.")
            if area2 < 0:
                points = cast(
                    tuple[PointPx, PointPx, PointPx, PointPx], tuple(reversed(points))
                )
            points = cast(
                tuple[PointPx, PointPx, PointPx, PointPx],
                tuple(points[(points.index(min(points)) + i) % 4] for i in range(4)),
            )
            edges = tuple(
                (
                    points[(i + 1) % 4][0] - points[i][0],
                    points[(i + 1) % 4][1] - points[i][1],
                )
                for i in range(4)
            )
            turns = tuple(
                edges[i][0] * edges[(i + 1) % 4][1]
                - edges[i][1] * edges[(i + 1) % 4][0]
                for i in range(4)
            )
            if any(turn <= 0 for turn in turns):
                raise ValueError(
                    "Work Area must be strictly convex and non-self-intersecting."
                )
            is_rectangle = all(dx == 0 or dy == 0 for dx, dy in edges)
            if selection_mode == "rectangle" and not is_rectangle:
                raise ValueError("Rectangle selection must have axis-aligned edges.")
            if not enabled and set(points) != {
                (-0.5, -0.5),
                (width - 0.5, -0.5),
                (width - 0.5, height - 0.5),
                (-0.5, height - 0.5),
            }:
                raise ValueError("A disabled Work Area must represent the full image.")
            # At least one integer pixel center must survive exact Euclidean
            # erosion by the boundary margin and the image edge.
            import numpy as np

            x0, x1 = (
                max(0, ceil(min(x for x, _ in points))),
                min(width, floor(max(x for x, _ in points)) + 1),
            )
            y0, y1 = (
                max(0, ceil(min(y for _, y in points))),
                min(height, floor(max(y for _, y in points)) + 1),
            )
            yy, xx = np.mgrid[y0:y1, x0:x1]
            inside = np.ones(xx.shape, dtype=np.bool_)
            distance = np.full(xx.shape, np.inf, dtype=np.float64)
            for index, (ax, ay) in enumerate(points):
                bx, by = points[(index + 1) % 4]
                inside &= (bx - ax) * (yy - ay) - (by - ay) * (xx - ax) >= 0
                edge_x, edge_y = bx - ax, by - ay
                length2 = edge_x * edge_x + edge_y * edge_y
                t = np.clip(
                    ((xx - ax) * edge_x + (yy - ay) * edge_y) / length2, 0.0, 1.0
                )
                distance = np.minimum(
                    distance, np.hypot(xx - (ax + t * edge_x), yy - (ay + t * edge_y))
                )
            image_distance = np.minimum.reduce(
                (xx + 0.5, width - 0.5 - xx, yy + 0.5, height - 0.5 - yy)
            )
            if not np.any(
                inside
                & (distance > boundary_margin_px)
                & (image_distance > boundary_margin_px)
            ):
                raise ValueError("Boundary margin leaves no usable pixel centers.")
            if imaging_signature is not None and (
                len(imaging_signature) != 64
                or any(c not in "0123456789abcdef" for c in imaging_signature)
            ):
                raise ValueError(
                    "Imaging signature must be a lowercase SHA-256 digest."
                )
            if pose_id is not None and (not isinstance(pose_id, str) or not pose_id):
                raise ValueError("Pose identity must be a nonempty string.")
            return cls(
                enabled,
                "undistorted_image_px",
                (width, height),
                selection_mode,
                points,
                boundary_margin_px,
                imaging_signature,
                pose_id,
            )
        except (TypeError, ValueError, OverflowError) as error:
            raise ContractError(
                diagnostic("INVALID_WORK_AREA", "vision", str(error))
            ) from error

    @classmethod
    def full_frame(
        cls,
        image_size: Size,
        *,
        boundary_margin_px: int = 10,
        imaging_signature: Digest | None = None,
        pose_id: str | None = None,
    ) -> WorkArea:
        width, height = image_size
        return cls.create(
            enabled=False,
            image_size=image_size,
            selection_mode="rectangle",
            vertices_px=(
                (-0.5, -0.5),
                (width - 0.5, -0.5),
                (width - 0.5, height - 0.5),
                (-0.5, height - 0.5),
            ),
            boundary_margin_px=boundary_margin_px,
            imaging_signature=imaging_signature,
            pose_id=pose_id,
        )

    def as_dict(self) -> JsonObject:
        return {
            "schema": 1,
            "enabled": self.enabled,
            "coordinate_frame": self.coordinate_frame,
            "image_size": list(self.image_size),
            "selection_mode": self.selection_mode,
            "vertices_px": [list(point) for point in self.vertices_px],
            "boundary_margin_px": self.boundary_margin_px,
            "imaging_signature": self.imaging_signature,
            "pose_id": self.pose_id,
        }

    def to_document(self) -> WireDocument:
        return encode_document(Slot.WORK_AREA, self.as_dict())

    @classmethod
    def from_document(cls, document: WireDocument) -> WorkArea:
        if document.slot is not Slot.WORK_AREA:
            raise ContractError(
                diagnostic(
                    "INVALID_SCHEMA", "project", "Expected a Work Area document."
                )
            )
        values = document.as_dict()
        return cls.create(
            enabled=values["enabled"],
            coordinate_frame=values["coordinate_frame"],
            image_size=tuple(values["image_size"]),
            selection_mode=values["selection_mode"],
            vertices_px=cast(
                tuple[PointPx, PointPx, PointPx, PointPx],
                tuple(tuple(point) for point in values["vertices_px"]),
            ),
            boundary_margin_px=values["boundary_margin_px"],
            imaging_signature=values["imaging_signature"],
            pose_id=values["pose_id"],
        )
