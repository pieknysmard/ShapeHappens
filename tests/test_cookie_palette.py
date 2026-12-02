import base64
import io
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.imaging.segment import segment
from backend.main import app
from tests.samples import cookie, encoded

PALETTE = np.array([[255, 0, 0], [0, 0, 255], [0, 255, 0], [255, 255, 255]])


@pytest.mark.parametrize('pixel', [(230, 30, 80), (45, 10, 230), (10, 210, 45), (242, 233, 245), (128, 0, 128), (128, 128, 128), (0, 128, 128)])
def test_off_palette_pixels_use_nearest_rgb_endpoint(pixel):
    masks, preview = segment(encoded(Image.new('RGB', (8, 8), pixel)), 'cookie', 0)
    expected = np.argmin(np.sum((PALETTE - np.array(pixel))**2, axis=1))
    assert np.all(masks[expected] == 1)
    assert sum(np.count_nonzero(mask) for mask in masks) == 64
    normalized = Image.open(io.BytesIO(base64.b64decode(preview.split(',')[1])))
    assert normalized.getpixel((0, 0)) == tuple(PALETTE[expected])


def tinted_artwork():
    pixels = np.array(cookie())
    changed = pixels.copy()
    tints = [(230, 30, 80), (45, 10, 230), (10, 210, 45), (242, 233, 245)]
    for color, tint in zip(PALETTE, tints):
        changed[np.all(pixels == color, axis=2)] = tint
    return Image.fromarray(changed)


def test_whole_tinted_design_recovers_exact_cutting_and_detail_masks():
    original, _ = segment(encoded(cookie()), 'cookie', 0)
    corrected, _ = segment(encoded(tinted_artwork()), 'cookie', 0)
    for expected, actual in zip(original, corrected):
        assert np.array_equal(expected, actual)


def test_transparent_coloured_pixels_never_become_a_cutting_wall():
    image = Image.new('RGBA', (8, 8), (128, 0, 128, 0))
    masks, _ = segment(encoded(image), 'cookie', 0)
    assert np.all(masks[3] == 1)
    assert all(not mask.any() for mask in masks[:3])


def test_tinted_cookie_generates_watertight_stl_at_zero_tolerance():
    response = TestClient(app).post('/api/generate', files={'image': ('tinted.png', encoded(tinted_artwork()), 'image/png')}, data={'settings': json.dumps({'mode': 'cookie', 'tolerance': 0})})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['stats']['watertight'] and result['stats']['components'] == 1
