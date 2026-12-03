import base64
import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.imaging.roller_crop import prepare_artwork
from backend.imaging.seam import seam_strip
from backend.main import app


def encoded(image):
    output = io.BytesIO(); image.save(output, 'PNG'); return output.getvalue()


def decode(url):
    return base64.b64decode(url.split(',')[1])


def test_inspection_strip_joins_right_then_left_edges_at_centre():
    pixels = np.tile(np.arange(200, dtype='uint8'), (20, 1))
    strip, info = seam_strip(encoded(Image.fromarray(pixels)))
    expected = np.concatenate([pixels[:, -15:], pixels[:, :15]], axis=1)
    assert info == {'strip_size': [30, 20], 'join_x': 15, 'width_fraction': .15, 'mirror_tiling': False}
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(strip))), expected)


def test_mirror_inspection_uses_the_actual_periodic_surface():
    pixels = np.tile(np.arange(200, dtype='uint8'), (20, 1))
    periodic = np.concatenate([pixels, pixels[:, ::-1]], axis=1)
    strip, info = seam_strip(encoded(Image.fromarray(pixels)), mirror=True)
    assert info['join_x'] == 30
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(strip))), np.concatenate([periodic[:, -30:], periodic[:, :30]], axis=1))


@pytest.mark.parametrize('position', [0, .37, .5, 1])
def test_preview_endpoint_matches_exact_generation_processing(position):
    client = TestClient(app)
    pixels = np.tile((np.arange(2500) % 256).astype('uint8'), (1000, 1))
    source = encoded(Image.fromarray(pixels))
    response = client.post('/api/families/artwork-preview', files={'image': ('source.png', source, 'image/png')}, data={'preset': 'standard', 'crop_position': str(position)})
    assert response.status_code == 200, response.text
    expected, info = prepare_artwork(source, 'standard', True, position)
    preview = response.json()
    assert decode(preview['image']) == expected
    assert decode(preview['seam']) == seam_strip(expected)[0]
    assert preview['processing'] == info


def test_preview_rejects_invalid_position_and_invalid_images():
    client = TestClient(app)
    files = {'image': ('bad.png', b'not PNG', 'image/png')}
    assert client.post('/api/families/artwork-preview', files=files, data={'preset': 'mini'}).status_code == 422
    assert client.post('/api/families/artwork-preview', files=files, data={'preset': 'mini', 'crop_position': '1.5'}).status_code == 422
