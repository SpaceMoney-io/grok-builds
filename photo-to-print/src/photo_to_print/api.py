"""HTTP API and the static web app. Jobs live in the data directory for this process."""

from __future__ import annotations

import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from photo_to_print.catalog import get_sample, list_samples
from photo_to_print.config import Settings, load_settings
from photo_to_print.errors import PhotoToPrintError
from photo_to_print.grok_client import GrokClient, _redact_credentials, sniff_mime
from photo_to_print.pipeline import BuildResult, analyze_photos, build
from photo_to_print.spec import PartSpec

_MAX_BYTES = 20 * 1024 * 1024
_FILE_NAMES = {
    "model.stl",
    "model.3mf",
    "model.step",
    "model.py",
    "model.scad",
    "print_report.json",
    "spec.json",
    "attempts.json",
}


class Job:
    def __init__(self, job_id: str, directory: Path, spec: PartSpec, images: list[bytes], demo_name: str | None):
        self.id = job_id
        self.directory = directory
        self.spec = spec
        self.images = images
        self.demo_name = demo_name
        self.result: BuildResult | None = None


class JobStore:
    def __init__(self, root: Path):
        self.root = root
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def add(self, spec: PartSpec, images: list[bytes], demo_name: str | None) -> Job:
        job_id = uuid.uuid4().hex[:12]
        directory = self.root / job_id
        directory.mkdir(parents=True, exist_ok=True)
        job = Job(job_id, directory, spec, images, demo_name)
        with self._lock:
            self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise PhotoToPrintError(f"Unknown job {job_id}.")
        return job


class BuildBody(BaseModel):
    category: str | None = None
    dimensions: dict[str, float] = Field(default_factory=dict)
    accept_estimates: bool = False


def _read_upload(upload: UploadFile) -> bytes:
    data = upload.file.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise PhotoToPrintError(f"{upload.filename or 'A photo'} is larger than 20 MB.")
    if not data:
        raise PhotoToPrintError("An uploaded photo was empty.")
    sniff_mime(data)
    if not data.startswith((b"\x89PNG", b"\xff\xd8\xff")) and not (data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
        raise PhotoToPrintError("Upload PNG, JPEG, or WebP photos.")
    return data


def _payload(job: Job, result: BuildResult | None = None) -> dict:
    body: dict = {
        "job_id": job.id,
        "demo": job.demo_name is not None,
        "sample": job.demo_name,
        "spec": job.spec.model_dump(mode="json"),
    }
    if result is not None:
        job.result = result
        job.spec = result.spec
        body["spec"] = result.spec.model_dump(mode="json")
        body["report"] = result.report
        body["attempts"] = result.summary()["attempts"]
        files = {}
        for name in _FILE_NAMES:
            if (job.directory / name).is_file():
                files[name] = f"/api/jobs/{job.id}/files/{name}"
        views = job.directory / "views"
        if views.is_dir():
            files["views"] = {
                path.stem: f"/api/jobs/{job.id}/files/views/{path.name}"
                for path in sorted(views.glob("*.png"))
            }
        body["files"] = files
    return body


def create_app(settings: Settings | None = None, client: GrokClient | None = None) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(title="photo-to-print", version="0.1.0")
    app.state.settings = settings
    app.state.client = client if client is not None else GrokClient(settings)
    app.state.jobs = JobStore(settings.data_dir)

    @app.exception_handler(PhotoToPrintError)
    def _expected(_request, exc: PhotoToPrintError):
        return JSONResponse(status_code=exc.status, content={"error": _redact_credentials(str(exc))})

    @app.get("/api/health")
    def health():
        return {
            "ok": True,
            "vision_model": settings.vision_model,
            "image_model": settings.image_model,
            "vision_endpoint": f"{settings.base_url}/responses",
            "image_endpoint": f"{settings.base_url}/images/edits",
            "api_key_configured": settings.api_key_configured,
            "reconstructor": settings.reconstructor,
            "bed_mm": list(settings.bed_mm),
            "cad_attempts": settings.cad_attempts,
        }

    @app.get("/api/samples")
    def samples():
        return {
            "samples": [
                {"name": sample.name, "title": sample.title, "blurb": sample.blurb}
                for sample in list_samples(settings.root)
            ]
        }

    @app.get("/api/samples/{name}/photo")
    def sample_photo(name: str):
        sample = get_sample(settings.root, name)
        return FileResponse(sample.photo, media_type="image/png")

    @app.post("/api/samples/{name}/analyze")
    def analyze_sample(name: str):
        sample = get_sample(settings.root, name)
        spec = sample.vision_spec()
        photo = sample.photo.read_bytes()
        job = app.state.jobs.add(spec, [photo], demo_name=sample.name)
        return _payload(job)

    @app.post("/api/analyze")
    def analyze(
        images: list[UploadFile] = File(...),
        mode: str = Form("auto"),
        notes: str = Form(""),
    ):
        if not images:
            raise PhotoToPrintError("Add at least one photo.")
        if len(images) > 5:
            raise PhotoToPrintError("Upload at most 5 photos.")
        blobs = [_read_upload(item) for item in images]
        spec = analyze_photos(app.state.client, blobs, notes, mode)
        job = app.state.jobs.add(spec, blobs, demo_name=None)
        return _payload(job)

    @app.post("/api/jobs/{job_id}/build")
    def build_job(job_id: str, body: BuildBody):
        job = app.state.jobs.get(job_id)
        spec = job.spec
        if body.category in {"mechanical", "organic"}:
            spec = spec.model_copy(update={"category": body.category})
        cad_source = None
        preset_views = None
        if job.demo_name:
            sample = get_sample(settings.root, job.demo_name)
            if spec.category == "mechanical":
                if sample.cad_path is None:
                    raise PhotoToPrintError(
                        "This offline sample has no parametric script. Keep it on the organic path, "
                        "or set XAI_API_KEY and upload a photo so Grok can write CAD."
                    )
                cad_source = sample.cad_path.read_text(encoding="utf-8")
            else:
                paths = sample.view_paths()
                if "front" not in paths:
                    raise PhotoToPrintError(
                        "This offline sample has no multi-view images. Keep it on the mechanical path, "
                        "or set XAI_API_KEY so Grok Imagine can draw the views."
                    )
                preset_views = {name: path.read_bytes() for name, path in paths.items()}
        result = build(
            spec,
            job.images,
            job.directory,
            settings,
            None if job.demo_name else app.state.client,
            cad_source=cad_source,
            preset_views=preset_views,
            accept_estimates=body.accept_estimates,
            overrides=body.dimensions,
        )
        return _payload(job, result)

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = app.state.jobs.get(job_id)
        return _payload(job, job.result)

    @app.get("/api/jobs/{job_id}/files/{name}")
    def download(job_id: str, name: str):
        if name not in _FILE_NAMES:
            raise PhotoToPrintError("That file is not available.")
        path = app.state.jobs.get(job_id).directory / name
        if not path.is_file():
            raise PhotoToPrintError(f"{name} has not been built.")
        return FileResponse(path, filename=name)

    @app.get("/api/jobs/{job_id}/files/views/{name}")
    def download_view(job_id: str, name: str):
        if "/" in name or not name.endswith(".png"):
            raise PhotoToPrintError("Unknown view.")
        path = app.state.jobs.get(job_id).directory / "views" / name
        if not path.is_file():
            raise PhotoToPrintError("That view was not produced.")
        return FileResponse(path, media_type="image/png")

    web = settings.root / "web"
    if web.is_dir():

        @app.get("/")
        def index():
            return FileResponse(web / "index.html")

        app.mount("/assets", StaticFiles(directory=web), name="assets")
    return app


app = create_app()
