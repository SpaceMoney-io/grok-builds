import io
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from photo_to_print.api import create_app

BOX = """
import cadquery as cq
model = cq.Workplane("XY").box(params["overall_x"], params["overall_y"], params["overall_z"])
"""


class FakeGrok:
    def vision_spec(self, images, notes):
        assert images
        assert "8 mm" in notes
        return {
            "category": "mechanical",
            "name": "plate",
            "summary": "a small plate",
            "reference": {
                "present": True,
                "kind": "credit_card_width",
                "reference_pixels": 856,
                "known_mm": 0,
                "confidence": 0.9,
                "notes": "",
            },
            "features": [
                {
                    "name": "overall_x",
                    "description": "width",
                    "pixels": 200,
                    "estimated_mm": 10,
                    "confidence": 0.8,
                    "role": "overall_x",
                },
                {
                    "name": "overall_y",
                    "description": "depth",
                    "pixels": 100,
                    "estimated_mm": 5,
                    "confidence": 0.8,
                    "role": "overall_y",
                },
                {
                    "name": "overall_z",
                    "description": "height",
                    "pixels": 40,
                    "estimated_mm": 2,
                    "confidence": 0.8,
                    "role": "overall_z",
                },
            ],
            "warnings": [],
        }

    def __init__(self):
        self.calls = 0

    def cad_program(self, spec, images, previous_source, error):
        self.calls += 1
        assert spec["dimensions"][0]["value_mm"] == 20
        return {"language": "cadquery", "source": BOX, "notes": "ok"}


def _png() -> bytes:
    image = Image.new("RGB", (64, 64), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_health_and_offline_figurine(settings):
    app = create_app(settings, client=FakeGrok())
    client = TestClient(app)
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["vision_model"] == "grok-4.7"
    assert body["image_model"] == "grok-imagine-image-2.0"
    assert body["vision_endpoint"].endswith("/responses")
    assert body["image_endpoint"].endswith("/images/edits")
    assert body["api_key_configured"] is True

    samples = client.get("/api/samples").json()["samples"]
    assert {item["name"] for item in samples} >= {"l-bracket", "knob", "figurine"}

    page = client.get("/")
    assert page.status_code == 200
    assert "Photo to print" in page.text

    analyzed = client.post("/api/samples/figurine/analyze")
    assert analyzed.status_code == 200
    job_id = analyzed.json()["job_id"]
    built = client.post(
        f"/api/jobs/{job_id}/build",
        json={"category": "organic", "dimensions": {"overall_z": 80}, "accept_estimates": True},
    )
    assert built.status_code == 200, built.text
    payload = built.json()
    assert payload["report"]["watertight"] is True
    assert payload["report"]["reconstructor"] == "visual_hull"
    assert payload["report"]["bbox_mm"][2] == 80 or abs(payload["report"]["bbox_mm"][2] - 80) < 0.5
    stl = client.get(payload["files"]["model.stl"])
    assert stl.status_code == 200
    assert stl.content[:5] != b""
    package = client.get(payload["files"]["model.3mf"])
    with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
        assert "3D/3dmodel.model" in archive.namelist()


def test_live_path_is_mocked_and_scales_from_the_card(settings):
    fake = FakeGrok()
    client = TestClient(create_app(settings, client=fake))
    analyzed = client.post(
        "/api/analyze",
        files=[("images", ("plate.png", _png(), "image/png"))],
        data={"mode": "mechanical", "notes": "the hole is 8 mm"},
    )
    assert analyzed.status_code == 200, analyzed.text
    spec = analyzed.json()["spec"]
    width = next(item for item in spec["dimensions"] if item["name"] == "overall_x")
    assert width["value_mm"] == 20
    assert width["source"] == "reference"
    built = client.post(
        f"/api/jobs/{analyzed.json()['job_id']}/build",
        json={
            "category": "mechanical",
            "dimensions": {item["name"]: item["value_mm"] for item in spec["dimensions"]},
            "accept_estimates": False,
        },
    )
    assert built.status_code == 200, built.text
    assert fake.calls == 1
    step = client.get(built.json()["files"]["model.step"])
    assert step.content.startswith(b"ISO-10303-21;")
    assert "model.py" in built.json()["files"]
