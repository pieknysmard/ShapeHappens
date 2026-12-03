import cv2
import numpy as np
import trimesh
import manifold3d
from shapely import affinity, constrained_delaunay_triangles
from shapely.geometry import Polygon
from shapely.ops import polylabel, unary_union

from ..imaging.segment import InputError, contours, png_url


def extrude(shape, bottom, top):
    parts = [shape] if shape.geom_type == 'Polygon' else list(shape.geoms)
    meshes = []
    for polygon in parts:
        if polygon.is_empty:
            continue
        rings = [np.array(polygon.exterior.coords)[:-1]] + [np.array(r.coords)[:-1] for r in polygon.interiors]
        solid = manifold3d.CrossSection(rings, manifold3d.FillRule.EvenOdd).extrude(top - bottom)
        meshes.append(solid.translate((0, 0, bottom)))
    return meshes


def air_vents(outer, wall, details, settings):
    """Center round vents in pockets; shrink to respect surrounding artwork."""
    pockets = outer.difference(wall.union(details))
    parts = [pockets] if pockets.geom_type == 'Polygon' else list(pockets.geoms)
    slots = []
    skipped = 0
    for pocket in parts:
        if pocket.is_empty or pocket.area == 0:
            continue
        # A centroid gives symmetrical placement in small regular pockets. For
        # concave pockets use the most central point that actually fits inside.
        center = pocket.centroid
        central = polylabel(pocket, tolerance=.005)
        if not pocket.contains(center) or center.distance(pocket.boundary) < central.distance(pocket.boundary) * .9:
            center = central
        clearance = center.distance(pocket.boundary)
        # Keep ordinary structural webs in roomy pockets; in small pockets
        # reduce both hole and clearance proportionally rather than omit a vent.
        margin = min(settings.min_wall / 2, clearance * .25)
        radius = min(settings.vent_diameter / 2, clearance - margin)
        if radius < .0005:
            skipped += 1
        else:
            slots.append(center.buffer(radius, quad_segs=24))
    return unary_union(slots), len(slots), skipped


def cutting_wall(wall, settings):
    """Optional square, beveled or single-sided knife-edge wall tops."""
    sharp = settings.cutting_edge == 'sharp'
    height = min(settings.chamfer_height, settings.red_height / 2)
    width = min(settings.chamfer_width, settings.min_wall * .3)
    if settings.cutting_edge == 'square' or not height or (not sharp and not width):
        return extrude(wall, 0, settings.red_height)
    base_z = settings.red_height - height
    lower = extrude(wall, 0, base_z)
    # Bury the cap joint within the native extrusion. A one micrometre inset
    # avoids coincident side faces between the imported roof and CrossSection's
    # independently quantized coordinates, without a manufacturing-scale step.
    wall = wall.buffer(-.001, join_style=2).simplify(.0001, preserve_topology=True)
    top = Polygon() if sharp else wall.buffer(-width, join_style=2).simplify(.0001, preserve_topology=True)
    if top.is_empty and not sharp:
        return extrude(wall, 0, settings.red_height)
    bottom_z = max(0, base_z - .05)
    triangles = []
    top_vertices = {tuple(np.round(p, 8))
                    for part in ([top] if top.geom_type == 'Polygon' else top.geoms)
                    for ring in [part.exterior, *part.interiors]
                    for p in ring.coords}
    if sharp:
        # Keep the outside cutting perimeter at full height and taper inward
        # across the wall to its hole boundaries. No finite-width top land.
        top_vertices = {tuple(np.round(p, 8))
                        for part in ([wall] if wall.geom_type == 'Polygon' else wall.geoms)
                        for p in part.exterior.coords}
    def surface(shape, z, slope=False, reverse=False):
        for face in constrained_delaunay_triangles(shape).geoms:
            xy = np.asarray(face.exterior.coords)[:3]
            levels = [settings.red_height if tuple(np.round(p, 8)) in top_vertices else base_z for p in xy] if slope else [z]*3
            tri = np.column_stack((xy, levels))
            if sharp and slope and all(z == settings.red_height for z in levels):
                # Concave corners can triangulate to an all-exterior ear.
                # Recess its interior rather than leaving a horizontal shelf.
                center = np.array([*xy.mean(axis=0), base_z])
                triangles.extend(np.array([tri[j], tri[(j+1)%3], center]) for j in range(3))
                continue
            triangles.append(tri[::-1] if reverse else tri)
    if not sharp:
        surface(top, settings.red_height)
    surface(wall.difference(top), base_z, slope=True)
    surface(wall, bottom_z, reverse=True)
    for part in ([wall] if wall.geom_type == 'Polygon' else wall.geoms):
        for ring in [part.exterior, *part.interiors]:
            coords = list(ring.coords)
            for a, b in zip(coords, coords[1:]):
                za = settings.red_height if sharp and tuple(np.round(a, 8)) in top_vertices else base_z
                zb = settings.red_height if sharp and tuple(np.round(b, 8)) in top_vertices else base_z
                triangles.extend([[(a[0],a[1],bottom_z),(b[0],b[1],bottom_z),(b[0],b[1],zb)],
                                  [(a[0],a[1],bottom_z),(b[0],b[1],zb),(a[0],a[1],za)]])
    vertices = np.asarray(triangles).reshape(-1, 3)
    mesh = trimesh.Trimesh(vertices=vertices, faces=np.arange(len(vertices)).reshape(-1, 3), process=False)
    mesh.merge_vertices(digits_vertex=12)
    mesh.fix_normals(multibody=True)
    solid = manifold3d.Manifold(manifold3d.Mesh64(np.asarray(mesh.vertices), np.asarray(mesh.faces, dtype=np.uint64)))
    if solid.status() != manifold3d.Error.NoError:
        raise InputError('Unable to construct this cutting edge. Try the bevel profile or reduce the taper settings.')
    return lower + [solid]


def build(masks, settings):
    red, blue, green, _ = masks
    components, _ = cv2.connectedComponents(red, connectivity=8)
    if components != 2:
        raise InputError('Require exactly one connected red cutting outline per image.')
    # Flood the complement from a padded exterior. One connected red outline
    # may enclose several regions, e.g. an ornament body plus its hanging loop.
    # Keep every red wall; never join or fill gaps in the artwork automatically.
    padded = np.pad(red, 1)
    exterior = (1 - padded).astype('uint8')
    cv2.floodFill(exterior, None, (0, 0), 2)
    inside = (exterior[1:-1, 1:-1] == 1).astype('uint8')
    count, _ = cv2.connectedComponents(inside, connectivity=4)
    if count < 2:
        overlay = np.full((*red.shape, 3), 255, dtype='uint8')
        overlay[red > 0] = [255, 0, 0]
        reachable = (exterior[1:-1, 1:-1] == 2) & ((blue | green) > 0)
        highlight = cv2.dilate(reachable.astype('uint8'), np.ones((5, 5), np.uint8)) > 0
        # Try closing only to LOCATE the gap in the error overlay. The closed
        # mask is never used to generate geometry or silently repair artwork.
        for kernel in [3, 5, 9, 17, 31]:
            closed = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((kernel, kernel), np.uint8))
            probe = 1 - np.pad(closed, 1)
            cv2.floodFill(probe, None, (0, 0), 2)
            if np.any(probe == 1) and not inside.any():
                highlight = cv2.dilate(((closed > 0) & (red == 0)).astype('uint8'), np.ones((5, 5), np.uint8)) > 0
                break
        overlay[highlight & (red == 0)] = [255, 0, 255]
        raise InputError('Red outline is open and encloses no region. Magenta highlights a candidate gap, or interior-colour pixels leaking to the exterior if the gap cannot be localized. Close the cutting boundary; multiple enclosed regions are supported.', png_url(overlay))
    if np.any((green > 0) & (inside == 0)):
        overlay = np.full((*red.shape, 3), 255, dtype='uint8')
        overlay[red > 0] = [255, 0, 0]
        overlay[green > 0] = [0, 255, 0]
        overlay[(green > 0) & (inside == 0)] = [255, 0, 255]
        raise InputError('Green details extend outside the red boundary (magenta).', png_url(overlay))
    if np.any((blue > 0) & (inside == 0)):
        raise InputError('Blue fill must lie inside the red cutting outline.')
    red_shape = contours(red)
    if red_shape.geom_type != 'Polygon':
        raise InputError('Red cutting walls must form one connected outline; multiple enclosed regions within it are supported.')
    outer = Polygon(red_shape.exterior)
    x0, y0, x1, y1 = outer.bounds
    scale = settings.size / ((x1 - x0) if settings.size_axis == 'width' else (y1 - y0))

    def transform(shape):
        shape = affinity.translate(shape, -(x0 + x1) / 2, -(y0 + y1) / 2)
        return affinity.scale(shape, xfact=scale, yfact=-scale, origin=(0, 0))

    outer = transform(outer)
    red_shape = transform(red_shape)
    details = transform(contours(green))
    # Preserve original red ink; only thicken inward where the ink is too thin.
    wall = red_shape.union(outer.difference(outer.buffer(-settings.min_wall)))
    if not outer.buffer(-settings.min_wall).area:
        raise InputError('Minimum wall thickness consumes the entire interior. Reduce it or increase cutter size.')
    frame = outer.buffer(settings.frame_offset, quad_segs=24).difference(outer)
    vents, vent_count, unvented = air_vents(outer, wall, details, settings) if settings.vents else (Polygon(), 0, 0)
    meshes = (extrude(outer.difference(vents), -settings.backing, 0) +
              cutting_wall(wall, settings) +
              extrude(details, 0, settings.green_height) +
              extrude(frame, -settings.backing, 0))
    # Keep booleans in Manifold's native precision until the final mesh. A
    # float32 mesh round-trip of each touching component can create slivers.
    solid = manifold3d.Manifold.batch_boolean([part.set_tolerance(1e-6) for part in meshes], manifold3d.OpType.Add)
    # Remove numerical slivers below 0.1 micrometre before STL's float32
    # quantization. All manufacturing surfaces move less than this tolerance.
    native = solid.simplify(0.0001).to_mesh64()
    mesh = trimesh.Trimesh(vertices=np.array(native.vert_properties)[:, :3], faces=np.array(native.tri_verts), process=True)
    warnings = []
    if unvented:
        warnings.append(f'{unvented} microscopic recesses could not fit a usable vent.')
    small_vents = sum(1 for hole in (vents.geoms if hasattr(vents, 'geoms') else [vents]) if not hole.is_empty and min(hole.bounds[2]-hole.bounds[0], hole.bounds[3]-hole.bounds[1]) < .4)
    if small_vents:
        warnings.append(f'{small_vents} pocket vents were reduced below 0.4 mm to stay inside the artwork. Check that your printer resolves them.')
    if not details.is_empty:
        # Morphological opening estimates whether any local feature is thin,
        # preserving all detail in the actual output.
        thin = details.difference(details.buffer(-settings.min_wall / 2).buffer(settings.min_wall / 2))
        if thin.area > details.area * 0.05:
            warnings.append('Some green details or corners are below the minimum printable feature size; retained unchanged. Thicken artwork or increase nominal size.')
    if (wall.area - red_shape.area) > 0.01:
        warnings.append('Thin red wall sections were thickened inward to the configured minimum; the outside cutting outline is unchanged.')
    return mesh, warnings, {'cutting_width': x1 * scale - x0 * scale, 'cutting_height': (y1 - y0) * scale,
                            'source_pixel_mm': scale, 'red_top': settings.red_height,
                            'green_top': settings.green_height, 'backing_bottom': -settings.backing,
                            'frame_bottom': -settings.backing, 'frame_offset': settings.frame_offset,
                            'vent_count': vent_count, 'unvented_pockets': unvented,
                            'vent_diameter': settings.vent_diameter if settings.vents else 0,
                            'sharp_edge': int(settings.cutting_edge == 'sharp'),
                            'chamfer_height': min(settings.chamfer_height, settings.red_height / 2) if settings.cutting_edge != 'square' else 0,
                            'chamfer_width': min(settings.chamfer_width, settings.min_wall * .3) if settings.cutting_edge == 'bevel' else 0,
                            'enclosed_regions': count - 1}
