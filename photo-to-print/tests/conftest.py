from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from photo_to_print.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def settings(tmp_path):
    base = load_settings()
    return replace(base, data_dir=tmp_path / "data", api_key="test-key", root=ROOT)
