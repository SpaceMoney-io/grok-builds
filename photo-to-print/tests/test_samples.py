import json
from pathlib import Path

import math

import pytest
from PIL import Image

from photo_to_print.cli import main
from photo_to_print.spec import part_spec_from_vision

ROOT = Path(__file__).resolve().parents[1]


def _pixels(directory: str):
    folder = ROOT / "samples" / directory
    image = Image.open(folder / "photo.png")
    layout = json.loads((folder / "layout.json").read_text(encoding="utf-8"))
    for name, point in layout["probes"].items():
        red = image.getpixel(tuple(point))[0]
        if name.endswith("_dark"):
            assert red < 80, name
        if name.endswith("_light"):
            assert red > 200, name


def test_sample_drawings_match_their_probe_points():
    _pixels("l-bracket")
    _pixels("knob")
    _pixels("figurine")


def test_knob_spec_uses_the_quarter():
    raw = json.loads((ROOT / "samples" / "knob" / "vision.json").read_text(encoding="utf-8"))
    spec = part_spec_from_vision(raw)
    expected = json.loads((ROOT / "samples" / "knob" / "expected_spec.json").read_text(encoding="utf-8"))
    assert spec.model_dump(mode="json") == expected
    diameter = next(item for item in spec.dimensions if item.name == "diameter")
    assert diameter.source == "reference"
    assert diameter.value_mm == pytest.approx(200 * 24.26 / 121, abs=0.01)


def test_bracket_sample_builds_the_expected_solid(tmp_path):
    code = main(["--sample", "l-bracket", "--out", str(tmp_path)])
    assert code == 0
    report = json.loads((tmp_path / "print_report.json").read_text(encoding="utf-8"))
    expected = json.loads((ROOT / "samples" / "l-bracket" / "expected_geometry.json").read_text(encoding="utf-8"))
    assert report["watertight"] is True
    assert report["cad_volume_mm3"] == pytest.approx(expected["solid_volume_mm3"], rel=1e-3)
    assert report["cad_volume_mm3"] == pytest.approx(29280, rel=1e-3)
    assert report["bbox_mm"] == pytest.approx(expected["bbox_mm"], abs=0.2)
    assert (tmp_path / "model.step").read_text(encoding="utf-8", errors="replace").startswith("ISO-10303-21;")
    assert "length = float(params[\"overall_x\"])" in (tmp_path / "model.py").read_text(encoding="utf-8")


def test_knob_sample_volume_matches_the_cylinder(tmp_path):
    code = main(["--sample", "knob", "--out", str(tmp_path)])
    assert code == 0
    report = json.loads((tmp_path / "print_report.json").read_text(encoding="utf-8"))
    spec = json.loads((tmp_path / "spec.json").read_text(encoding="utf-8"))
    dims = {item["name"]: item["value_mm"] for item in spec["dimensions"]}
    solid = math.pi * dims["overall_z"] * ((dims["diameter"] / 2) ** 2 - (dims["hole_diameter"] / 2) ** 2)
    assert report["watertight"] is True
    assert report["cad_volume_mm3"] == pytest.approx(solid, rel=1e-3)
    assert report["bbox_mm"][0] == pytest.approx(dims["diameter"], abs=0.6)
    assert report["bbox_mm"][2] == pytest.approx(dims["overall_z"], abs=0.2)


def test_figurine_sample_scales_to_the_confirmed_height(tmp_path):
    code = main(["--sample", "figurine", "--out", str(tmp_path), "--set", "overall_z=90"])
    assert code == 0
    report = json.loads((tmp_path / "print_report.json").read_text(encoding="utf-8"))
    expected = json.loads((ROOT / "samples" / "figurine" / "expected_geometry.json").read_text(encoding="utf-8"))
    assert report["watertight"] is True
    assert report["bbox_mm"][2] == pytest.approx(90, abs=0.5)
    assert report["reconstructor"] == "visual_hull"
    # The committed expectation is the same silhouette at 80 mm, so volume scales with the cube of height.
    scale = 90 / expected["height_mm"]
    assert report["volume_mm3"] == pytest.approx(expected["volume_mm3"] * scale**3, rel=0.05)
    assert (tmp_path / "views" / "front.png").is_file()
    assert not (tmp_path / "model.step").exists()
