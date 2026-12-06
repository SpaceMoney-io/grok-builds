"""STL and 3MF writers for the print-ready mesh."""

from __future__ import annotations

from pathlib import Path

import trimesh


def write_stl(mesh: trimesh.Trimesh, path: Path) -> None:
    path.write_bytes(trimesh.exchange.stl.export_stl(mesh))


def write_3mf(mesh: trimesh.Trimesh, path: Path) -> None:
    payload = trimesh.exchange.threemf.export_3MF(mesh)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_bytes(payload)
