"""Structured part spec. Pixel spans are converted with a reference object when one is visible."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# ISO / US Mint sizes used when the photo contains a known object.
# Coin values are diameters. Card values are the ISO/IEC 7810 ID-1 edges.
KNOWN_REFERENCE_MM: dict[str, float] = {
    "us_quarter": 24.26,
    "us_penny": 19.05,
    "us_nickel": 21.21,
    "us_dime": 17.91,
    "credit_card_width": 85.60,
    "credit_card_short": 53.98,
}

REFERENCE_KINDS = ["none", *KNOWN_REFERENCE_MM.keys(), "ruler", "custom"]
FEATURE_ROLES = [
    "overall_x",
    "overall_y",
    "overall_z",
    "diameter",
    "hole",
    "thickness",
    "other",
]

Category = Literal["mechanical", "organic"]
DimensionSource = Literal["reference", "estimated", "user"]


class Reference(BaseModel):
    model_config = ConfigDict(extra="ignore")

    present: bool = False
    kind: str = "none"
    reference_pixels: float = 0
    known_mm: float = 0
    confidence: float = 0
    notes: str = ""


class Feature(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    pixels: float = 0
    estimated_mm: float = 0
    confidence: float = 0
    role: str = "other"


class Dimension(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    value_mm: float
    confidence: float
    source: DimensionSource
    role: str = "other"


class PartSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: Category
    name: str
    summary: str = ""
    reference: Reference = Field(default_factory=Reference)
    features: list[Feature] = Field(default_factory=list)
    dimensions: list[Dimension] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    mm_per_pixel: float | None = None
    needs_confirmation: bool = True


VISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["category", "name", "summary", "reference", "features", "warnings"],
    "properties": {
        "category": {"type": "string", "enum": ["mechanical", "organic"]},
        "name": {"type": "string"},
        "summary": {"type": "string"},
        "reference": {
            "type": "object",
            "additionalProperties": False,
            "required": ["present", "kind", "reference_pixels", "known_mm", "confidence", "notes"],
            "properties": {
                "present": {"type": "boolean"},
                "kind": {"type": "string", "enum": REFERENCE_KINDS},
                "reference_pixels": {"type": "number"},
                "known_mm": {"type": "number"},
                "confidence": {"type": "number"},
                "notes": {"type": "string"},
            },
        },
        "features": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "description", "pixels", "estimated_mm", "confidence", "role"],
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "pixels": {"type": "number"},
                    "estimated_mm": {"type": "number"},
                    "confidence": {"type": "number"},
                    "role": {"type": "string", "enum": FEATURE_ROLES},
                },
            },
        },
        "warnings": {"type": "array", "items": {"type": "string"}},
    },
}

CAD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["language", "source", "notes"],
    "properties": {
        "language": {"type": "string", "enum": ["cadquery", "openscad"]},
        "source": {"type": "string"},
        "notes": {"type": "string"},
    },
}


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def slugify(name: str, used: set[str]) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    if not text or not text[0].isalpha():
        text = f"dim_{text}".strip("_")
    text = text[:40].strip("_") or "dimension"
    base = text
    index = 2
    while text in used:
        text = f"{base[:36]}_{index}"
        index += 1
    used.add(text)
    return text


def reference_millimeters(reference: Reference) -> float | None:
    """Known real size of the reference, in millimeters, or None if it cannot be used."""
    if not reference.present or reference.kind in {"", "none"}:
        return None
    if reference.kind in KNOWN_REFERENCE_MM:
        return KNOWN_REFERENCE_MM[reference.kind]
    if reference.kind in {"ruler", "custom"} and reference.known_mm > 0:
        return float(reference.known_mm)
    return None


def scale_from_reference(feature_pixels: float, reference_pixels: float, reference_mm: float) -> float:
    """Convert a pixel span into millimeters using a reference span in the same image.

    Both spans must be measured along the same image axis, with the same perspective.
    """
    if reference_pixels <= 0:
        raise ValueError("reference pixel span must be positive")
    if reference_mm <= 0:
        raise ValueError("reference size must be positive")
    if feature_pixels <= 0:
        raise ValueError("feature pixel span must be positive")
    return float(feature_pixels) * (float(reference_mm) / float(reference_pixels))


def part_spec_from_vision(raw: dict[str, Any]) -> PartSpec:
    """Validate a vision payload and fill millimeter dimensions from the reference when possible."""
    category = raw.get("category")
    if category not in ("mechanical", "organic"):
        raise ValueError("category must be 'mechanical' or 'organic'")
    name = str(raw.get("name") or "").strip() or "part"
    summary = str(raw.get("summary") or "")
    reference = Reference.model_validate(raw.get("reference") or {})
    reference.confidence = _clamp01(reference.confidence)
    warnings = [str(item) for item in raw.get("warnings") or []]

    features: list[Feature] = []
    used: set[str] = set()
    for item in raw.get("features") or []:
        feature = Feature.model_validate(item)
        if feature.role not in FEATURE_ROLES:
            feature.role = "other"
        feature.name = slugify(feature.name, used)
        feature.confidence = _clamp01(feature.confidence)
        feature.pixels = float(feature.pixels or 0)
        feature.estimated_mm = float(feature.estimated_mm or 0)
        features.append(feature)

    known = reference_millimeters(reference)
    mm_per_pixel: float | None = None
    if reference.present and known is None:
        warnings.append(
            "A reference object was reported, but its real size is unknown, so pixel scaling was not applied."
        )
    elif known is not None and reference.reference_pixels <= 0:
        warnings.append(
            "A reference object was reported without a pixel span, so dimensions fall back to the model's millimeter guesses."
        )
        known = None
    elif known is not None:
        mm_per_pixel = known / float(reference.reference_pixels)

    dimensions: list[Dimension] = []
    for feature in features:
        if mm_per_pixel is not None and feature.pixels > 0:
            value = scale_from_reference(feature.pixels, reference.reference_pixels, known or 0)
            source: DimensionSource = "reference"
            confidence = min(feature.confidence, reference.confidence)
        elif feature.estimated_mm > 0:
            value = feature.estimated_mm
            source = "estimated"
            confidence = feature.confidence
        else:
            warnings.append(f"Dropped '{feature.name}' because it had no positive size.")
            continue
        dimensions.append(
            Dimension(
                name=feature.name,
                description=feature.description,
                value_mm=round(value, 3),
                confidence=round(confidence, 3),
                source=source,
                role=feature.role,
            )
        )

    if not dimensions:
        warnings.append("No usable dimensions were found. A confirmed measurement is required before building.")

    needs = any(item.source != "user" for item in dimensions) or not dimensions
    return PartSpec(
        category=category,
        name=slugify(name, set()),
        summary=summary,
        reference=reference,
        features=features,
        dimensions=dimensions,
        warnings=warnings,
        mm_per_pixel=mm_per_pixel,
        needs_confirmation=needs,
    )


def confirm_dimensions(
    spec: PartSpec,
    values: dict[str, float] | None,
    *,
    accept_estimates: bool,
) -> PartSpec:
    """Apply edited millimeters. A value sent by the UI counts as confirmed by the user."""
    provided = values or {}
    unknown = sorted(set(provided) - {item.name for item in spec.dimensions})
    if unknown:
        raise ValueError(f"Unknown dimension(s): {', '.join(unknown)}")
    updated: list[Dimension] = []
    for item in spec.dimensions:
        if item.name in provided:
            value = float(provided[item.name])
            if value <= 0:
                raise ValueError(f"{item.name} must be a positive number of millimeters")
            if value > 2000:
                raise ValueError(f"{item.name} is above 2000 mm, which this app refuses as a likely unit error")
            updated.append(item.model_copy(update={"value_mm": value, "source": "user", "confidence": 1.0}))
        else:
            updated.append(item)
    spec = spec.model_copy(update={"dimensions": updated}, deep=True)
    pending = [item.name for item in spec.dimensions if item.source != "user"]
    spec.needs_confirmation = bool(pending)
    if pending and not accept_estimates:
        from photo_to_print.errors import NeedsConfirmation

        raise NeedsConfirmation(pending)
    return spec


def dimension_map(spec: PartSpec) -> dict[str, float]:
    return {item.name: float(item.value_mm) for item in spec.dimensions}


def anchor_dimension(spec: PartSpec) -> Dimension | None:
    """The dimension that sets uniform scale for a mesh that is not already in millimeters."""
    for role in ("overall_z",):
        for item in spec.dimensions:
            if item.role == role:
                return item
    for name in ("overall_z", "height", "height_mm"):
        for item in spec.dimensions:
            if item.name == name:
                return item
    if spec.dimensions:
        return max(spec.dimensions, key=lambda item: item.value_mm)
    return None
