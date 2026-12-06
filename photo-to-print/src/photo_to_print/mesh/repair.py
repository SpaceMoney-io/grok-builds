"""Make a mesh solid enough to print: watertight, outward normals, sitting on Z=0."""

from __future__ import annotations

import numpy as np
import trimesh
from trimesh.geometry import align_vectors

from photo_to_print.errors import BuildError


def load_mesh(path) -> trimesh.Trimesh:
    loaded = trimesh.load(path, force="mesh", process=False)
    if isinstance(loaded, trimesh.Scene):
        loaded = loaded.to_geometry()
    if not isinstance(loaded, trimesh.Trimesh):
        raise BuildError(f"Could not read a triangle mesh from {path}")
    return loaded


def _cleanup(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    mesh.merge_vertices()
    mesh.update_faces(mesh.unique_faces())
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(mesh, multibody=True)
    trimesh.repair.fill_holes(mesh)
    if float(mesh.volume) < 0:
        mesh.invert()
    return mesh


def _voxel_rebuild(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    extent = float(np.max(mesh.extents))
    if extent <= 0 or len(mesh.faces) == 0:
        raise BuildError("The mesh has no area to repair.")
    pitch = extent / 80.0
    voxels = mesh.voxelized(pitch).fill()
    rebuilt = voxels.marching_cubes
    return _cleanup(rebuilt)


def repair_mesh(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Return a copy that is watertight when the input can be closed or voxelized."""
    mesh = _cleanup(mesh.copy())
    if mesh.is_watertight and float(mesh.volume) > 0:
        return mesh
    rebuilt = _voxel_rebuild(mesh)
    if not rebuilt.is_watertight or float(rebuilt.volume) <= 0:
        raise BuildError("The mesh is still not a closed solid after repair.")
    return rebuilt


def seat_on_bed(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Center X/Y and drop the lowest point onto Z=0. Does not rotate."""
    center = mesh.bounds.mean(axis=0)
    mesh.apply_translation([-float(center[0]), -float(center[1]), -float(mesh.bounds[0, 2])])
    return mesh


def has_flat_base(mesh: trimesh.Trimesh, min_fraction: float = 0.04) -> bool:
    if mesh.area <= 0 or len(mesh.faces) == 0:
        return False
    band = max(0.6, 0.01 * float(mesh.extents[2] or 1.0))
    centers = mesh.triangles_center
    normals = mesh.face_normals
    contact = (centers[:, 2] <= band) & (normals[:, 2] < -0.85)
    return float(mesh.area_faces[contact].sum()) / float(mesh.area) >= min_fraction


def _clusters(mesh: trimesh.Trimesh) -> list[np.ndarray]:
    normals = np.asarray(mesh.face_normals, dtype=float)
    areas = np.asarray(mesh.area_faces, dtype=float)
    buckets: dict[tuple[float, float, float], float] = {}
    for normal, area in zip(np.round(normals, 2), areas):
        key = (float(normal[0]), float(normal[1]), float(normal[2]))
        buckets[key] = buckets.get(key, 0.0) + float(area)
    ordered = sorted(buckets.items(), key=lambda item: -item[1])
    return [np.array(key, dtype=float) for key, _area in ordered[:8] if np.linalg.norm(key) > 1e-8]


def orient_flat_base(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Rotate so a large flat region faces down and the long axis stays upright when it can.

    Faces are clustered by normal. Each cluster is tried as the bed-facing direction.
    A candidate that lays a tall part on its side scores lower than one that keeps
    the height axis vertical, so a figurine stays standing when its base is flat enough.
    """
    source = mesh.copy()
    candidates = _clusters(source)
    for axis in ((0, 0, -1), (0, 0, 1), (0, -1, 0), (0, 1, 0), (-1, 0, 0), (1, 0, 0)):
        candidates.append(np.array(axis, dtype=float))
    best: trimesh.Trimesh | None = None
    best_score = -1.0
    down = np.array([0.0, 0.0, -1.0])
    for normal in candidates:
        length = float(np.linalg.norm(normal))
        if length < 1e-8:
            continue
        trial = source.copy()
        trial.apply_transform(align_vectors(normal / length, down))
        seat_on_bed(trial)
        if trial.area <= 0:
            continue
        height = float(trial.extents[2] or 1.0)
        band = max(0.6, 0.01 * height)
        centers = trial.triangles_center
        normals = trial.face_normals
        contact = (centers[:, 2] <= band) & (normals[:, 2] < -0.85)
        contact_area = float(trial.area_faces[contact].sum())
        longest = float(np.max(trial.extents))
        standing = 1.0 if height >= longest * 0.9 else 0.2
        score = contact_area * standing
        if score > best_score:
            best_score = score
            best = trial
    if best is None:
        return seat_on_bed(source)
    return best
