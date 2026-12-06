"""Runtime settings from the environment. The API key is never written to disk by this app."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def project_root() -> Path:
    override = os.environ.get("PHOTO_TO_PRINT_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    here = Path(__file__).resolve()
    for candidate in here.parents:
        if (candidate / "web" / "index.html").is_file() and (candidate / "samples").is_dir():
            return candidate
    return here.parents[2]


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _bed() -> tuple[float, float, float]:
    raw = os.environ.get("PRINTER_BED_MM", "256,256,256")
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) != 3:
        raise ValueError("PRINTER_BED_MM must be three comma-separated millimeters, e.g. 256,256,256")
    bed = tuple(float(p) for p in parts)
    if any(v <= 0 for v in bed):
        raise ValueError("PRINTER_BED_MM values must be positive")
    return bed  # type: ignore[return-value]


@dataclass(frozen=True)
class Settings:
    api_key: str
    base_url: str
    vision_model: str
    image_model: str
    reasoning_effort: str
    image_quality: str
    image_resolution: str
    timeout_s: float
    cad_timeout_s: float
    cad_attempts: int
    bed_mm: tuple[float, float, float]
    min_wall_mm: float
    overhang_deg: float
    pla_density_g_cm3: float
    reconstructor: str
    reconstructor_url: str
    triposr_resolution: int
    voxel_grid: int
    root: Path
    data_dir: Path

    @property
    def api_key_configured(self) -> bool:
        return bool(self.api_key.strip())


def load_settings() -> Settings:
    root = project_root()
    _load_dotenv(root / ".env")
    data = os.environ.get("PHOTO_TO_PRINT_DATA")
    data_dir = Path(data).expanduser().resolve() if data else root / "data"
    return Settings(
        api_key=os.environ.get("XAI_API_KEY", ""),
        base_url=os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/"),
        vision_model=os.environ.get("XAI_VISION_MODEL", "grok-4.7"),
        image_model=os.environ.get("XAI_IMAGE_MODEL", "grok-imagine-image-2.0"),
        reasoning_effort=os.environ.get("XAI_REASONING_EFFORT", "medium"),
        image_quality=os.environ.get("XAI_IMAGE_QUALITY", "medium"),
        image_resolution=os.environ.get("XAI_IMAGE_RESOLUTION", "1k"),
        timeout_s=_float("XAI_TIMEOUT_S", 180),
        cad_timeout_s=_float("CAD_TIMEOUT_S", 30),
        cad_attempts=max(1, _int("CAD_MAX_ATTEMPTS", 3)),
        bed_mm=_bed(),
        min_wall_mm=_float("MIN_WALL_MM", 0.8),
        overhang_deg=_float("OVERHANG_DEG", 45),
        pla_density_g_cm3=_float("PLA_DENSITY_G_CM3", 1.24),
        reconstructor=os.environ.get("PHOTO_TO_PRINT_RECONSTRUCTOR", "visual_hull").strip().lower(),
        reconstructor_url=os.environ.get("PHOTO_TO_PRINT_RECONSTRUCTOR_URL", "").strip(),
        triposr_resolution=max(32, _int("PHOTO_TO_PRINT_TRIPOSR_RESOLUTION", 128)),
        voxel_grid=max(24, _int("PHOTO_TO_PRINT_VOXEL_GRID", 64)),
        root=root,
        data_dir=data_dir,
    )
