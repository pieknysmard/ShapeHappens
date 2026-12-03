"""Intentional raster contacts must survive tracing and STL generation."""
import numpy as np
import pytest
from shapely.geometry import Point

from backend.geometry.cookie import build
from backend.geometry.validation import export_validated
from backend.imaging.segment import contours
from backend.models import Settings


def motif(kind):
    mask = np.zeros((64, 64), dtype='uint8')
    if kind == 'corner':
        mask[20:30, 20:30] = 1
        mask[30:40, 30:40] = 1
    elif kind == 'pinched-hole':
        mask[20:40, 20:40] = 1
        mask[24:36, 24:36] = 0
        mask[20:24, 20:24] = 0
    else:
        np.fill_diagonal(mask[20:40, 20:40], 1)
    return mask


@pytest.mark.parametrize('kind', ['corner', 'pinched-hole', 'single-pixel-stroke'])
def test_touching_motifs_preserve_ink_and_empty_pixel_centres(kind):
    mask = motif(kind)
    shape = contours(mask)
    assert shape.is_valid and not shape.is_empty
    for y in range(18, 42):
        for x in range(18, 42):
            assert shape.contains(Point(x, y)) == bool(mask[y, x])


@pytest.mark.parametrize('kind', ['corner', 'pinched-hole', 'single-pixel-stroke'])
def test_touching_motifs_export_as_one_watertight_cutter(kind):
    red = np.zeros((64, 64), dtype='uint8')
    red[5:59, 5:59] = 1
    red[9:55, 9:55] = 0
    green = motif(kind)
    blue = np.zeros_like(red)
    blue[9:55, 9:55] = 1
    blue[green > 0] = 0
    white = 1 - (red | blue | green)
    mesh, _, _ = build([red, blue, green, white], Settings(mode='cookie'))
    mesh, data = export_validated(mesh)
    assert mesh.is_watertight and mesh.body_count == 1
    assert data
    assert np.any(np.isclose(mesh.vertices[:, 2], 5))
