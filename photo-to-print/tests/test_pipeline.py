from photo_to_print.pipeline import build
from photo_to_print.spec import Dimension, PartSpec, Reference

BOX = """
import cadquery as cq
model = cq.Workplane("XY").box(params["overall_x"], params["overall_y"], params["overall_z"])
"""

BAD = """
import cadquery as cq
model = cq.Workplane("XY").box(params["missing"], 1, 1)
"""


def _spec():
    return PartSpec(
        category="mechanical",
        name="box",
        summary="a box",
        reference=Reference(),
        dimensions=[
            Dimension(name="overall_x", description="x", value_mm=10, confidence=1, source="user", role="overall_x"),
            Dimension(name="overall_y", description="y", value_mm=20, confidence=1, source="user", role="overall_y"),
            Dimension(name="overall_z", description="z", value_mm=30, confidence=1, source="user", role="overall_z"),
        ],
    )


class FakeGrok:
    def __init__(self):
        self.errors = []

    def cad_program(self, spec, images, previous_source, error):
        self.errors.append(error)
        if error:
            assert previous_source
            assert "missing" in error or "KeyError" in error
            return {"language": "cadquery", "source": BOX, "notes": "fixed"}
        return {"language": "cadquery", "source": BAD, "notes": "first try"}


def test_retry_loop_feeds_the_error_back(tmp_path, settings):
    fake = FakeGrok()
    result = build(_spec(), [b"png"], tmp_path, settings, fake, accept_estimates=True)
    assert result.report["attempts"] == 2
    assert fake.errors[0] is None
    assert fake.errors[1]
    assert result.report["watertight"] is True
    assert result.report["cad_volume_mm3"] == 6000
    assert result.report["bbox_mm"][0] == 10
    assert result.report["bbox_mm"][1] == 20
    assert result.report["bbox_mm"][2] == 30
    assert (tmp_path / "model.step").read_text(encoding="utf-8", errors="replace").startswith("ISO-10303-21;")
    assert (tmp_path / "model.stl").is_file()
    assert (tmp_path / "model.3mf").is_file()
    assert "params" in (tmp_path / "model.py").read_text(encoding="utf-8")
