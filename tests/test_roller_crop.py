import io

import numpy as np
import pytest
from PIL import Image

from backend.imaging.roller_crop import prepare_artwork
from backend.imaging.segment import InputError
from backend.library import PRESETS


def encoded(image):
    output = io.BytesIO()
    image.save(output, 'PNG')
    return output.getvalue()


@pytest.mark.parametrize('preset', PRESETS)
def test_exact_center_crop_preserves_every_pixel_and_height(preset):
    _, _, width, height = PRESETS[preset]
    pixels = ((np.arange(height)[:, None] * 7 + np.arange(width * 2)[None, :]) % 256).astype('uint8')
    source = encoded(Image.fromarray(pixels))
    output, info = prepare_artwork(source, preset, True)
    image = Image.open(io.BytesIO(output))
    left = width // 2
    assert image.mode == 'L' and image.size == (width, height)
    assert np.array_equal(np.asarray(image), pixels[:, left:left + width])
    assert info['crop_box'] == [left, 0, left + width, height]
    assert info['input_size'] == [width * 2, height]


def test_opt_out_preserves_original_bytes():
    original = encoded(Image.new('L', (1257, 1000), 128))
    output, info = prepare_artwork(original, 'standard', False)
    assert output is original and info == {'center_crop': False}


@pytest.mark.parametrize('size', [(1257, 1000), (2000, 1000), (3000, 1000)])
def test_crop_rejects_excessive_aspect_stretch(size):
    with pytest.raises(InputError, match='the limit is 5%'):
        prepare_artwork(encoded(Image.new('L', size)), 'standard', True)


@pytest.mark.parametrize('preset,size,maximum_stretch', [
    ('standard', (2500, 1000), .57),
    ('standard', (5000, 2000), .57),
    ('standard', (1250, 500), .57),
    ('standard', (1989, 791), .1),
    ('standard', (2513, 1000), .1),
    ('mini', (2250, 1000), .32),
    ('extended', (1250, 1000), .49),
])
def test_easy_ratios_at_different_resolutions(preset, size, maximum_stretch):
    source = Image.new('L', size, 128)
    output, info = prepare_artwork(encoded(source), preset, True)
    result = Image.open(io.BytesIO(output))
    assert result.size == PRESETS[preset][2:]
    assert result.mode == 'L' and result.getextrema() == (128, 128)
    assert info['aspect_stretch_percent'] < maximum_stretch
    assert info['resized'] is True and info['resampling'] == 'lanczos'
    assert info['crop_box'] == [(size[0] - size[0] // 2) // 2, 0, (size[0] - size[0] // 2) // 2 + size[0] // 2, size[1]]


def test_crop_keeps_middle_join_and_all_height_before_resizing():
    image = Image.new('L', (2500, 1000), 255)
    image.paste(0, (1245, 0, 1255, 1000))
    output, info = prepare_artwork(encoded(image), 'standard', True)
    result = np.asarray(Image.open(io.BytesIO(output)))
    assert result[:, result.shape[1] // 2].max() == 0
    assert result[:, 0].min() == 255 and result[:, -1].min() == 255
    assert info['crop_box'] == [625, 0, 1875, 1000]


def test_rgba_crop_normalizes_transparent_pixels_to_white():
    original = Image.new('RGBA', (1570, 700), (80, 80, 80, 127))
    output, _ = prepare_artwork(encoded(original), 'mini', True)
    image = Image.open(io.BytesIO(output))
    assert image.mode == 'L' and image.getpixel((0, 0)) == 255


def test_invalid_png_has_clear_error():
    with pytest.raises(InputError, match='Unable to read'):
        prepare_artwork(b'not an image', 'mini', True)


@pytest.mark.parametrize('position', [0, .2, .5, .8, 1])
def test_crop_position_moves_the_same_width_window_without_vertical_crop(position):
    width, height = 1570, 700
    pixels = np.tile((np.arange(width) % 256).astype('uint8'), (height, 1))
    output, info = prepare_artwork(encoded(Image.fromarray(pixels)), 'mini', True, position)
    left = int((width - 785) * position)
    assert info['crop_box'] == [left, 0, left + 785, 700]
    assert info['crop_position'] == position
    assert np.array_equal(np.array(Image.open(io.BytesIO(output))), pixels[:, left:left + 785])


@pytest.mark.parametrize('position', [-.1, 1.1, float('nan'), float('inf')])
def test_crop_position_cannot_move_outside_source(position):
    with pytest.raises(InputError, match='Crop position'):
        prepare_artwork(encoded(Image.new('L', (1570, 700))), 'mini', True, position)
