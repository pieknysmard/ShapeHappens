import numpy as np
import pytest
import trimesh
import manifold3d
from shapely.geometry import box
from backend.geometry.cookie import cutting_wall
from backend.geometry.validation import export_validated
from backend.models import Settings
from pydantic import ValidationError


def test_bevel_has_sloped_faces_and_narrower_top_with_same_wall_height():
    wall = box(0, 0, 20, 20).difference(box(1, 1, 19, 19))
    settings = Settings(mode='cookie')
    solid = manifold3d.Manifold.batch_boolean(cutting_wall(wall, settings), manifold3d.OpType.Add)
    native = solid.to_mesh64()
    mesh = trimesh.Trimesh(vertices=np.asarray(native.vert_properties)[:, :3], faces=np.asarray(native.tri_verts), process=True)
    mesh, _ = export_validated(mesh)
    assert mesh.bounds[:, 2] == pytest.approx([0, 7])
    top = mesh.triangles[np.all(np.isclose(mesh.triangles[:, :, 2], 7), axis=1)]
    assert top[:, :, 0].min() == pytest.approx(.241)
    assert top[:, :, 0].max() == pytest.approx(19.759)
    assert np.any((abs(mesh.face_normals[:, 2]) > .01) & (abs(mesh.face_normals[:, 2]) < .99))
    assert mesh.volume < wall.area * 7


def test_round_vent_limit_is_enforced_on_backend():
    with pytest.raises(ValidationError):
        Settings(mode='cookie', vent_diameter=1.51)


@pytest.mark.parametrize('outline', ['rectangle', 'concave'])
def test_sharp_edge_has_no_flat_top_land_and_exports(outline):
    outer = box(0, 0, 20, 20)
    if outline == 'concave':
        outer = outer.difference(box(10, 10, 21, 21))
    wall = outer.difference(outer.buffer(-1))
    settings = Settings(mode='cookie', cutting_edge='sharp')
    solid = manifold3d.Manifold.batch_boolean(cutting_wall(wall, settings), manifold3d.OpType.Add)
    native = solid.to_mesh64()
    mesh = trimesh.Trimesh(vertices=np.asarray(native.vert_properties)[:, :3], faces=np.asarray(native.tri_verts), process=True)
    mesh, _ = export_validated(mesh)
    assert mesh.bounds[:, 2] == pytest.approx([0, 7])
    assert not np.any(np.all(np.isclose(mesh.triangles[:, :, 2], 7), axis=1))
    assert np.any(np.isclose(mesh.vertices[:, 2], 7))
    assert mesh.body_count == 1


def test_profile_default_and_saved_settings_remain_reversible():
    settings = Settings(mode='cookie')
    assert settings.cutting_edge == 'bevel'
    sharp = Settings(**{**settings.model_dump(), 'cutting_edge': 'sharp'})
    assert Settings.model_validate_json(sharp.model_dump_json()).cutting_edge == 'sharp'
    assert Settings(**{**sharp.model_dump(), 'cutting_edge': 'bevel'}) == settings
    with pytest.raises(ValidationError):
        Settings(mode='cookie', cutting_edge='sharp', chamfer_height=0)
