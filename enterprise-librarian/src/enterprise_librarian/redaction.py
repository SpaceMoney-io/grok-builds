from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load():
    if "bridge.filter" in sys.modules:
        return sys.modules["bridge.filter"]
    local = Path(__file__).resolve().parents[2] / "adapters" / "bridge" / "filter.py"
    if local.is_file():
        path = local
        spec = None
    else:
        spec = importlib.util.find_spec("bridge")
    if spec is not None and spec.submodule_search_locations:
        path = Path(next(iter(spec.submodule_search_locations))) / "filter.py"
    else:
        path = local
    module_spec = importlib.util.spec_from_file_location("_enterprise_librarian_filter", path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


_filter = _load()
redact_pii = _filter.redact_pii
redact_object = _filter.redact_object
RedactingLogFilter = _filter.RedactingLogFilter
