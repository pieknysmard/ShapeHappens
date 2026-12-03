import base64
import io
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.imaging.grayscale import grayscale_image
from backend.imaging.roller_crop import prepare_artwork
from backend.imaging.segment import segment
from backend.main import app


def encoded(image):
    output = io.BytesIO(); image.save(output, 'PNG'); return output.getvalue()


@pytest.mark.parametrize('colour,gray', [((255, 0, 0), 76), ((0, 255, 0), 150), ((0, 0, 255), 29), ((128, 128, 128), 128)])
def test_rgb_luminance_is_accepted_independently_of_tolerance(colour, gray):
    image = Image.new('RGB', (8, 8), colour)
    source = encoded(image)
    for tolerance in [0, 30, 100]:
        masks, preview = segment(source, 'roller', tolerance)
        assert np.allclose(masks[0], (255 - gray) / 255)
        interpreted = Image.open(io.BytesIO(base64.b64decode(preview.split(',')[1])))
        assert interpreted.mode == 'RGB' and interpreted.getextrema() == ((gray, gray),) * 3


def test_neutral_8_bit_depth_values_are_unchanged():
    values = np.tile(np.arange(256, dtype='uint8'), (8, 1))
    result, info = grayscale_image(Image.fromarray(values))
    assert not info and np.array_equal(np.array(result), values)


def test_alpha_threshold_and_colour_defect_count():
    image = Image.new('RGBA', (8, 8), (128, 128, 128, 255))
    image.putpixel((0, 0), (255, 0, 0, 127))
    image.putpixel((1, 0), (0, 255, 0, 128))
    gray, info = grayscale_image(image)
    assert gray.getpixel((0, 0)) == 255
    assert gray.getpixel((1, 0)) == 150
    assert info['colored_pixels_converted'] == 1


def test_indexed_png_and_transparency_are_normalized():
    image = Image.new('P', (8, 8))
    image.putpalette([255, 0, 0, 0, 0, 255] + [0] * 762)
    image.putpixel((0, 0), 1); image.info['transparency'] = 1
    result, info = grayscale_image(image)
    assert result.mode == 'L' and result.getpixel((0, 0)) == 255
    assert result.getpixel((1, 0)) == 76 and info['colored_pixels_converted'] == 63


@pytest.mark.parametrize('crop', [False, True])
def test_normalization_precedes_crop_and_resize(crop):
    size = (2250, 1000) if crop else (785, 700)
    original = Image.new('RGB', size, (128, 128, 128))
    original.paste((255, 0, 0), (1000 if crop else 10, 50, 1010 if crop else 20, 60))
    result, info = prepare_artwork(encoded(original), 'mini', crop)
    expected = original.convert('L')
    if crop:
        expected = expected.crop((562, 0, 1687, 1000)).resize((785, 700), Image.Resampling.LANCZOS)
    result_image = Image.open(io.BytesIO(result))
    assert result_image.mode == 'L' and np.array_equal(np.array(result_image), np.array(expected))
    assert info['colored_pixels_converted'] == 100


def test_single_generator_api_accepts_colours_at_zero_tolerance():
    response = TestClient(app).post('/api/generate', files={'image': ('defect.png', encoded(Image.new('RGB', (8, 8), 'red')), 'image/png')}, data={'settings': json.dumps({'quality': 'draft', 'tolerance': 0})})
    assert response.status_code == 200, response.text
    assert response.json()['stats']['watertight']
