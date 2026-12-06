"""Subprocess entry point for one generated CAD script.

The parent process applies the timeout. This process refuses network sockets and
only exposes cadquery and math to the script. It is a local sandbox, not a
hardened jail for untrusted tenants.
"""

from __future__ import annotations

import json
import math
import os
import sys
import traceback

import cadquery


def _block_network() -> None:
    import socket

    class _BlockedSocket(socket.socket):
        def __init__(self, *args, **kwargs):
            raise RuntimeError("network is disabled in the CAD sandbox")

    def _blocked(*_args, **_kwargs):
        raise RuntimeError("network is disabled in the CAD sandbox")

    socket.socket = _BlockedSocket  # type: ignore[misc]
    socket.create_connection = _blocked  # type: ignore[assignment]
    socket.socketpair = _blocked  # type: ignore[assignment]


def _as_shape(model):
    if hasattr(model, "combine"):
        try:
            model = model.combine()
        except Exception:
            pass
    if hasattr(model, "val"):
        model = model.val()
    return model


def _restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".", 1)[0]
    if root not in {"cadquery", "math"}:
        raise ImportError(f"import of {name!r} is blocked in the CAD sandbox")
    return __import__(name, globals, locals, fromlist, level)


def _safe_builtins() -> dict:
    import builtins

    allowed = [
        "abs",
        "all",
        "any",
        "bool",
        "dict",
        "enumerate",
        "float",
        "int",
        "len",
        "list",
        "max",
        "min",
        "pow",
        "print",
        "range",
        "repr",
        "reversed",
        "round",
        "set",
        "sorted",
        "str",
        "sum",
        "tuple",
        "zip",
        "map",
        "filter",
        "isinstance",
        "Exception",
        "ValueError",
        "TypeError",
        "KeyError",
        "IndexError",
        "RuntimeError",
        "ZeroDivisionError",
        "StopIteration",
        "True",
        "False",
        "None",
        "object",
        "divmod",
        "iter",
        "next",
        "id",
    ]
    safe = {name: getattr(builtins, name) for name in allowed}
    safe["__import__"] = _restricted_import
    safe["__build_class__"] = builtins.__build_class__
    return safe


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("usage: python -m photo_to_print.cad.runner model.py", file=sys.stderr)
        return 2
    script_path = argv[0]
    try:
        params = json.loads(os.environ["CAD_PARAMS"])
        if not isinstance(params, dict) or not all(isinstance(v, (int, float)) for v in params.values()):
            raise ValueError("CAD_PARAMS must be a JSON object of numbers")
        params = {str(key): float(value) for key, value in params.items()}
        out_dir = os.environ["CAD_OUT"]
        source = open(script_path, encoding="utf-8").read()
        if len(source) > 100_000:
            raise ValueError("script is longer than 100000 characters")
        _block_network()
        glob = {
            "__builtins__": _safe_builtins(),
            "__name__": "__main__",
            "params": params,
            "cq": cadquery,
            "cadquery": cadquery,
            "math": math,
        }
        exec(compile(source, script_path, "exec"), glob, glob)
        if "model" not in glob or glob["model"] is None:
            raise RuntimeError("script must assign a CadQuery solid to `model`")
        shape = _as_shape(glob["model"])
        volume = float(shape.Volume())
        if volume <= 0:
            raise RuntimeError(f"model volume is {volume}, expected a positive solid")
        bbox = shape.BoundingBox()
        shape = shape.translate(
            (
                -0.5 * (bbox.xmin + bbox.xmax),
                -0.5 * (bbox.ymin + bbox.ymax),
                -bbox.zmin,
            )
        )
        seated = shape.BoundingBox()
        stl_path = os.path.join(out_dir, "raw.stl")
        step_path = os.path.join(out_dir, "model.step")
        cadquery.exporters.export(shape, stl_path)
        cadquery.exporters.export(shape, step_path)
        result = {
            "ok": True,
            "volume_mm3": volume,
            "bbox_mm": [
                seated.xmax - seated.xmin,
                seated.ymax - seated.ymin,
                seated.zmax - seated.zmin,
            ],
        }
        with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as handle:
            json.dump(result, handle)
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
