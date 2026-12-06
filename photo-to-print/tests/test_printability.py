from dataclasses import replace

import numpy as np
import trimesh

from photo_to_print.cad.sandbox import execute
from photo_to_print.config import load_settings
from photo_to_print.mesh.printability import analyze_print, scale_to_anchor
from photo_to_print.mesh.repair import load_mesh
from photo_to_print.spec import Dimension, PartSpec, Reference

HOLLOW = """
import cadquery as cq
outer = cq.Workplane("XY").box(20, 20, 20)
inner = cq.Workplane("XY").box(19.2, 19.2, 18)
model = outer.cut(inner)
"""

SHELF = """
import cadquery as cq
base = cq.Workplane("XY").box(30, 20, 4, centered=(True, True, False))
post = cq.Workplane("XY").box(8, 20, 18, centered=(True, True, False)).translate((-11, 0, 0))
shelf = cq.Workplane("XY").box(22, 20, 4, centered=(True, True, False)).translate((4, 0, 14))
model = base.union(post).union(shelf)
"""


def _spec(value=10.0, source="user"):
    return PartSpec(
        category="mechanical",
        name="part",
        summary="",
        reference=Reference(),
        dimensions=[
            Dimension(name="overall_z", description="height", value_mm=value, confidence=1, source=source, role="overall_z")
        ],
    )


def _settings(**changes):
    base = load_settings()
    return replace(base, **changes) if changes else base


def _mesh_from(script, tmp_path, params):
    result = execute(script, params, tmp_path, timeout_s=30)
    assert result.ok, result.stderr
    return load_mesh(result.stl_path)


def test_thin_wall_is_reported(tmp_path):
    mesh = _mesh_from(HOLLOW, tmp_path, {"overall_x": 20})
    report = analyze_print(mesh, _settings(), _spec())
    assert report["min_wall_mm"] is not None
    assert report["min_wall_mm"] < 0.8
    assert any("Thinnest sampled wall" in warning for warning in report["warnings"])


def test_overhang_is_reported_and_the_bed_face_is_not(tmp_path):
    mesh = _mesh_from(SHELF, tmp_path, {"overall_x": 30})
    report = analyze_print(mesh, _settings(), _spec())
    assert report["overhang_area_fraction"] > 0.02
    assert any("overhangs" in warning for warning in report["warnings"])
    solid = trimesh.creation.box((10, 10, 10))
    solid.apply_translation([0, 0, 5])
    quiet = analyze_print(solid, _settings(), _spec())
    assert quiet["overhang_area_fraction"] < 0.02
    assert not any("overhangs" in warning for warning in quiet["warnings"])


def test_bed_and_pla_mass():
    mesh = trimesh.creation.box((300, 10, 10))
    mesh.apply_translation([0, 0, 5])
    report = analyze_print(mesh, _settings(bed_mm=(256, 256, 256)), _spec())
    assert report["fits_bed"] is False
    assert report["fits_bed_if_rotated_z"] is False
    assert any("does not fit" in warning for warning in report["warnings"])
    cube = trimesh.creation.box((10, 20, 30))
    cube.apply_translation([0, 0, 15])
    report = analyze_print(cube, _settings(pla_density_g_cm3=1.24), _spec())
    assert report["volume_mm3"] == 6000
    assert report["pla_grams"] == 6 * 1.24
    assert report["fits_bed"] is True


def test_scale_anchor_sets_the_height():
    mesh = trimesh.creation.box((10, 4, 8))
    notes = scale_to_anchor(mesh, _spec(80))
    assert mesh.extents[2] == 80
    assert mesh.extents[0] == 100
    assert "80.00 mm" in notes[0]


def test_estimate_warning():
    mesh = trimesh.creation.box((10, 10, 10))
    mesh.apply_translation([0, 0, 5])
    report = analyze_print(mesh, _settings(), _spec(source="estimated"))
    assert any("estimate" in warning for warning in report["warnings"])
