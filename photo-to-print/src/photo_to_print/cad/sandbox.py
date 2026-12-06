"""Run generated CAD outside the server process, with a timeout and a trimmed environment."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

_PARAM_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass
class SandboxResult:
    ok: bool
    stderr: str
    stdout: str
    language: str
    stl_path: Path | None = None
    step_path: Path | None = None
    source_path: Path | None = None
    volume_mm3: float | None = None
    bbox_mm: list[float] | None = None


def _safe_env(params: dict[str, float], out_dir: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(out_dir),
        "TMPDIR": str(out_dir),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join(sys.path),
        "CAD_PARAMS": json.dumps(params),
        "CAD_OUT": str(out_dir),
    }
    if os.environ.get("LD_LIBRARY_PATH"):
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
    return env


def _fail(language: str, message: str, source_path: Path | None = None) -> SandboxResult:
    return SandboxResult(
        ok=False,
        stderr=message,
        stdout="",
        language=language,
        source_path=source_path,
    )


def execute(
    source: str,
    params: dict[str, float],
    out_dir: Path,
    *,
    timeout_s: float,
    language: str = "cadquery",
) -> SandboxResult:
    out_dir.mkdir(parents=True, exist_ok=True)
    if language not in {"cadquery", "openscad"}:
        return _fail(language, f"unsupported CAD language {language!r}")
    bad_names = [name for name in params if not _PARAM_NAME.fullmatch(name)]
    if bad_names:
        return _fail(language, f"parameter names are not identifiers: {', '.join(bad_names)}")
    if any(not isinstance(value, (int, float)) or value <= 0 for value in params.values()):
        return _fail(language, "every parameter must be a positive number of millimeters")
    if len(source) > 100_000:
        return _fail(language, "script is longer than 100000 characters")
    if language == "openscad":
        return _execute_openscad(source, params, out_dir, timeout_s=timeout_s)
    return _execute_cadquery(source, params, out_dir, timeout_s=timeout_s)


def _with_parameters(source: str, params: dict[str, float], language: str) -> str:
    """Prepend the confirmed sizes so the saved script rebuilds outside this app."""
    if language == "openscad":
        assignments = "\n".join(f"{name} = {float(value)};" for name, value in params.items())
        return (
            "// Editable parametric model. Units are millimeters.\n"
            + assignments
            + "\n"
            + source
        )
    block = json.dumps({key: float(value) for key, value in params.items()}, indent=4)
    return (
        "# Editable parametric model. Units are millimeters.\n"
        "# Change the numbers in `params`, then rebuild in CadQuery.\n"
        f"params = {block}\n\n"
        + source
    )


def _execute_cadquery(source: str, params: dict[str, float], out_dir: Path, *, timeout_s: float) -> SandboxResult:
    script = out_dir / "model.py"
    script.write_text(_with_parameters(source, params, "cadquery"), encoding="utf-8")
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "photo_to_print.cad.runner", str(script)],
            cwd=str(out_dir),
            env=_safe_env(params, out_dir),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", "replace")
        return SandboxResult(
            ok=False,
            stderr=f"CAD sandbox timed out after {timeout_s:.0f}s",
            stdout=str(stdout)[:4000],
            language="cadquery",
            source_path=script,
        )
    if completed.returncode != 0:
        return SandboxResult(
            ok=False,
            stderr=(completed.stderr or "CAD script failed")[-4000:],
            stdout=(completed.stdout or "")[-2000:],
            language="cadquery",
            source_path=script,
        )
    result_path = out_dir / "result.json"
    if not result_path.is_file() or not (out_dir / "raw.stl").is_file() or not (out_dir / "model.step").is_file():
        return _fail("cadquery", "CAD runner exited 0 without STL and STEP exports", script)
    meta = json.loads(result_path.read_text(encoding="utf-8"))
    return SandboxResult(
        ok=True,
        stderr="",
        stdout=completed.stdout or "",
        language="cadquery",
        stl_path=out_dir / "raw.stl",
        step_path=out_dir / "model.step",
        source_path=script,
        volume_mm3=float(meta["volume_mm3"]),
        bbox_mm=[float(v) for v in meta["bbox_mm"]],
    )


def _execute_openscad(source: str, params: dict[str, float], out_dir: Path, *, timeout_s: float) -> SandboxResult:
    binary = shutil.which("openscad")
    script = out_dir / "model.scad"
    script.write_text(_with_parameters(source, params, "openscad"), encoding="utf-8")
    if binary is None:
        return _fail(
            "openscad",
            "OpenSCAD is not installed. Rewrite the part as CadQuery.",
            script,
        )
    stl_path = out_dir / "raw.stl"
    try:
        completed = subprocess.run(
            [binary, "-o", str(stl_path), str(script)],
            cwd=str(out_dir),
            env=_safe_env(params, out_dir),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _fail("openscad", f"OpenSCAD timed out after {timeout_s:.0f}s", script)
    if completed.returncode != 0 or not stl_path.is_file():
        detail = (completed.stderr or completed.stdout or "OpenSCAD failed")[-4000:]
        return _fail("openscad", detail, script)
    return SandboxResult(
        ok=True,
        stderr="",
        stdout=completed.stdout or "",
        language="openscad",
        stl_path=stl_path,
        step_path=None,
        source_path=script,
    )
