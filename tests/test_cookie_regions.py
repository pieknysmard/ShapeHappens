import base64
import io
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.geometry.cookie import build
from backend.geometry.validation import export_validated
from backend.imaging.segment import InputError, segment
from backend.main import app
from backend.models import Settings
from tests.samples import encoded


def divided_outline(regions):
    image = Image.new('RGB', (256, 160), 'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 236, 140), fill='blue', outline='red', width=5)
    dividers = [20 + round(216 * i / regions) for i in range(1, regions)]
    for x in dividers:
        draw.line((x, 20, x, 140), fill='red', width=5)
    return image, dividers


def flat_heights(mesh, x, y):
    triangles = mesh.triangles[np.ptp(mesh.triangles[:, :, 2], axis=1) < 1e-5]
    a, b, c = triangles[:, 0, :2], triangles[:, 1, :2], triangles[:, 2, :2]
    v0, v1, v2 = b - a, c - a, np.array([x, y]) - a
    cross = v0[:, 0] * v1[:, 1] - v0[:, 1] * v1[:, 0]
    valid = np.abs(cross) > 1e-10
    u = np.divide(v2[:, 0] * v1[:, 1] - v2[:, 1] * v1[:, 0], cross, out=np.zeros_like(cross), where=valid)
    v = np.divide(v0[:, 0] * v2[:, 1] - v0[:, 1] * v2[:, 0], cross, out=np.zeros_like(cross), where=valid)
    inside = valid & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
    return sorted(set(np.round(triangles[inside, 0, 2], 4)))


@pytest.mark.parametrize('regions', [2, 3, 4])
def test_all_enclosed_regions_and_shared_walls_are_preserved(regions):
    image, dividers = divided_outline(regions)
    masks, _ = segment(encoded(image), 'cookie', 0)
    mesh, _, dimensions = build(masks, Settings(mode='cookie', vents=False, chamfer_height=0))
    mesh, data = export_validated(mesh)
    assert dimensions['enclosed_regions'] == regions
    assert mesh.is_watertight and mesh.body_count == 1
    scale = dimensions['source_pixel_mm']
    for x in dividers:
        # Each partition is a real cutting wall, not a silently filled region.
        assert flat_heights(mesh, (x - 128) * scale, 0) == pytest.approx([-1, 7])
    assert flat_heights(mesh, (30 - 128) * scale, 0) == pytest.approx([-1, 0])
    assert len(data) == 84 + 50 * len(mesh.faces)


def hanging_loop():
    image = Image.new('RGB', (256, 280), 'white')
    draw = ImageDraw.Draw(image)
    draw.ellipse((40, 80, 200, 240), fill='blue', outline='red', width=6)
    draw.ellipse((95, 30, 145, 80), outline='red', width=6)
    draw.line((120, 74, 120, 86), fill='red', width=8)
    draw.ellipse((90, 130, 110, 150), fill='green')
    return image


def test_ornament_with_hanging_loop_generates_through_api():
    response = TestClient(app).post('/api/generate', files={'image': ('ornament.png', encoded(hanging_loop()), 'image/png')}, data={'settings': json.dumps({'mode': 'cookie'})})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['stats']['dimensions']['enclosed_regions'] == 2
    assert result['stats']['watertight'] and result['stats']['components'] == 1
    assert base64.b64decode(result['stl'])


def test_one_closed_region_does_not_hide_an_open_coloured_region():
    image, _ = divided_outline(2)
    ImageDraw.Draw(image).rectangle((35, 20, 55, 24), fill='white')
    masks, _ = segment(encoded(image), 'cookie', 0)
    with pytest.raises(InputError, match='Blue fill must lie inside'):
        build(masks, Settings(mode='cookie', vents=False, chamfer_height=0))
