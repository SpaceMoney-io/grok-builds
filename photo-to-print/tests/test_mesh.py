import io
import zipfile

import numpy as np
import pytest
import trimesh
from trimesh.transformations import rotation_matrix

from photo_to_print.mesh.exporting import write_3mf, write_stl
from photo_to_print.mesh.repair import orient_flat_base, repair_mesh


def _open_box() -> trimesh.Trimesh:
    box = trimesh.creation.box((10, 10, 10))
    keep = np.ones(len(box.faces), dtype=bool)
    keep[-1] = False
    opened = box.submesh([np.nonzero(keep)[0]], append=True)
    assert not opened.is_watertight
    return opened


def test_repair_closes_a_hole_and_keeps_the_volume():
    repaired = repair_mesh(_open_box())
    assert repaired.is_watertight
    assert repaired.is_winding_consistent
    assert repaired.volume == pytest.approx(1000, rel=0.02)


def test_normals_come_out_pointing_to_a_positive_volume():
    box = trimesh.creation.box((10, 20, 30))
    box.invert()
    assert box.volume < 0
    repaired = repair_mesh(box)
    assert repaired.volume > 0
    assert repaired.is_winding_consistent


def test_orient_puts_a_rotated_box_on_a_flat_base():
    box = trimesh.creation.box((10, 20, 30))
    box.apply_transform(rotation_matrix(np.deg2rad(25), [1, 0, 0]))
    seated = orient_flat_base(box)
    assert float(seated.bounds[0, 2]) == pytest.approx(0, abs=1e-6)
    band = seated.vertices[:, 2] < 0.2
    assert int(band.sum()) >= 3
    assert float(seated.vertices[band, 2].std()) < 0.05
    assert abs(float(seated.volume)) == pytest.approx(6000, rel=0.01)


def test_stl_and_3mf_round_trip(tmp_path):
    box = trimesh.creation.box((10, 20, 30))
    stl_path = tmp_path / "model.stl"
    write_stl(box, stl_path)
    loaded = trimesh.load(stl_path, force="mesh")
    assert loaded.is_watertight
    assert abs(loaded.volume - 6000) < 1
    path = tmp_path / "model.3mf"
    write_3mf(box, path)
    payload = path.read_bytes()
    assert payload[:2] == b"PK"
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = set(archive.namelist())
        assert "3D/3dmodel.model" in names
        model = archive.read("3D/3dmodel.model").decode("utf-8")
    assert "<mesh" in model
    reloaded = trimesh.load(io.BytesIO(payload), file_type="3mf", force="mesh")
    assert reloaded.is_watertight
    assert abs(reloaded.volume - 6000) < 1
