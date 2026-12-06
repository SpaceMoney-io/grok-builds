"""Orthographic visual hull.

Front, side, and back masks are carved into a voxel grid and meshed with
marching cubes. This is a classical reconstruction, not a learned model: it
recovers the silhouette and misses concavities that no view shows. It runs on
CPU without weights, which is why it is the default.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import trimesh
from PIL import Image

from photo_to_print.errors import BuildError


@dataclass
class Reconstruction:
    mesh: trimesh.Trimesh
    warnings: list[str] = field(default_factory=list)
    name: str = "visual_hull"


def foreground_mask(image: Image.Image, grid: int) -> np.ndarray:
    """Return a (grid, grid) bool mask, row 0 at the bottom, column 0 at the left."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    if rgb.size == 0:
        raise BuildError("A view image was empty.")
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]], axis=0)
    background = np.median(border, axis=0)
    delta = np.abs(rgb - background).sum(axis=2)
    mask = delta > 36
    resized = Image.fromarray((mask.astype(np.uint8) * 255), mode="L").resize(
        (grid, grid), Image.Resampling.BOX
    )
    # Image row 0 is the top. Flip so index 0 is low Z.
    return np.flipud(np.asarray(resized) > 127)


def _assume_side(front: np.ndarray) -> tuple[np.ndarray, str]:
    occupied_columns = np.flatnonzero(front.any(axis=0))
    occupied_rows = front.any(axis=1)
    if len(occupied_columns) == 0:
        raise BuildError("The front view has no foreground.")
    width = int(occupied_columns[-1] - occupied_columns[0] + 1)
    depth = max(2, int(round(width * 0.6)))
    start = max(0, (front.shape[1] - depth) // 2)
    side = np.zeros_like(front)
    side[occupied_rows, start : start + depth] = True
    return side, "No side view was available, so depth was assumed to be 60% of the width."


def carve(views: dict[str, Image.Image], grid: int = 64) -> tuple[np.ndarray, list[str]]:
    if "front" not in views:
        raise BuildError("A front view is required to reconstruct a volume.")
    warnings: list[str] = []
    front = foreground_mask(views["front"], grid)
    if int(front.sum()) < 4:
        raise BuildError("The front view has no separable foreground. Use a plain background.")
    if front.mean() > 0.92:
        warnings.append("The front view is almost entirely foreground, so the background guess may be wrong.")
    if "side" in views:
        side = foreground_mask(views["side"], grid)
    else:
        side, warning = _assume_side(front)
        warnings.append(warning)
    occupancy = np.ones((grid, grid, grid), dtype=bool)
    occupancy &= front.T[:, None, :]
    occupancy &= side.T[None, :, :]
    if "back" in views:
        back = foreground_mask(views["back"], grid)
        occupancy &= back.T[:, None, :]
    if not occupancy.any():
        raise BuildError("The views do not overlap, so there is no volume to print.")
    for name, mask in ("front", front), ("side", side):
        if mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any():
            warnings.append(f"The {name} view touches the image edge, so the object may be cropped.")
    return occupancy, warnings


def mesh_from_occupancy(occupancy: np.ndarray) -> trimesh.Trimesh:
    mesh = trimesh.voxel.ops.matrix_to_marching_cubes(occupancy, pitch=1.0)
    if len(mesh.faces) == 0:
        raise BuildError("Marching cubes produced an empty mesh.")
    return mesh


def reconstruct_views(views: dict[str, Image.Image], grid: int = 64) -> Reconstruction:
    occupancy, warnings = carve(views, grid)
    if "three_quarter" in views:
        warnings.append(
            "The three-quarter view is kept for inspection and for learned backends. "
            "The visual hull uses the orthographic front, side, and back views only."
        )
    return Reconstruction(mesh=mesh_from_occupancy(occupancy), warnings=warnings, name="visual_hull")
