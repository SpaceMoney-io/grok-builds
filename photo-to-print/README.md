# Photo to print

Upload one or more photos of a physical object and get files a 3D printer can use: **STL** and **3MF**. For a mechanical part you also get editable CAD: a **STEP** file and the parametric source (CadQuery, or OpenSCAD if that is what the model wrote).

This folder is a standalone project. Install it, test it, and run it from here.

## Which path to use

**Mechanical parts** — brackets, plates, enclosures, knobs, clips, adapters, replacement hardware. Grok looks at the photo and returns a structured spec: each feature, a size in millimeters, and a confidence. You edit the numbers. Grok then writes parametric CAD. The app runs that script in a sandbox and, if it errors, sends the traceback back and tries again (three attempts by default).

This path is for shapes that are mostly boxes, holes, and extrusions. It is the one to use when a hole has to fit a screw. It is only as accurate as the dimensions you confirm.

**Organic shapes** — figurines, sculptures, toys, anything freeform. Grok Imagine turns your photo into a front, side, back, and three-quarter view on a plain background. A local reconstructor turns those views into a mesh. The default reconstructor is an orthographic visual hull: fast, CPU-only, no model weights. It follows the silhouette. It does not recover a dent that none of the views show. You can swap in [TripoSR](https://github.com/VAST-AI-Research/TripoSR) (MIT) or your own HTTP backend.

This path is for a printable likeness. It is not a scan and it will not hold a tolerance.

## Be honest about one photo

A single photograph does not contain a measurement. Perspective, lens distortion, and anything hidden on the back all move the numbers. The spec will say so, with a low confidence on sizes it cannot see.

Put a **US coin**, a **ruler**, or an **ISO ID-1 card** (credit-card size, 85.60 × 53.98 mm) in the frame, on the same plane as the part. When the vision model reports that object and a pixel span, the app recomputes millimeters from the known size instead of trusting the model's guess:

| Reference | Size used |
| --- | --- |
| US quarter | 24.26 mm diameter |
| US nickel | 21.21 mm diameter |
| US penny | 19.05 mm diameter |
| US dime | 17.91 mm diameter |
| Card long edge | 85.60 mm |
| Card short edge | 53.98 mm |
| Ruler | the millimeter span the model says it measured |

That is a scale, not a caliper. Confirm the one dimension the part has to hit before you print a fit.

## xAI APIs

The key is `XAI_API_KEY`, from the environment or from a `.env` file in this folder. `.env.example` has empty values. No key is stored in the repo.

Vision and CAD use the Responses API, which is the current text API (Chat Completions is documented as legacy):

- `POST https://api.x.ai/v1/responses`
- Model `grok-4.7` (`XAI_VISION_MODEL`)
- Photos are `input_image` data URLs with `detail: "high"`
- The reply is constrained with `text.format` `json_schema` (`strict: true`)
- `store: false`, so the request is not kept for later continuation
- Reasoning effort defaults to `medium` (`XAI_REASONING_EFFORT`)

Multi-view images use Grok Imagine image edits, not a text model:

- `POST https://api.x.ai/v1/images/edits`
- Model `grok-imagine-image-2.0` (`XAI_IMAGE_MODEL`)
- One photo is sent as `image`. Two to five photos are sent as `images` (the documented multi-image edit; refer to them as `<IMAGE_0>` and so on)
- `aspect_ratio: "1:1"`, `response_format: "b64_json"`
- If the service rejects an optional field, the client retries without `response_format`, `quality`, and `resolution`

Docs used: [image understanding](https://docs.x.ai/developers/model-capabilities/images/understanding), [structured outputs](https://docs.x.ai/developers/model-capabilities/text/structured-outputs), [image generation](https://docs.x.ai/developers/model-capabilities/images/generation), [image editing](https://docs.x.ai/developers/model-capabilities/images/editing), [multi-image editing](https://docs.x.ai/developers/model-capabilities/images/multi-image-editing).

Bundled samples do not call the API. They exist so you can try the printer path with no key.

## Run it

```bash
cd photo-to-print
cp .env.example .env
# put your key in .env if you want live photos

docker compose up --build
```

Open http://localhost:8080.

Without Docker:

```bash
./run.sh
# or
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
photo-to-print --serve
```

CadQuery pulls in Open CASCADE, so the first install is large. The image needs `libgl1` and `libglib2.0`; the Dockerfile installs them.

### Command line

```bash
photo-to-print part.jpg --out ./out --yes
photo-to-print part.jpg side.jpg --mode mechanical --set hole_diameter=8 --out ./out
photo-to-print --sample l-bracket --out ./out
photo-to-print --sample figurine --set overall_z=90 --out ./out
```

Without `--yes`, a live run writes `spec.json` and stops so you can check the estimates. Exit code 2 means "confirm these numbers." `--set name=millimeters` marks that one dimension as yours.

`--sample` builds a bundled drawing and does not call xAI. The fixture script (mechanical) or the fixture views (organic) go through the same sandbox, mesh repair, and exporters as a live run.

## What you get

| File | When |
| --- | --- |
| `model.stl` | Always. Seated on Z=0, repaired, in millimeters. |
| `model.3mf` | Always. Same mesh. |
| `model.step` | Mechanical CadQuery path. The parametric solid, before any mesh-only rescale. |
| `model.py` or `model.scad` | The script that ran, with your millimeters filled in so you can edit it. |
| `print_report.json` | Watertightness, wall estimate, overhangs, bed fit, volume, PLA grams. |
| `views/*.png` | Organic path. The four views that were reconstructed. |

Print checks, for both paths:

- Close holes, fix winding, and rebuild from voxels only if the mesh is still open.
- Seat it on the bed. Organic meshes are also rotated so a flat face is down and a tall shape stays upright. Mechanical meshes keep the CAD orientation when that base is already flat.
- Scale a reconstruction so its height matches the confirmed `overall_z`. A mechanical mesh is scaled only when every overall axis agrees it is off by more than 3%.
- Warn if a sampled wall is under 0.8 mm (`MIN_WALL_MM`).
- Warn if more than about 2% of the surface overhangs more than 45° from vertical (`OVERHANG_DEG`). The face sitting on the bed is not an overhang.
- Compare the bounding box with the printer bed, default 256×256×256 mm (`PRINTER_BED_MM`).
- Report volume and solid PLA grams at 1.24 g/cm³ (`PLA_DENSITY_G_CM3`). That is the mesh volume, not a sliced toolpath. Infill and shells will use less.

## Image to mesh

`PHOTO_TO_PRINT_RECONSTRUCTOR` picks the backend. All of them take the same view images and return a mesh.

| Name | What it is | License | Hardware |
| --- | --- | --- | --- |
| `visual_hull` (default) | Carve front/side/back silhouettes into voxels, then marching cubes. The three-quarter view is kept but not carved, because it is not orthographic. | The code in this repo is MIT. The method is classical geometry, not a trained model. | CPU, seconds |
| `triposr` | [TripoSR](https://github.com/VAST-AI-Research/TripoSR), weights [`stabilityai/TripoSR`](https://huggingface.co/stabilityai/TripoSR). Single-image, so it uses the front view. | MIT (Stability AI and Tripo AI), including the published weights. | CPU works, slowly. GPU is what the authors timed. Default grid here is 128; upstream uses 256. |
| `http` | `POST` the PNGs as a repeated multipart field `images` (`front.png`, …). The body you get back is a binary STL. | Whatever you run. | Your GPU box or a hosted model. |

Other open models, if you wrap one behind `http`:

- [TRELLIS.2](https://github.com/microsoft/TRELLIS.2) — MIT, Microsoft, wants a large GPU.
- [TripoSG](https://github.com/VAST-AI-Research/TripoSG) — MIT, GPU.
- [InstantMesh](https://github.com/TencentARC/InstantMesh) — Apache-2.0, GPU.
- Hunyuan3D 2.1 — Tencent community license, not for the EU, UK, or South Korea, GPU.
- Stable Fast 3D — Stability AI Community License, GPU. Not MIT.

TripoSR is not on PyPI. Clone the upstream repo, install its requirements (a CPU build of PyTorch is enough), and start this app from that environment with `PHOTO_TO_PRINT_RECONSTRUCTOR=triposr`. The first call downloads the checkpoint from Hugging Face. If the package is missing, the error says that, and `visual_hull` remains the default so the app still runs.

Set `PHOTO_TO_PRINT_RECONSTRUCTOR=http` and `PHOTO_TO_PRINT_RECONSTRUCTOR_URL` to point at your own service.

## Samples

`samples/` has three original drawings, not photographs:

- `l-bracket` — an L next to a card outline. 5 px/mm, so the 428 px card edge is 85.60 mm and the foot is 80 mm. Depth is an estimate. `expected_geometry.json` is the fused solid: 29280 mm³, 80 × 30 × 50 mm.
- `knob` — a disk and a hole next to a quarter outline. Diameter and hole come from the coin. Height is an estimate.
- `figurine` — a two-lobe blob, plus front/side/back/three-quarter silhouettes. `expected_geometry.json` is the visual hull scaled to 80 mm tall.

Regenerate the drawings with `python scripts/make_samples.py`. Add `--geometry` to refresh the figurine mesh numbers. The parametric scripts in `reference_model.py` are what the offline sample builds.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

They do not call xAI. A fake client checks the request path, model id, image content type, and JSON schema. Other tests cover spec parsing and reference scaling, the CadQuery sandbox (blocked imports, timeout, STEP/STL), the retry loop, STL and 3MF, hole closing and base orientation, wall thickness, overhangs, bed fit, PLA grams, the visual hull, the HTTP backend swap, and the three samples.

## Layout

```
photo-to-print/
  src/photo_to_print/    package: spec, Grok client, CAD sandbox, mesh, reconstructors, API, CLI
  web/                   one-page app, three.js r170 (MIT) for the STL preview
  samples/               drawings and expected specs
  tests/
  docker-compose.yml
  Dockerfile
  run.sh
```

The web app is upload, a dimension table, an in-browser preview (drag to orbit, wheel to zoom), warnings, and download links. Buttons under the upload run the bundled samples with no key.

## Limits

- One photo gives approximate dimensions. A confirmed measurement is what makes a mechanical part accurate. The reference object improves scale and still leaves perspective error.
- Grok writes CAD from the spec and the photo. It does not measure edges in the kernel. Complex parts (a sculpted handle with a precise bore) need the bore typed in.
- The sandbox is a subprocess with a timeout, no inherited API key, sockets disabled, and imports limited to `cadquery` and `math`. That is enough for a local tool. Do not put this server on the public internet and treat it as a jail.
- OpenSCAD is the fallback language. This image does not install the OpenSCAD binary; if the model emits OpenSCAD and the binary is missing, the error asks for CadQuery and the retry uses that.
- STEP matches the CadQuery solid. STL and 3MF are the mesh after seating and repair. If the mesh was auto-scaled because the solid did not match the confirmed size, the report says the STEP was not scaled.
- Wall thickness is a few hundred inward rays, not a slicer. Overhangs assume the seated base is the build plate and do not plan support.
- PLA grams are `volume_mm³ / 1000 × 1.24`. No infill, no perimeters, no supports.
- The visual hull drops concavities and is only as consistent as the four generated views. Imagine can change proportions between views; the hull is their intersection and can come out smaller than the object.
- TripoSR, when you enable it, is a likeness from one view. It is slow on CPU and not dimensionally exact.
- Image inputs follow the documented limits: PNG, JPEG, WebP, or ICO, at least 8 px on a side and 512 px total, up to 25 MiB. Tiny uploads are scaled up before they are sent. At most five photos are sent to Imagine, because that endpoint caps source images at five.
