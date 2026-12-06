"""Pluggable image-to-mesh backends.

visual_hull
    Classical orthographic carving. No weights. Default. Runs on CPU.
triposr
    TripoSR (MIT, Stability AI and Tripo AI). Optional. CPU or GPU.
    https://github.com/VAST-AI-Research/TripoSR
    Weights: https://huggingface.co/stabilityai/TripoSR (MIT)
http
    POST the view images to your own GPU or hosted reconstructor and read back an STL.
"""

from __future__ import annotations

import importlib.util
import io
from typing import Callable

import httpx
import trimesh
from PIL import Image

from photo_to_print.config import Settings
from photo_to_print.errors import BuildError, ConfigError
from photo_to_print.organic.visual_hull import Reconstruction, reconstruct_views

Poster = Callable[..., httpx.Response]


class VisualHullReconstructor:
    name = "visual_hull"
    license_name = "MIT (implementation in this project; the algorithm is classical geometry)"

    def __init__(self, grid: int = 64):
        self.grid = grid

    def reconstruct(self, views: dict[str, bytes]) -> Reconstruction:
        images = {name: Image.open(io.BytesIO(blob)) for name, blob in views.items()}
        try:
            return reconstruct_views(images, self.grid)
        finally:
            for image in images.values():
                image.close()


class HttpReconstructor:
    """Swap-in for a GPU process or a hosted reconstructor.

    Request: multipart POST, repeated file field ``images``. Each filename is the
    view name plus ``.png`` (front.png, side.png, back.png, three_quarter.png).
    Response: a binary STL.
    """

    name = "http"
    license_name = "whatever the server you point at uses"

    def __init__(self, url: str, timeout_s: float, poster: Poster | None = None):
        self.url = url
        self.timeout_s = timeout_s
        self._poster = poster or httpx.post

    def reconstruct(self, views: dict[str, bytes]) -> Reconstruction:
        files = [("images", (f"{name}.png", blob, "image/png")) for name, blob in views.items()]
        try:
            response = self._poster(self.url, files=files, timeout=self.timeout_s)
        except httpx.HTTPError as exc:
            raise BuildError(f"Reconstructor at {self.url} failed: {exc}") from exc
        if response.status_code >= 400:
            raise BuildError(f"Reconstructor at {self.url} returned {response.status_code}.")
        mesh = trimesh.load(io.BytesIO(response.content), file_type="stl", force="mesh")
        if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
            raise BuildError("The reconstructor did not return a triangle mesh.")
        return Reconstruction(mesh=mesh, warnings=[], name=self.name)


class TripoSRReconstructor:
    """Single-image TripoSR. MIT license for the code and the published weights.

    The package is the upstream repo, not a pip distribution. Clone
    https://github.com/VAST-AI-Research/TripoSR , install its requirements
    (PyTorch CPU works), and run this app from that environment with
    PHOTO_TO_PRINT_RECONSTRUCTOR=triposr. The first call downloads
    stabilityai/TripoSR from Hugging Face.

    TripoSR is a single-image model. This uses the front view. The other views
    are still saved next to the mesh. On CPU, resolution defaults to 128
    (upstream uses 256) because the higher grid is very slow without a GPU.
    """

    name = "triposr"
    license_name = "MIT (Stability AI and Tripo AI)"
    model_id = "stabilityai/TripoSR"

    def __init__(self, resolution: int = 128):
        self.resolution = resolution

    @staticmethod
    def available() -> bool:
        return importlib.util.find_spec("tsr") is not None and importlib.util.find_spec("torch") is not None

    def reconstruct(self, views: dict[str, bytes]) -> Reconstruction:
        if not self.available():
            raise BuildError(
                "TripoSR is not installed. The model is MIT licensed (Stability AI and Tripo AI): "
                "https://github.com/VAST-AI-Research/TripoSR and "
                "https://huggingface.co/stabilityai/TripoSR . "
                "Clone the repo, install its requirements, and set PHOTO_TO_PRINT_RECONSTRUCTOR=triposr. "
                "The default visual_hull backend needs none of that."
            )
        image = self._prepare(views.get("front") or next(iter(views.values())))
        mesh = self._run(image)
        return Reconstruction(
            mesh=mesh,
            warnings=[
                "TripoSR reconstructs a likeness from the front view. It is not a measured solid, "
                "and it runs slowly on CPU."
            ],
            name=self.name,
        )

    def _prepare(self, blob: bytes) -> Image.Image:
        import numpy as np

        image = Image.open(io.BytesIO(blob)).convert("RGBA")
        try:
            from tsr.utils import remove_background, resize_foreground

            try:
                import rembg

                image = remove_background(image, rembg.new_session())
            except Exception:
                image = _white_to_alpha(image)
            image = resize_foreground(image, 0.85)
            array = np.array(image).astype("float32") / 255.0
            if array.shape[-1] == 4:
                array = array[:, :, :3] * array[:, :, 3:4] + (1.0 - array[:, :, 3:4]) * 0.5
            return Image.fromarray((array * 255.0).astype("uint8"))
        except Exception:
            composited = _white_to_alpha(image.convert("RGBA"))
            array = np.array(composited).astype("float32") / 255.0
            array = array[:, :, :3] * array[:, :, 3:4] + (1.0 - array[:, :, 3:4]) * 0.5
            return Image.fromarray((array * 255.0).astype("uint8"))

    def _run(self, image: Image.Image) -> trimesh.Trimesh:
        import torch
        from tsr.system import TSR

        device = "cuda:0" if torch.cuda.is_available() else "cpu"
        model = TSR.from_pretrained(self.model_id, config_name="config.yaml", weight_name="model.ckpt")
        model.renderer.set_chunk_size(8192)
        model.to(device)
        with torch.no_grad():
            scene = model([image], device=device)
        extracted = model.extract_mesh(scene, True, resolution=self.resolution)[0]
        if isinstance(extracted, trimesh.Trimesh):
            return extracted
        import numpy as np

        return trimesh.Trimesh(
            vertices=np.asarray(extracted.vertices),
            faces=np.asarray(extracted.faces),
            process=False,
        )


def _white_to_alpha(image: Image.Image) -> Image.Image:
    import numpy as np

    array = np.array(image.convert("RGBA"))
    distance = np.abs(array[:, :, :3].astype("int16") - 255).sum(axis=2)
    array[:, :, 3] = np.where(distance < 30, 0, 255).astype("uint8")
    return Image.fromarray(array)


def get_reconstructor(settings: Settings):
    name = settings.reconstructor
    if name in {"visual_hull", "visual-hull", "hull"}:
        return VisualHullReconstructor(settings.voxel_grid)
    if name == "triposr":
        return TripoSRReconstructor(settings.triposr_resolution)
    if name == "http":
        if not settings.reconstructor_url:
            raise ConfigError("Set PHOTO_TO_PRINT_RECONSTRUCTOR_URL to use the http reconstructor.")
        return HttpReconstructor(settings.reconstructor_url, settings.timeout_s)
    raise ConfigError(
        f"Unknown PHOTO_TO_PRINT_RECONSTRUCTOR={name!r}. Use visual_hull, triposr, or http."
    )
