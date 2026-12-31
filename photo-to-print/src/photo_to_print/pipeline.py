"""Analyze photos and build a print-ready mesh, either as CAD or as a reconstruction."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import trimesh

from photo_to_print.cad.sandbox import execute
from photo_to_print.config import Settings
from photo_to_print.errors import BuildError, PhotoToPrintError
from photo_to_print.grok_client import _redact_credentials
from photo_to_print.mesh.exporting import write_3mf, write_stl
from photo_to_print.mesh.printability import analyze_print, match_overall_size, scale_to_anchor
from photo_to_print.mesh.repair import has_flat_base, load_mesh, orient_flat_base, repair_mesh, seat_on_bed
from photo_to_print.organic.backends import get_reconstructor
from photo_to_print.spec import PartSpec, confirm_dimensions, dimension_map, part_spec_from_vision


@dataclass
class BuildResult:
    spec: PartSpec
    report: dict
    attempts: list[dict] = field(default_factory=list)
    output_dir: Path | None = None

    def summary(self) -> dict:
        return {
            "spec": self.spec.model_dump(mode="json"),
            "report": self.report,
            "attempts": [
                {key: value for key, value in attempt.items() if key != "source"} for attempt in self.attempts
            ],
        }


def analyze_photos(client, images: list[bytes], notes: str, mode: str) -> PartSpec:
    if mode not in {"auto", "mechanical", "organic"}:
        raise PhotoToPrintError("mode must be auto, mechanical, or organic")
    raw = client.vision_spec(images, notes)
    spec = part_spec_from_vision(raw)
    if mode in {"mechanical", "organic"}:
        spec = spec.model_copy(update={"category": mode})
    if not spec.dimensions:
        raise BuildError("The vision response had no usable dimensions. Add a clearer photo or a known measurement.")
    return spec


def _prepare(mesh: trimesh.Trimesh, spec: PartSpec, settings: Settings) -> tuple[trimesh.Trimesh, dict, list[str]]:
    notes: list[str] = []
    mesh = repair_mesh(mesh)
    if spec.category == "organic":
        # A visual hull is already Z-up. Only search for a base when the mesh
        # arrived on its side (a learned model often does).
        if float(np.max(mesh.extents)) > 0 and float(mesh.extents[2]) < float(np.max(mesh.extents)) * 0.9:
            mesh = orient_flat_base(mesh)
            notes.append("Rotated the mesh so the long axis stands on the bed.")
        else:
            seat_on_bed(mesh)
        notes.extend(scale_to_anchor(mesh, spec))
    else:
        seat_on_bed(mesh)
        if not has_flat_base(mesh):
            mesh = orient_flat_base(mesh)
            notes.append("Rotated the part so a flat face sits on the bed.")
        notes.extend(match_overall_size(mesh, spec))
    seat_on_bed(mesh)
    report = analyze_print(mesh, settings, spec)
    report["notes"] = notes + list(report["notes"])
    return mesh, report, notes


def _write_outputs(
    out_dir: Path,
    spec: PartSpec,
    mesh: trimesh.Trimesh,
    report: dict,
    attempts: list[dict],
    source_path: Path | None,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    write_stl(mesh, out_dir / "model.stl")
    write_3mf(mesh, out_dir / "model.3mf")
    (out_dir / "spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
    (out_dir / "print_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out_dir / "attempts.json").write_text(json.dumps(attempts, indent=2), encoding="utf-8")
    if source_path is not None and source_path.is_file() and source_path.parent != out_dir:
        target = out_dir / source_path.name
        target.write_text(source_path.read_text(encoding="utf-8"), encoding="utf-8")


def build_mechanical(
    spec: PartSpec,
    images: list[bytes],
    out_dir: Path,
    settings: Settings,
    client,
    cad_source: str | None = None,
) -> BuildResult:
    if not spec.dimensions:
        raise BuildError("There are no dimensions to build from.")
    params = dimension_map(spec)
    attempts: list[dict] = []
    error: str | None = None
    model_source = cad_source
    language = "cadquery"
    max_attempts = 1 if client is None else settings.cad_attempts
    result = None
    for index in range(max_attempts):
        if not (index == 0 and model_source):
            if client is None:
                raise BuildError(error or "No CAD script was provided.")
            program = client.cad_program(
                spec.model_dump(mode="json"), images, model_source, error
            )
            model_source = str(program["source"])
            language = str(program["language"])
        attempt_dir = out_dir / f"attempt-{index + 1}"
        result = execute(
            model_source or "",
            params,
            attempt_dir,
            timeout_s=settings.cad_timeout_s,
            language=language,
        )
        attempts.append(
            {
                "attempt": index + 1,
                "language": language,
                "ok": result.ok,
                "error": None if result.ok else (_redact_credentials(result.stderr) if result.stderr else result.stderr),
                "source": model_source,
            }
        )
        if result.ok:
            break
        error = result.stderr
    if result is None or not result.ok or result.stl_path is None:
        detail = (_redact_credentials(error) if error else error) or "CAD did not produce a solid."
        raise BuildError(f"CAD failed after {len(attempts)} attempt(s). Last error: {detail}")
    mesh = load_mesh(result.stl_path)
    mesh, report, _notes = _prepare(mesh, spec, settings)
    report["cad_volume_mm3"] = result.volume_mm3
    report["cad_bbox_mm"] = result.bbox_mm
    report["cad_language"] = result.language
    report["attempts"] = len(attempts)
    report["reconstructor"] = None
    if result.language == "openscad":
        report["notes"].append("OpenSCAD exported STL only. STEP is produced by the CadQuery path.")
    elif result.step_path is not None:
        target = out_dir / "model.step"
        out_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(result.step_path.read_bytes())
    _write_outputs(out_dir, spec, mesh, report, attempts, result.source_path)
    return BuildResult(spec=spec, report=report, attempts=attempts, output_dir=out_dir)


def build_organic(
    spec: PartSpec,
    images: list[bytes],
    out_dir: Path,
    settings: Settings,
    client,
    preset_views: dict[str, bytes] | None = None,
) -> BuildResult:
    spec = spec.model_copy(update={"category": "organic"})
    if preset_views is None:
        if client is None:
            raise BuildError("Organic builds need Grok Imagine views, or a sample that already has them.")
        description = spec.summary or spec.name
        preset_views = client.imagine_views(images, description)
    views_dir = out_dir / "views"
    views_dir.mkdir(parents=True, exist_ok=True)
    for name, blob in preset_views.items():
        (views_dir / f"{name}.png").write_bytes(blob)
    reconstructor = get_reconstructor(settings)
    reconstruction = reconstructor.reconstruct(preset_views)
    mesh, report, _notes = _prepare(reconstruction.mesh, spec, settings)
    report["notes"] = list(reconstruction.warnings) + list(report["notes"])
    report["reconstructor"] = reconstruction.name
    report["cad_volume_mm3"] = None
    report["cad_language"] = None
    report["attempts"] = 0
    _write_outputs(out_dir, spec, mesh, report, [], None)
    return BuildResult(spec=spec, report=report, attempts=[], output_dir=out_dir)


def build(
    spec: PartSpec,
    images: list[bytes],
    out_dir: Path,
    settings: Settings,
    client,
    *,
    cad_source: str | None = None,
    preset_views: dict[str, bytes] | None = None,
    accept_estimates: bool = False,
    overrides: dict[str, float] | None = None,
) -> BuildResult:
    spec = confirm_dimensions(spec, overrides, accept_estimates=accept_estimates)
    if spec.category == "organic":
        return build_organic(spec, images, out_dir, settings, client, preset_views=preset_views)
    return build_mechanical(spec, images, out_dir, settings, client, cad_source=cad_source)
