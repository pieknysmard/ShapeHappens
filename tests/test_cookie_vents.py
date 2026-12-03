import pytest
from shapely.geometry import Polygon, box
from shapely import affinity

from backend.geometry.cookie import air_vents, build
from backend.geometry.validation import export_validated
from backend.imaging.segment import contours, segment
from backend.models import Settings
from tests.samples import cookie, encoded
from tests.test_cookie_regions import flat_heights


def test_every_separate_recess_gets_a_round_vent_without_cutting_raised_ink():
    outer = box(0, 0, 40, 40)
    wall = outer.difference(outer.buffer(-2))
    detail = box(10, 10, 30, 30).difference(box(12, 12, 28, 28))
    settings = Settings(mode='cookie')
    slots, count, skipped = air_vents(outer, wall, detail, settings)
    assert count == 2 and skipped == 0
    assert slots.intersection(wall.union(detail)).is_empty
    assert slots.distance(wall.union(detail)) >= settings.min_wall / 2 - 1e-8
    for slit in slots.geoms:
        assert [slit.bounds[2]-slit.bounds[0], slit.bounds[3]-slit.bounds[1]] == pytest.approx([1.5, 1.5])
        assert slit.area == pytest.approx(3.14159265 * .75**2, rel=.001)


def test_small_pocket_gets_a_centered_reduced_round_vent():
    outer = box(0, 0, 3, 3)
    wall = outer.difference(box(1, 1, 2, 2))
    slots, count, skipped = air_vents(outer, wall, Polygon(), Settings(mode='cookie'))
    assert count == 1 and skipped == 0
    assert [slots.centroid.x, slots.centroid.y] == pytest.approx([1.5, 1.5])
    assert slots.bounds == pytest.approx((1.125, 1.125, 1.875, 1.875))
    assert slots.intersection(wall).is_empty


@pytest.mark.parametrize('backing,legacy_frame_height', [(1, 3), (2, .4)])
def test_flat_underside_and_open_through_vents_in_exported_mesh(backing, legacy_frame_height):
    settings = Settings(mode='cookie', backing=backing, frame_height=legacy_frame_height)
    masks, _ = segment(encoded(cookie('loop')), 'cookie', settings.tolerance)
    mesh, _, dims = build(masks, settings)
    mesh, _ = export_validated(mesh)
    assert mesh.body_count == 1 and mesh.is_watertight
    assert mesh.bounds[0, 2] == pytest.approx(-backing)
    assert dims['frame_bottom'] == dims['backing_bottom'] == -backing
    assert dims['vent_count'] >= 2
    red = contours(masks[0])
    outer = Polygon(red.exterior)
    x0, y0, x1, y1 = outer.bounds
    def world(shape):
        return affinity.scale(affinity.translate(shape, -(x0+x1)/2, -(y0+y1)/2),
                              xfact=dims['source_pixel_mm'], yfact=-dims['source_pixel_mm'], origin=(0, 0))
    outer, red, details = world(outer), world(red), world(contours(masks[2]))
    wall = red.union(outer.difference(outer.buffer(-settings.min_wall)))
    slots, _, _ = air_vents(outer, wall, details, settings)
    for slit in slots.geoms:
        center = slit.centroid
        # No backing cap at the slit center, but intact floor alongside it.
        assert not flat_heights(mesh, center.x, center.y)
        x0, y0, x1, y1 = slit.bounds
        point = (center.x, y1 + .05) if x1-x0 > y1-y0 else (x1+.05, center.y)
        assert flat_heights(mesh, *point) == pytest.approx([-backing, 0])


def test_vents_can_be_disabled():
    settings = Settings(mode='cookie', vents=False)
    masks, _ = segment(encoded(cookie()), 'cookie', settings.tolerance)
    mesh, _, dims = build(masks, settings)
    assert dims['vent_count'] == 0
    assert flat_heights(mesh, 0, 0) == [-1, 0]
