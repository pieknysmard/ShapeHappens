import hashlib
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import families
from backend.main import app
from backend.models import Settings

client = TestClient(app)


class InlineExecutor:
    def submit(self, function, *args):
        function(*args)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(families, 'FAMILY_ROOT', tmp_path)
    monkeypatch.setattr(families, '_executor', InlineExecutor())
    monkeypatch.setattr(families, '_jobs', {})


def png(size=(785, 700), gray=255):
    output = io.BytesIO()
    Image.new('L', size, gray).save(output, 'PNG')
    return output.getvalue()


def item(preset='mini', variants=None, depth=1):
    diameter, length, _, _ = families.PRESETS[preset]
    return {'preset': preset, 'settings': Settings(diameter=diameter, length=length, depth=depth, quality='draft').model_dump(), 'center_crop': False, 'pair_reliefs': False, 'hole_diameter': 8, 'variants': variants or ['F']}


def submit(items=None, files=None, **config):
    return client.post('/api/families/batch', data={'config': json.dumps({'line': 'A', 'line_name': 'Botanical', 'title': 'Roses', 'items': items or [item()], **config})}, files=files)


def test_three_size_batch_both_body_variants_exact_files_and_settings():
    sources = {p: png((values[2], values[3])) for p, values in families.PRESETS.items()}
    response = submit(items=[item(p, ['F', 'H']) for p in families.PRESETS], files={p: ('my artwork.png', data, 'image/png') for p, data in sources.items()})
    assert response.status_code == 202, response.text
    job = response.json()
    assert job['state'] == 'complete' and job['completed'] == job['total'] == 6
    family = client.get('/api/families/A00001').json()
    assert family['revisions'] == [1]
    for member in family['items']:
        assert member['source_filename'] == 'my artwork.png'
        for output in member['outputs']:
            prefix = f'A00001-{families.CODES[member["preset"]]}{output["body"]}'
            assert output['stl'] == prefix + '_my_artwork.stl'
            assert client.get(output['png_url']).content == sources[member['preset']]
            stl_response = client.get(output['stl_url'])
            assert stl_response.status_code == 200
            metadata = client.get(output['json_url']).json()
            assert metadata['source_sha256'] == hashlib.sha256(sources[member['preset']]).hexdigest()
            assert metadata['stl_sha256'] == hashlib.sha256(stl_response.content).hexdigest()
            assert metadata['settings']['bore'] == (8 if output['body'] == 'H' else 0)
            assert metadata['stats']['watertight'] and metadata['stats']['components'] == 1
    summary = client.get('/api/families').json()['families']
    assert len(summary) == 1 and summary[0]['id'] == 'A00001'


def test_reopen_reuses_sources_retains_old_revision_and_enforces_conflicts():
    source = png()
    first = submit(files={'mini': ('original.png', source, 'image/png')}).json()['family']
    old_stl = client.get(first['items'][0]['outputs'][0]['stl_url']).content
    revised = submit(items=[item(depth=2)], number=1, base_revision=1)
    assert revised.status_code == 202, revised.text
    second = revised.json()['family']
    assert second['revision'] == 2
    assert second['items'][0]['settings']['depth'] == 2
    assert client.get(second['items'][0]['source_url']).content == source
    assert client.get(first['items'][0]['outputs'][0]['stl_url']).content == old_stl
    assert client.get('/api/families/A00001?revision=1').json()['revision'] == 1
    assert client.get('/api/families/A00001').json()['revisions'] == [1, 2]
    assert submit(number=1, base_revision=1).status_code == 409
    assert submit(number=1).status_code == 409


def test_automatic_numbers_are_per_line_and_line_names_are_consistent():
    files = {'mini': ('source.png', png(), 'image/png')}
    assert submit(files=files).json()['family_id'] == 'A00001'
    assert submit(files=files).json()['family_id'] == 'A00002'
    assert submit(files=files, line='B', line_name='Christmas').json()['family_id'] == 'B00001'
    assert submit(files=files, line_name='Geometric').status_code == 409
    assert submit(files=files, line_name='').json()['family']['line_name'] == 'Botanical'


def test_invalid_second_image_does_not_publish_a_partial_revision():
    source = png()
    job = submit(items=[item(), item('standard')], files={'mini': ('valid.png', source, 'image/png'), 'standard': ('broken.png', b'not a PNG', 'image/png')}).json()
    assert job['state'] == 'failed'
    assert client.get('/api/families').json()['families'] == []
    assert client.get('/api/families/A00001').status_code == 404
    assert not list(families.FAMILY_ROOT.rglob('*.stl'))
    assert not list(families.FAMILY_ROOT.rglob('.pending-*'))


def test_invalid_new_revision_preserves_last_saved_family():
    submit(files={'mini': ('valid.png', png(), 'image/png')})
    response = submit(number=1, base_revision=1, files={'mini': ('broken.png', b'no', 'image/png')})
    assert response.json()['state'] == 'failed'
    assert client.get('/api/families/A00001').json()['revisions'] == [1]


@pytest.mark.parametrize('overrides', [{'line': '../A'}, {'number': 100000}, {'number': 0}, {'line': 'AB'}])
def test_invalid_identifiers(overrides):
    assert submit(files={'mini': ('x.png', png(), 'image/png')}, **overrides).status_code == 422


def test_size_hole_missing_images_and_duplicate_members_validation():
    bad = item(); bad['settings']['length'] = 75
    assert submit(items=[bad]).status_code == 422
    bad = item(variants=['H']); bad['hole_diameter'] = 25
    assert submit(items=[bad]).status_code == 422
    assert submit().status_code == 422
    assert submit(items=[item(), item()]).status_code == 422


def test_file_access_is_limited_to_published_manifest():
    submit(files={'mini': ('../../malicious:name.png', png(), 'image/png')})
    family = client.get('/api/families/A00001').json()
    assert family['items'][0]['outputs'][0]['stl'] == 'A00001-MF_malicious_name.stl'
    assert client.get('/api/families/A00001/revisions/1/files/family.json').status_code == 404
    assert client.get('/api/families/A00001/revisions/1/files/private.txt').status_code == 404
    assert client.get('/api/families/not-an-id').status_code == 422


def test_batch_is_queued_and_only_published_after_processing(monkeypatch):
    tasks = []
    class DeferredExecutor:
        def submit(self, function, *args):
            tasks.append((function, args))
    monkeypatch.setattr(families, '_executor', DeferredExecutor())
    response = submit(files={'mini': ('source.png', png(), 'image/png')})
    job = response.json()
    assert response.status_code == 202 and job['state'] == 'queued'
    assert client.get('/api/families').json()['families'] == []
    assert submit(number=1, files={'mini': ('source.png', png(), 'image/png')}).status_code == 409
    function, args = tasks[0]; function(*args)
    assert client.get('/api/families/jobs/' + job['job_id']).json()['state'] == 'complete'
    assert client.get('/api/families/A00001').status_code == 200


def test_replacing_source_does_not_duplicate_prefix_on_new_revision():
    submit(files={'mini': ('old.png', png(), 'image/png')})
    job = submit(number=1, base_revision=1, files={'mini': ('A00001-MF_new.png', png(gray=128), 'image/png')}).json()
    assert job['state'] == 'complete'
    assert job['family']['items'][0]['outputs'][0]['stl'] == 'A00001-MF_new.stl'


def test_crop_is_default_and_single_width_requires_explicit_opt_out():
    config = item()
    del config['center_crop']
    assert families.FamilyItem.model_validate(config).center_crop is True
    job = submit(items=[config], files={'mini': ('single.png', png(), 'image/png')}).json()
    assert job['state'] == 'failed' and 'turn off Crop double-width artwork' in job['error']


def test_crop_round_trip_keeps_original_and_uses_cropped_png_for_geometry(monkeypatch):
    import numpy as np
    from backend.imaging.segment import segment
    source_image = Image.fromarray(np.tile((np.arange(2514) % 256).astype('uint8'), (1000, 1)))
    stream = io.BytesIO(); source_image.save(stream, 'PNG'); source = stream.getvalue()
    expected = source_image.crop((628, 0, 1885, 1000))
    expected_stream = io.BytesIO(); expected.save(expected_stream, 'PNG')
    expected_masks, _ = segment(expected_stream.getvalue(), 'roller', 30)
    actual_build = families.roller.build
    def checked_build(masks, settings):
        assert np.array_equal(masks[0], expected_masks[0])
        return actual_build(masks, settings)
    monkeypatch.setattr(families.roller, 'build', checked_build)
    config = item('standard', ['F', 'H']); config['center_crop'] = True
    response = submit(items=[config], files={'standard': ('doubled.png', source, 'image/png')})
    first = response.json()
    assert first['state'] == 'complete', first
    member = first['family']['items'][0]
    assert member['center_crop'] is True
    assert client.get(member['source_url']).content == source
    for output in member['outputs']:
        cropped = Image.open(io.BytesIO(client.get(output['png_url']).content))
        assert cropped.size == (1257, 1000)
        assert np.array_equal(np.array(cropped), np.array(expected))
        metadata = client.get(output['json_url']).json()
        assert metadata['processing']['crop_box'] == [628, 0, 1885, 1000]
        assert metadata['original_sha256'] == hashlib.sha256(source).hexdigest()
    config['settings']['depth'] = 1.2
    second = submit(items=[config], number=1, base_revision=1).json()
    assert second['state'] == 'complete', second
    assert second['family']['items'][0]['center_crop'] is True
    assert client.get(second['family']['items'][0]['source_url']).content == source
    assert second['revision'] == 2


def test_simple_ratio_upload_generates_canonical_png_and_reports_stretch():
    source = png((2500, 1000), gray=128)
    config = item('standard'); config['center_crop'] = True
    job = submit(items=[config], files={'standard': ('easy-ratio.png', source, 'image/png')}).json()
    assert job['state'] == 'complete', job
    member = job['family']['items'][0]
    assert client.get(member['source_url']).content == source
    output = member['outputs'][0]
    image = Image.open(io.BytesIO(client.get(output['png_url']).content))
    assert image.size == (1257, 1000)
    metadata = client.get(output['json_url']).json()
    assert metadata['processing']['aspect_stretch_percent'] == pytest.approx(.56)
    assert any('aspect-ratio adjustment 0.56%' in warning for warning in output['warnings'])


def test_coloured_defects_are_saved_as_gray_and_original_is_retrievable():
    image = Image.new('RGB', (785, 700), (128, 128, 128))
    image.putpixel((400, 300), (255, 0, 0))
    buffer = io.BytesIO(); image.save(buffer, 'PNG'); original = buffer.getvalue()
    config = item(); config['settings']['tolerance'] = 0
    job = submit(items=[config], files={'mini': ('colour-defect.png', original, 'image/png')}).json()
    assert job['state'] == 'complete', job
    member = job['family']['items'][0]
    assert client.get(member['source_url']).content == original
    processed = Image.open(io.BytesIO(client.get(member['outputs'][0]['png_url']).content))
    assert processed.mode == 'L' and processed.getpixel((400, 300)) == 76
    assert member['processing']['colored_pixels_converted'] == 1
    assert any('converted 1 coloured pixels' in warning for warning in member['outputs'][0]['warnings'])
    second = submit(items=[config], number=1, base_revision=1).json()
    assert second['state'] == 'complete', second
    assert client.get(second['family']['items'][0]['source_url']).content == original


@pytest.mark.parametrize('body', ['F', 'H'])
def test_both_reliefs_saved_together_with_opposite_surface_heights(body):
    import numpy as np
    import trimesh
    image = Image.new('L', (785, 700), 255)
    image.paste(0, (0, 350, 785, 700))
    buffer = io.BytesIO(); image.save(buffer, 'PNG'); source = buffer.getvalue()
    config = item(variants=[body]); del config['pair_reliefs']
    config['settings']['smoothing'] = 0
    job = submit(items=[config], files={'mini': ('bands.png', source, 'image/png')}).json()
    assert job['state'] == 'complete', job
    assert job['total'] == job['completed'] == 2
    member = job['family']['items'][0]
    assert member['pair_reliefs'] is True
    assert {out['relief'] for out in member['outputs']} == {'embossed', 'debossed'}
    for output in member['outputs']:
        assert output['stl'] == f'A00001-M{body}_bands_{output["relief"]}.stl'
        mesh = trimesh.load(io.BytesIO(client.get(output['stl_url']).content), file_type='stl', force='mesh')
        assert mesh.is_watertight and mesh.body_count == 1
        settings = client.get(output['json_url']).json()['settings']
        assert settings['invert'] == (output['relief'] == 'debossed')
        assert settings['bore'] == (8 if body == 'H' else 0)
        for z, white in [(10, True), (60, False)]:
            points = mesh.vertices[np.isclose(mesh.vertices[:, 2], z)]
            radii = np.linalg.norm(points[:, :2], axis=1)
            if body == 'H':
                radii = radii[radii > 4.1]
            assert len(radii) > 0
            expected = 12.5 if (white != settings['invert']) else 11.5
            assert radii == pytest.approx(expected, abs=.001)


def test_manual_crop_position_is_restored_and_reused_from_original():
    import numpy as np
    image = Image.fromarray(np.tile((np.arange(1570) % 256).astype('uint8'), (700, 1)))
    buffer = io.BytesIO(); image.save(buffer, 'PNG'); source = buffer.getvalue()
    config = item(); config.update(center_crop=True, crop_position=.8)
    first = submit(items=[config], files={'mini': ('pattern.png', source, 'image/png')}).json()
    assert first['state'] == 'complete', first
    restored = client.get('/api/families/A00001').json()['items'][0]
    assert restored['crop_position'] == .8
    assert restored['processing']['crop_box'] == [628, 0, 1413, 700]
    config['crop_position'] = .2
    second = submit(items=[config], number=1, base_revision=1).json()
    assert second['state'] == 'complete', second
    saved = second['family']['items'][0]
    expected = np.asarray(image)[:, 157:942]
    output = client.get(saved['outputs'][0]['png_url']).content
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(output))), expected)
    assert client.get(saved['source_url']).content == source
