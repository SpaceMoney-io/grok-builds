"""Print warnings: thin walls, steep overhangs, bed fit, and PLA mass from the mesh volume."""

from __future__ import annotations

import math

import numpy as np
import trimesh

from photo_to_print.config import Settings
from photo_to_print.spec import PartSpec, anchor_dimension


def _sample_wall_thickness(mesh: trimesh.Trimesh, samples: int = 240) -> float | None:
    """Minimum local thickness by casting a ray inward from face centroids.

    A hit counts only when it strikes a face whose normal faces the ray, which
    is the opposite wall. Grazing hits on a neighboring face are ignored.
    The build-plate face is not a wall.
    """
    count = len(mesh.faces)
    if count == 0:
        return None
    indices = np.linspace(0, count - 1, num=min(samples, count), dtype=int)
    normals = np.asarray(mesh.face_normals[indices], dtype=float)
    origins = np.asarray(mesh.triangles_center[indices], dtype=float)
    norms = np.linalg.norm(normals, axis=1)
    keep = norms > 1e-8
    # Skip faces that already lie on the bed; their inward ray measures height, not a wall.
    keep &= ~((origins[:, 2] <= 0.6) & (normals[:, 2] < -0.7))
    normals = normals[keep]
    origins = origins[keep]
    if len(origins) == 0:
        return None
    normals = normals / np.linalg.norm(normals, axis=1, keepdims=True)
    epsilon = max(float(np.max(mesh.extents)) * 1e-3, 1e-3)
    start = origins - normals * epsilon
    locations, ray_index, face_index = mesh.ray.intersects_location(
        start, -normals, multiple_hits=False
    )
    if len(locations) == 0:
        return None
    hit_normals = np.asarray(mesh.face_normals[face_index], dtype=float)
    directions = -normals[ray_index]
    alignment = np.einsum("ij,ij->i", hit_normals, directions)
    valid = alignment > 0.7
    if not np.any(valid):
        return None
    distance = np.linalg.norm(locations[valid] - start[ray_index][valid], axis=1) + epsilon
    return float(np.min(distance))


def _overhang_fraction(mesh: trimesh.Trimesh, limit_deg: float) -> float:
    """Area fraction of faces steeper than `limit_deg` past vertical, ignoring the bed.

    0° is a vertical wall. 90° is a face pointing straight down. The base sitting
    on Z=0 is supported by the bed and is not counted.
    """
    if mesh.area <= 0:
        return 0.0
    normals = np.asarray(mesh.face_normals, dtype=float)
    areas = np.asarray(mesh.area_faces, dtype=float)
    centers = np.asarray(mesh.triangles_center, dtype=float)
    # Angle from +Z. A downward 45° overhang is 135° from +Z, normal_z = -sqrt(2)/2.
    threshold = -math.cos(math.radians(limit_deg))
    band = max(0.6, 0.01 * float(mesh.extents[2] or 1.0))
    on_bed = (centers[:, 2] <= band) & (normals[:, 2] < -0.5)
    overhanging = (normals[:, 2] < threshold) & ~on_bed
    if mesh.area <= 0:
        return 0.0
    return float(areas[overhanging].sum()) / float(mesh.area)


def scale_to_anchor(mesh: trimesh.Trimesh, spec: PartSpec) -> list[str]:
    anchor = anchor_dimension(spec)
    if anchor is None:
        return ["No dimension was available, so the mesh was not scaled to a real-world size."]
    height = float(mesh.extents[2])
    if height <= 1e-6:
        return ["The mesh has no height, so it was not scaled."]
    factor = float(anchor.value_mm) / height
    mesh.apply_scale(factor)
    return [
        f"Scaled uniformly by {factor:.3f} so the height matches {anchor.name} = {anchor.value_mm:.2f} mm. "
        "Width and depth follow the reconstruction."
    ]


def match_overall_size(mesh: trimesh.Trimesh, spec: PartSpec) -> list[str]:
    """Uniform-scale a mechanical mesh when every overall axis agrees it is off."""
    axes = {"overall_x": 0, "overall_y": 1, "overall_z": 2}
    ratios: list[tuple[str, float, float, float]] = []
    for item in spec.dimensions:
        index = axes.get(item.role)
        if index is None:
            continue
        extent = float(mesh.extents[index])
        if extent <= 1e-6 or item.value_mm <= 0:
            continue
        ratios.append((item.role, item.value_mm / extent, item.value_mm, extent))
    if not ratios:
        return []
    values = [item[1] for item in ratios]
    if max(values) / min(values) > 1.15:
        detail = ", ".join(
            f"{role} is {extent:.1f} mm in the model and {target:.1f} mm confirmed"
            for role, _ratio, target, extent in ratios
        )
        return [f"Did not auto-scale because the overall axes disagree ({detail})."]
    scale = float(np.median(values))
    if abs(scale - 1.0) <= 0.03:
        return []
    mesh.apply_scale(scale)
    return [f"Scaled the mesh uniformly by {scale:.3f} to match the confirmed overall size. The STEP file is the unscaled solid."]


def analyze_print(mesh: trimesh.Trimesh, settings: Settings, spec: PartSpec) -> dict:
    extents = [float(v) for v in mesh.extents]
    bed = [float(v) for v in settings.bed_mm]
    fits = all(extents[i] <= bed[i] + 1e-6 for i in range(3))
    fits_rotated = extents[1] <= bed[0] + 1e-6 and extents[0] <= bed[1] + 1e-6 and extents[2] <= bed[2] + 1e-6
    volume = abs(float(mesh.volume))
    grams = (volume / 1000.0) * settings.pla_density_g_cm3
    min_wall = _sample_wall_thickness(mesh)
    overhang = _overhang_fraction(mesh, settings.overhang_deg)
    warnings: list[str] = []
    notes: list[str] = []
    if not mesh.is_watertight:
        warnings.append("The mesh is not watertight. A slicer may refuse it or fill the inside incorrectly.")
    if min_wall is None:
        notes.append("Wall thickness could not be sampled.")
    elif min_wall < settings.min_wall_mm:
        warnings.append(
            f"Thinnest sampled wall is {min_wall:.2f} mm, under the {settings.min_wall_mm:.2f} mm limit."
        )
    if overhang > 0.02:
        warnings.append(
            f"{overhang * 100:.0f}% of the surface overhangs more than {settings.overhang_deg:.0f}° "
            "from vertical and will need support or a different orientation."
        )
    if not fits:
        warnings.append(
            "Bounding box "
            f"{extents[0]:.1f} × {extents[1]:.1f} × {extents[2]:.1f} mm does not fit a "
            f"{bed[0]:.0f} × {bed[1]:.0f} × {bed[2]:.0f} mm bed."
        )
        if fits_rotated:
            notes.append("It fits if you rotate it 90° on the bed, swapping X and Y.")
    if any(item.source != "user" for item in spec.dimensions):
        warnings.append(
            "At least one dimension is still an estimate. Measure it before you trust a fit."
        )
    notes.append(
        f"PLA mass is the mesh volume at {settings.pla_density_g_cm3:.2f} g/cm³. "
        "It is not a sliced toolpath; infill and perimeters will change it."
    )
    return {
        "watertight": bool(mesh.is_watertight),
        "winding_consistent": bool(mesh.is_winding_consistent),
        "volume_mm3": volume,
        "pla_grams": grams,
        "pla_density_g_cm3": settings.pla_density_g_cm3,
        "bbox_mm": extents,
        "bed_mm": bed,
        "fits_bed": fits,
        "fits_bed_if_rotated_z": fits_rotated,
        "min_wall_mm": min_wall,
        "min_wall_limit_mm": settings.min_wall_mm,
        "overhang_area_fraction": overhang,
        "overhang_limit_deg": settings.overhang_deg,
        "warnings": warnings,
        "notes": notes,
    }
