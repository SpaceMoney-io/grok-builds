"""Draw the bundled sample images and write the fixture specs next to them.

The pictures are original drawings. Nothing here is a photograph of a product.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from photo_to_print.spec import part_spec_from_vision  # noqa: E402


def _save(path: Path, image: Image.Image, probes: dict[str, list[int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    for name, (x, y) in probes.items():
        pixel = image.getpixel((x, y))
        if name.endswith("_dark") and pixel[0] > 80:
            raise SystemExit(f"{path} probe {name} at {(x, y)} is {pixel}, expected dark")
        if name.endswith("_light") and pixel[0] < 200:
            raise SystemExit(f"{path} probe {name} at {(x, y)} is {pixel}, expected light")


def bracket() -> None:
    directory = ROOT / "samples" / "l-bracket"
    image = Image.new("RGB", (980, 720), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 467, 309), outline=(20, 20, 20), width=4)
    draw.rectangle((520, 600, 919, 639), fill=(40, 36, 32))
    draw.rectangle((520, 390, 559, 639), fill=(40, 36, 32))
    probes = {"bracket_dark": [700, 620], "card_center_light": [254, 175], "card_edge_dark": [40, 175]}
    _save(directory / "photo.png", image, probes)
    vision = {
        "category": "mechanical",
        "name": "l_bracket",
        "summary": "An L-bracket drawn next to an ID-1 card outline. Depth is not visible in this one view.",
        "reference": {
            "present": True,
            "kind": "credit_card_width",
            "reference_pixels": 428,
            "known_mm": 0,
            "confidence": 0.9,
            "notes": "The long edge of the card outline is the scale.",
        },
        "features": [
            {"name": "overall_x", "description": "Length of the foot", "pixels": 400, "estimated_mm": 80, "confidence": 0.8, "role": "overall_x"},
            {"name": "overall_y", "description": "Depth, not visible in this view", "pixels": 0, "estimated_mm": 30, "confidence": 0.3, "role": "overall_y"},
            {"name": "overall_z", "description": "Height of the upright", "pixels": 250, "estimated_mm": 50, "confidence": 0.8, "role": "overall_z"},
            {"name": "thickness", "description": "Material thickness", "pixels": 40, "estimated_mm": 8, "confidence": 0.75, "role": "thickness"},
        ],
        "warnings": ["Depth is a guess from a single view. Measure it before this bracket has to fit."],
    }
    _write_spec(directory, vision, "L-bracket", "A drawn bracket beside a card outline. Offline sample, no xAI call.")
    (directory / "layout.json").write_text(json.dumps({"probes": probes, "px_per_mm": 5}, indent=2), encoding="utf-8")
    solid = 30 * (80 * 8 + 8 * 50 - 8 * 8)
    (directory / "expected_geometry.json").write_text(
        json.dumps({"solid_volume_mm3": solid, "bbox_mm": [80, 30, 50], "watertight": True}, indent=2),
        encoding="utf-8",
    )


def knob() -> None:
    directory = ROOT / "samples" / "knob"
    image = Image.new("RGB", (720, 520), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((50, 150, 170, 270), outline=(20, 20, 20), width=5)
    draw.ellipse((300, 120, 499, 319), fill=(48, 42, 38))
    draw.ellipse((380, 200, 419, 239), fill="white")
    probes = {"knob_dark": [400, 160], "hole_light": [400, 220], "coin_center_light": [110, 210], "coin_edge_dark": [50, 210]}
    _save(directory / "photo.png", image, probes)
    vision = {
        "category": "mechanical",
        "name": "knob",
        "summary": "A round knob drawn next to a US quarter outline. The height is not in this front view.",
        "reference": {
            "present": True,
            "kind": "us_quarter",
            "reference_pixels": 121,
            "known_mm": 0,
            "confidence": 0.86,
            "notes": "Quarter diameter is the scale.",
        },
        "features": [
            {"name": "diameter", "description": "Outer diameter", "pixels": 200, "estimated_mm": 40, "confidence": 0.8, "role": "diameter"},
            {"name": "hole_diameter", "description": "Through hole", "pixels": 40, "estimated_mm": 8, "confidence": 0.7, "role": "hole"},
            {"name": "overall_z", "description": "Height, not visible", "pixels": 0, "estimated_mm": 12, "confidence": 0.25, "role": "overall_z"},
            {"name": "overall_x", "description": "Width, same as the diameter", "pixels": 200, "estimated_mm": 40, "confidence": 0.8, "role": "overall_x"},
            {"name": "overall_y", "description": "Depth, same as the diameter for a round knob", "pixels": 200, "estimated_mm": 40, "confidence": 0.55, "role": "overall_y"},
        ],
        "warnings": ["Height is not visible in a straight-on photo. Measure it."],
    }
    _write_spec(directory, vision, "Knob", "A drawn knob beside a quarter outline. Offline sample, no xAI call.")
    (directory / "layout.json").write_text(json.dumps({"probes": probes}, indent=2), encoding="utf-8")


def _blob(size: int, box: tuple[int, int, int, int]) -> Image.Image:
    image = Image.new("RGB", (size, size), "white")
    ImageDraw.Draw(image).ellipse(box, fill=(36, 64, 72))
    return image


def figurine() -> None:
    directory = ROOT / "samples" / "figurine"
    photo = Image.new("RGB", (480, 640), "white")
    draw = ImageDraw.Draw(photo)
    draw.ellipse((160, 80, 320, 240), fill=(36, 64, 72))
    draw.ellipse((120, 220, 360, 560), fill=(36, 64, 72))
    probes = {"body_dark": [240, 380], "background_light": [20, 20]}
    _save(directory / "photo.png", photo, probes)
    front = _blob(200, (60, 30, 140, 170))
    side = _blob(200, (80, 30, 120, 170))
    back = _blob(200, (60, 30, 140, 170))
    three_quarter = _blob(200, (70, 36, 150, 168))
    view_dir = directory / "views"
    view_dir.mkdir(parents=True, exist_ok=True)
    for name, image in {
        "front": front,
        "side": side,
        "back": back,
        "three_quarter": three_quarter,
    }.items():
        image.save(view_dir / f"{name}.png")
    vision = {
        "category": "organic",
        "name": "blob_figure",
        "summary": "A drawn two-lobe figure on a white background. There is no reference object, so the height is a guess.",
        "reference": {
            "present": False,
            "kind": "none",
            "reference_pixels": 0,
            "known_mm": 0,
            "confidence": 0,
            "notes": "",
        },
        "features": [
            {"name": "overall_z", "description": "Standing height", "pixels": 0, "estimated_mm": 80, "confidence": 0.25, "role": "overall_z"},
            {"name": "overall_x", "description": "Width", "pixels": 0, "estimated_mm": 45, "confidence": 0.2, "role": "overall_x"},
            {"name": "overall_y", "description": "Depth", "pixels": 0, "estimated_mm": 25, "confidence": 0.15, "role": "overall_y"},
        ],
        "warnings": [
            "No reference object is in the frame. The organic path will look like the drawing, not match a caliper."
        ],
    }
    _write_spec(directory, vision, "Blob figure", "A drawn figure and four orthographic views. Offline sample, no xAI call.")
    (directory / "layout.json").write_text(json.dumps({"probes": probes}, indent=2), encoding="utf-8")


def _write_spec(directory: Path, vision: dict, title: str, blurb: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "vision.json").write_text(json.dumps(vision, indent=2), encoding="utf-8")
    spec = part_spec_from_vision(vision)
    (directory / "expected_spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
    (directory / "sample.json").write_text(json.dumps({"title": title, "blurb": blurb}, indent=2), encoding="utf-8")


def figurine_geometry() -> None:
    from photo_to_print.config import load_settings
    from photo_to_print.pipeline import build
    from photo_to_print.catalog import get_sample

    sample = get_sample(ROOT, "figurine")
    spec = sample.vision_spec()
    out = ROOT / "samples" / "figurine" / "_build"
    views = {name: path.read_bytes() for name, path in sample.view_paths().items()}
    result = build(
        spec,
        [sample.photo.read_bytes()],
        out,
        load_settings(),
        None,
        preset_views=views,
        accept_estimates=True,
        overrides={"overall_z": 80},
    )
    geometry = {
        "bbox_mm": [round(value, 3) for value in result.report["bbox_mm"]],
        "volume_mm3": round(result.report["volume_mm3"], 3),
        "watertight": result.report["watertight"],
        "height_mm": 80,
    }
    (ROOT / "samples" / "figurine" / "expected_geometry.json").write_text(
        json.dumps(geometry, indent=2), encoding="utf-8"
    )
    print("figurine", geometry)


if __name__ == "__main__":
    bracket()
    knob()
    figurine()
    print("drew samples")
    if "--geometry" in sys.argv:
        figurine_geometry()
