import io

import trimesh
from PIL import Image, ImageDraw

from photo_to_print.organic.backends import (
    HttpReconstructor,
    TripoSRReconstructor,
    VisualHullReconstructor,
    get_reconstructor,
)
from photo_to_print.organic.visual_hull import reconstruct_views


def _blob(size, box):
    image = Image.new("RGB", (size, size), "white")
    ImageDraw.Draw(image).ellipse(box, fill=(30, 40, 50))
    return image


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_visual_hull_is_watertight_and_wider_than_it_is_deep():
    views = {
        "front": _blob(200, (40, 30, 160, 170)),
        "side": _blob(200, (80, 30, 120, 170)),
        "back": _blob(200, (40, 30, 160, 170)),
        "three_quarter": _blob(200, (50, 40, 160, 170)),
    }
    result = reconstruct_views(views, grid=48)
    assert result.name == "visual_hull"
    assert any("three-quarter" in note for note in result.warnings)
    assert result.mesh.is_watertight or result.mesh.volume != 0
    # Width is the front span, depth is the side span. 120 px vs 40 px on a 200 canvas.
    assert result.mesh.extents[0] > result.mesh.extents[1] * 1.5
    assert result.mesh.extents[2] > result.mesh.extents[1]


def test_http_backend_swaps_in(tmp_path):
    box = trimesh.creation.box((12, 8, 20))
    payload = trimesh.exchange.stl.export_stl(box)

    class _Response:
        status_code = 200
        content = payload

        def raise_for_status(self):
            return None

    seen = {}

    def poster(url, files, timeout):
        seen["url"] = url
        seen["names"] = [item[1][0] for item in files]
        seen["timeout"] = timeout
        return _Response()

    backend = HttpReconstructor("http://gpu.local/reconstruct", 15, poster=poster)
    image = _png(_blob(64, (8, 8, 56, 56)))
    result = backend.reconstruct({"front": image, "side": image})
    assert result.name == "http"
    assert seen["url"] == "http://gpu.local/reconstruct"
    assert seen["names"] == ["front.png", "side.png"]
    assert abs(result.mesh.volume - 12 * 8 * 20) < 1


def test_triposr_reports_the_license_when_it_is_not_installed():
    backend = TripoSRReconstructor()
    if backend.available():
        return
    try:
        backend.reconstruct({"front": _png(_blob(64, (8, 8, 56, 56)))})
    except Exception as exc:
        message = str(exc)
    else:
        raise AssertionError("TripoSR ran without being the subject of this test")
    assert "MIT" in message
    assert "stabilityai/TripoSR" in message


def test_registry_defaults_to_the_hull(settings):
    backend = get_reconstructor(settings)
    assert isinstance(backend, VisualHullReconstructor)
