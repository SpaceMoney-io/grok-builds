"""Bundled drawings used as offline samples. They are not photographs of real products."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from photo_to_print.errors import PhotoToPrintError
from photo_to_print.spec import PartSpec, part_spec_from_vision


@dataclass(frozen=True)
class Sample:
    name: str
    title: str
    blurb: str
    directory: Path

    @property
    def photo(self) -> Path:
        return self.directory / "photo.png"

    @property
    def vision_path(self) -> Path:
        return self.directory / "vision.json"

    @property
    def cad_path(self) -> Path | None:
        path = self.directory / "reference_model.py"
        return path if path.is_file() else None

    def view_paths(self) -> dict[str, Path]:
        found: dict[str, Path] = {}
        for name in ("front", "side", "back", "three_quarter"):
            path = self.directory / "views" / f"{name}.png"
            if path.is_file():
                found[name] = path
        return found

    def vision_spec(self) -> PartSpec:
        return part_spec_from_vision(json.loads(self.vision_path.read_text(encoding="utf-8")))


def list_samples(root: Path) -> list[Sample]:
    base = root / "samples"
    if not base.is_dir():
        return []
    samples: list[Sample] = []
    for path in sorted(item for item in base.iterdir() if item.is_dir()):
        if not (path / "vision.json").is_file():
            continue
        meta_path = path / "sample.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
        samples.append(
            Sample(
                name=path.name,
                title=str(meta.get("title") or path.name),
                blurb=str(meta.get("blurb") or ""),
                directory=path,
            )
        )
    return samples


def get_sample(root: Path, name: str) -> Sample:
    for sample in list_samples(root):
        if sample.name == name:
            return sample
    known = ", ".join(sample.name for sample in list_samples(root)) or "(none)"
    raise PhotoToPrintError(f"Unknown sample {name!r}. Bundled samples: {known}.")
