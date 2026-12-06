"""Scale-independent projective transforms in float64."""

import numpy as np
from numpy.typing import NDArray

Points = NDArray[np.float64]


def canonical_matrix(matrix: Points) -> Points:
    pivot = matrix.flat[int(np.argmax(np.abs(matrix)))]
    if not np.all(np.isfinite(matrix)) or pivot == 0:
        raise ValueError("Invalid homography coefficients.")
    return matrix / pivot


def project_points(matrix: Points, points: Points, *, connected: bool = True) -> Points:
    """Project points and reject poles on a connected path or convex footprint."""
    matrix = canonical_matrix(matrix)
    homogeneous = np.column_stack((points, np.ones(len(points))))
    projected = homogeneous @ matrix.T
    weights = projected[:, 2]
    scale = np.abs(homogeneous) @ np.abs(matrix[2])
    if (
        not np.isfinite(projected).all()
        or not np.isfinite(scale).all()
        or np.any(np.abs(weights) <= 1e-12 * scale)
        or (connected and np.any(weights > 0) and np.any(weights < 0))
    ):
        raise ValueError("The projection is nonfinite or crosses a projective pole.")
    result = projected[:, :2] / weights[:, None]
    if not np.isfinite(result).all():
        raise ValueError("The projected points are nonfinite.")
    return result
