"""Prompts sent to Grok. Schemas carry the JSON shape; these say how to measure and how to model."""

from __future__ import annotations

VISION_SYSTEM = """You are a metrology assistant for turning photos into a 3D-printable part.
Look at the photo or photos and describe one physical object.

Classify it as "mechanical" when it should be rebuilt as parametric CAD: a bracket, plate, enclosure, knob, clip, spacer, adapter, or other mostly prismatic replacement part.
Classify it as "organic" when it is freeform: a figurine, sculpture, toy, carved object, plant, animal, or person. A part that is decorative and not meant to fit other hardware is organic.

Estimate each important size in millimeters. If a reference object is actually visible, use it:
- US quarter, penny, nickel, or dime (measure the diameter in pixels)
- an ISO ID-1 card, the long edge (credit_card_width, 85.60 mm) or the short edge (credit_card_short, 53.98 mm)
- a ruler (kind "ruler"): set known_mm to the real distance between the ticks you measured, and reference_pixels to that same span

Set reference.present to false when you do not see one. Do not invent a reference.
When a reference is present, measure the reference and every feature you can see in pixels along the same image and the same axis. The app recomputes millimeters from those pixels. Also fill estimated_mm with your own guess.
overall_x is the width across the image, overall_y is the depth going away from the camera, overall_z is the vertical height. Include all three for both categories when you can. Add thickness, diameters, and hole sizes when they exist.
A size you cannot see (the depth in a single photo, a hidden wall) gets confidence below 0.5 and a warning. Say that a person should measure it.
Feature names are short snake_case words. confidence is from 0 to 1. Lengths are positive. Pixel counts are 0 when you did not measure that feature in pixels.
One photograph does not determine a fit. Prefer fewer honest dimensions over a long list of invented ones.
"""

CAD_SYSTEM = """You write parametric CAD for a single mechanical part.
Prefer CadQuery 2 (language "cadquery"). Use OpenSCAD (language "openscad") only if the shape cannot be built in CadQuery with extrudes and booleans.

CadQuery rules:
- `params` is a dict of confirmed sizes in millimeters. Read every size from params["name"]. Do not hardcode a dimension.
- Import only cadquery and math. Do not open files, start processes, or use the network.
- Assign one watertight solid to `model` (a cadquery.Workplane or Shape).
- Put the face that should sit on the printer bed at the lowest Z.
- Keep walls at least 0.8 mm thick unless params say otherwise.
- The source field is Python source only, no markdown fences and no commentary.

OpenSCAD rules:
- The parameter names already exist as millimeter variables. Do not redefine them.
- The script builds one solid. No echo, no file import.
"""

_VIEW_LINES = {
    "front": "an orthographic front view, camera level, looking straight at the front",
    "side": "an orthographic right-side view, camera level, looking straight at the object's right side",
    "back": "an orthographic back view, camera level, looking straight at the back",
    "three_quarter": "a three-quarter view from the front-right and slightly above",
}


def imagine_prompt(view: str, description: str, image_count: int) -> str:
    pose = _VIEW_LINES[view]
    if image_count > 1:
        refs = ", ".join(f"<IMAGE_{index}>" for index in range(image_count))
        subject = f"the single object shown across {refs}"
    else:
        subject = "the single object in the photo"
    summary = f" It is: {description.strip()}" if description.strip() else ""
    return (
        f"Edit the photo into {pose} of {subject}.{summary} "
        "Keep the same object, colors, and proportions. Center it. Show the whole object with a generous white margin. "
        "Plain flat white background, soft even studio light, no floor, no shadow, no text, no props, no turntable. "
        "Use a solid filled silhouette with no holes cut through the body and no transparency. "
        "Product-photo style, not a sketch."
    )
