import shutil

from photo_to_print.cad.sandbox import execute

BOX = """
import cadquery as cq
model = cq.Workplane("XY").box(params["overall_x"], params["overall_y"], params["overall_z"])
"""


def test_box_exports_step_and_stl(tmp_path):
    result = execute(
        BOX,
        {"overall_x": 10, "overall_y": 20, "overall_z": 30},
        tmp_path,
        timeout_s=30,
    )
    assert result.ok, result.stderr
    assert result.volume_mm3 == 6000
    assert result.bbox_mm == [10, 20, 30]
    step = (tmp_path / "model.step").read_text(encoding="utf-8", errors="replace")
    assert step.startswith("ISO-10303-21;")
    source = (tmp_path / "model.py").read_text(encoding="utf-8")
    assert '"overall_x": 10.0' in source or '"overall_x": 10' in source
    assert (tmp_path / "raw.stl").stat().st_size > 80


def test_blocked_import(tmp_path):
    result = execute("import socket\nmodel = None\n", {"overall_x": 10}, tmp_path, timeout_s=20)
    assert not result.ok
    assert "blocked" in result.stderr


def test_timeout(tmp_path):
    result = execute("while True:\n    pass\n", {"overall_x": 10}, tmp_path, timeout_s=1.5)
    assert not result.ok
    assert "timed out" in result.stderr


def test_openscad_fallback_message_or_binary(tmp_path):
    result = execute(
        "cube([overall_x, overall_x, overall_x]);",
        {"overall_x": 10},
        tmp_path,
        timeout_s=30,
        language="openscad",
    )
    text = (tmp_path / "model.scad").read_text(encoding="utf-8")
    assert "overall_x = 10.0;" in text
    if shutil.which("openscad"):
        assert result.ok, result.stderr
    else:
        assert not result.ok
        assert "OpenSCAD is not installed" in result.stderr
        assert "Rewrite the part as CadQuery" in result.stderr
