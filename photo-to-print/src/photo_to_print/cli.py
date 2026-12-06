"""Command line. `photo-to-print part.jpg --out ./out` is the live path."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from photo_to_print.catalog import get_sample, list_samples
from photo_to_print.config import load_settings
from photo_to_print.errors import NeedsConfirmation, PhotoToPrintError
from photo_to_print.grok_client import GrokClient
from photo_to_print.pipeline import analyze_photos, build


def _read_photo(path: Path) -> bytes:
    data = path.read_bytes()
    png = data.startswith(b"\x89PNG\r\n\x1a\n")
    jpeg = data.startswith(b"\xff\xd8\xff")
    webp = data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    if not (png or jpeg or webp):
        raise PhotoToPrintError(f"{path} is not a PNG, JPEG, or WebP photo.")
    return data


def _parse_sets(items: list[str]) -> dict[str, float]:
    parsed: dict[str, float] = {}
    for item in items:
        if "=" not in item:
            raise PhotoToPrintError(f"--set expects name=millimeters, got {item!r}.")
        name, raw = item.split("=", 1)
        try:
            parsed[name.strip()] = float(raw)
        except ValueError as exc:
            raise PhotoToPrintError(f"--set value for {name!r} is not a number.") from exc
    return parsed


def _print_spec(spec) -> None:
    print(f"{spec.name}  ({spec.category})")
    if spec.summary:
        print(spec.summary)
    reference = spec.reference
    if reference.present:
        scale = f"  {spec.mm_per_pixel:.4f} mm/px" if spec.mm_per_pixel else ""
        print(f"Reference: {reference.kind}{scale}")
    print(f"{'dimension':<20} {'mm':>10}  {'source':<12} confidence")
    for item in spec.dimensions:
        print(f"{item.name:<20} {item.value_mm:10.2f}  {item.source:<12} {item.confidence:.2f}  {item.description}")
    for warning in spec.warnings:
        print(f"warning: {warning}")


def _print_result(result) -> None:
    report = result.report
    bbox = report.get("bbox_mm") or [0, 0, 0]
    print(
        f"Mesh {bbox[0]:.1f} × {bbox[1]:.1f} × {bbox[2]:.1f} mm, "
        f"{report.get('volume_mm3', 0):.0f} mm³, "
        f"about {report.get('pla_grams', 0):.1f} g of solid PLA."
    )
    for warning in report.get("warnings") or []:
        print(f"warning: {warning}")
    out = result.output_dir
    if out is not None:
        for name in ("model.stl", "model.3mf", "model.step", "model.py", "model.scad", "print_report.json"):
            path = out / name
            if path.is_file():
                print(path)


def main(argv: list[str] | None = None, client: GrokClient | None = None) -> int:
    settings = load_settings()
    parser = argparse.ArgumentParser(
        prog="photo-to-print",
        description="Turn photos into STL and 3MF, and into STEP plus parametric CAD for mechanical parts.",
    )
    parser.add_argument("images", nargs="*", type=Path, help="One or more photos of the object")
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--mode", choices=["auto", "mechanical", "organic"], default="auto")
    parser.add_argument("--notes", default="", help="Extra notes, for example a measurement you already took")
    parser.add_argument("--yes", action="store_true", help="Build even when some dimensions are still estimates")
    parser.add_argument("--set", action="append", default=[], metavar="NAME=MM", help="Override one dimension")
    parser.add_argument(
        "--sample",
        choices=[sample.name for sample in list_samples(settings.root)] or None,
        help="Build a bundled drawing without calling xAI",
    )
    parser.add_argument("--serve", action="store_true", help="Run the web app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    try:
        if args.serve:
            import uvicorn

            uvicorn.run(create_server(), host=args.host, port=args.port)
            return 0
        overrides = _parse_sets(args.set)
        if args.sample:
            sample = get_sample(settings.root, args.sample)
            spec = sample.vision_spec()
            if args.mode in {"mechanical", "organic"}:
                spec = spec.model_copy(update={"category": args.mode})
            cad_source = sample.cad_path.read_text(encoding="utf-8") if sample.cad_path and spec.category == "mechanical" else None
            views = {name: path.read_bytes() for name, path in sample.view_paths().items()} if spec.category == "organic" else None
            if spec.category == "organic" and not views:
                raise PhotoToPrintError(f"Sample {sample.name} has no views for the organic path.")
            if spec.category == "mechanical" and cad_source is None:
                raise PhotoToPrintError(f"Sample {sample.name} has no CAD script for the mechanical path.")
            result = build(
                spec,
                [sample.photo.read_bytes()],
                args.out,
                settings,
                None,
                cad_source=cad_source,
                preset_views=views,
                accept_estimates=True,
                overrides=overrides,
            )
            _print_spec(result.spec)
            _print_result(result)
            return 0
        if not args.images:
            parser.error("give one or more photos, or pass --sample, or pass --serve")
        blobs = [_read_photo(path) for path in args.images]
        grok = client or GrokClient(settings)
        spec = analyze_photos(grok, blobs, args.notes, args.mode)
        try:
            result = build(
                spec,
                blobs,
                args.out,
                settings,
                grok,
                accept_estimates=args.yes,
                overrides=overrides,
            )
        except NeedsConfirmation:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
            _print_spec(spec)
            print(f"Wrote {args.out / 'spec.json'}.")
            print("Pass --yes to build from these estimates, or --set name=mm for each one you measured.")
            return 2
        _print_spec(result.spec)
        _print_result(result)
        return 0
    except PhotoToPrintError as exc:
        print(exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 1


def create_server():
    from photo_to_print.api import create_app

    return create_app(load_settings())


if __name__ == "__main__":
    raise SystemExit(main())
