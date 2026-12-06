import json
from pathlib import Path

import pytest

from photo_to_print.errors import NeedsConfirmation
from photo_to_print.spec import (
    confirm_dimensions,
    part_spec_from_vision,
    scale_from_reference,
)

ROOT = Path(__file__).resolve().parents[1]


def test_credit_card_scale_is_exact_for_the_drawn_ratio():
    # 856 px stands for the 85.60 mm ID-1 long edge, so 200 px is 20 mm.
    assert scale_from_reference(200, 856, 85.60) == pytest.approx(20.0)


def test_quarter_scale():
    assert scale_from_reference(200, 121.3, 24.26) == pytest.approx(40.0, abs=1e-6)


def test_reference_overrides_the_model_guess():
    spec = part_spec_from_vision(
        {
            "category": "mechanical",
            "name": "plate",
            "summary": "flat plate",
            "reference": {
                "present": True,
                "kind": "credit_card_width",
                "reference_pixels": 856,
                "known_mm": 0,
                "confidence": 0.8,
                "notes": "",
            },
            "features": [
                {
                    "name": "overall_x",
                    "description": "width",
                    "pixels": 200,
                    "estimated_mm": 99,
                    "confidence": 0.7,
                    "role": "overall_x",
                }
            ],
            "warnings": [],
        }
    )
    assert spec.dimensions[0].value_mm == pytest.approx(20.0)
    assert spec.dimensions[0].source == "reference"
    assert spec.dimensions[0].confidence == pytest.approx(0.7)
    assert spec.needs_confirmation is True


def test_missing_reference_keeps_the_estimate():
    spec = part_spec_from_vision(
        {
            "category": "organic",
            "name": "blob",
            "summary": "",
            "reference": {
                "present": False,
                "kind": "none",
                "reference_pixels": 0,
                "known_mm": 0,
                "confidence": 0,
                "notes": "",
            },
            "features": [
                {
                    "name": "overall_z",
                    "description": "height",
                    "pixels": 0,
                    "estimated_mm": 80,
                    "confidence": 0.2,
                    "role": "overall_z",
                }
            ],
            "warnings": ["no scale"],
        }
    )
    assert spec.dimensions[0].source == "estimated"
    assert spec.dimensions[0].value_mm == pytest.approx(80)
    assert spec.warnings == ["no scale"]


def test_zero_size_feature_is_dropped():
    spec = part_spec_from_vision(
        {
            "category": "mechanical",
            "name": "empty",
            "summary": "",
            "reference": {
                "present": False,
                "kind": "none",
                "reference_pixels": 0,
                "known_mm": 0,
                "confidence": 0,
                "notes": "",
            },
            "features": [
                {
                    "name": "overall_x",
                    "description": "",
                    "pixels": 0,
                    "estimated_mm": 0,
                    "confidence": 0.5,
                    "role": "overall_x",
                }
            ],
            "warnings": [],
        }
    )
    assert spec.dimensions == []
    assert any("Dropped" in warning for warning in spec.warnings)


def test_confirm_marks_edited_values_and_blocks_unconfirmed():
    spec = part_spec_from_vision(
        {
            "category": "mechanical",
            "name": "peg",
            "summary": "",
            "reference": {
                "present": False,
                "kind": "none",
                "reference_pixels": 0,
                "known_mm": 0,
                "confidence": 0,
                "notes": "",
            },
            "features": [
                {
                    "name": "overall_z",
                    "description": "height",
                    "pixels": 0,
                    "estimated_mm": 10,
                    "confidence": 0.4,
                    "role": "overall_z",
                }
            ],
            "warnings": [],
        }
    )
    with pytest.raises(NeedsConfirmation):
        confirm_dimensions(spec, {}, accept_estimates=False)
    confirmed = confirm_dimensions(spec, {"overall_z": 12.5}, accept_estimates=False)
    assert confirmed.dimensions[0].value_mm == pytest.approx(12.5)
    assert confirmed.dimensions[0].source == "user"
    assert confirmed.needs_confirmation is False


def test_l_bracket_fixture_matches_the_card():
    directory = ROOT / "samples" / "l-bracket"
    raw = json.loads((directory / "vision.json").read_text(encoding="utf-8"))
    spec = part_spec_from_vision(raw)
    expected = json.loads((directory / "expected_spec.json").read_text(encoding="utf-8"))
    assert spec.model_dump(mode="json") == expected
    by_name = {item.name: item for item in spec.dimensions}
    assert by_name["overall_x"].value_mm == pytest.approx(80)
    assert by_name["overall_z"].value_mm == pytest.approx(50)
    assert by_name["thickness"].value_mm == pytest.approx(8)
    assert by_name["overall_x"].source == "reference"
    assert by_name["overall_y"].source == "estimated"
    assert by_name["overall_y"].value_mm == pytest.approx(30)
