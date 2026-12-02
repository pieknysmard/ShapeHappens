import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import trimesh
from fastapi.testclient import TestClient

from backend import families
from backend.main import app
from tests.test_families import InlineExecutor, item, png

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(families, 'FAMILY_ROOT', tmp_path)
    monkeypatch.setattr(families, '_executor', InlineExecutor())
    monkeypatch.setattr(families, '_jobs', {})


def bulk(files, settings=None):
    return client.post('/api/families/bulk', data={'config': json.dumps({
        'line': 'B', 'line_name': 'Botanical', 'item': settings or item(depth=1.6),
    })}, files=[('images', (name, data, 'image/png')) for name, data in files])


@pytest.mark.parametrize('failure', ['corrupt_png', 'mesh_error'])
def test_failed_middle_map_is_skipped_and_later_files_share_settings(failure, monkeypatch):
    original_build = families.roller.build
    calls = 0
    def build(masks, settings):
        nonlocal calls
        calls += 1
        if failure == 'mesh_error' and calls == 2:
            raise RuntimeError('Simulated mesher failure')
        return original_build(masks, settings)
    monkeypatch.setattr(families.roller, 'build', build)
    response = bulk([('First floral.png', png()), ('Broken.png', b'not png' if failure == 'corrupt_png' else png()), ('Third floral.png', png())])
    assert response.status_code == 202, response.text
    job = response.json()
    assert job['state'] == 'complete'
    assert job['completed'] == job['total'] == 3
    assert job['succeeded'] == 2 and job['failed'] == 1
    assert [r['state'] for r in job['results']] == ['complete', 'failed', 'complete']
    assert job['results'][1]['error']
    assert client.get(f"/api/families/jobs/{job['job_id']}").json() == job
    for row in [job['results'][0], job['results'][2]]:
        family = client.get('/api/families/' + row['family_id']).json()
        assert family['title'] == row['filename'][:-4]
        member = family['items'][0]
        assert member['source_filename'] == row['filename']
        assert member['settings']['depth'] == 1.6
        output = member['outputs'][0]
        assert client.get(output['stl_url']).status_code == 200
        assert client.get(output['png_url']).content == png()
        assert client.get(output['json_url']).json()['settings']['depth'] == 1.6
    assert len(client.get('/api/families').json()['families']) == 2
    assert not list(families.FAMILY_ROOT.rglob('.pending-*'))
    assert not list((families.FAMILY_ROOT / '.bulk-uploads').iterdir())


def test_duplicate_filenames_create_distinct_families_without_overwriting():
    result = bulk([('same.png', png()), ('same.png', png())]).json()
    assert result['succeeded'] == 2
    assert [r['family_id'] for r in result['results']] == ['B00001', 'B00002']
    assert len(client.get('/api/families').json()['families']) == 2


def test_all_bad_maps_finish_with_individual_errors_and_no_partial_models():
    result = bulk([('bad.png', b'bad'), ('also bad.png', b'bad')]).json()
    assert result['state'] == 'complete' and result['failed'] == 2 and result['succeeded'] == 0
    assert not list(families.FAMILY_ROOT.rglob('*.stl'))


def test_request_validation_and_capacity_do_not_start_partial_uploads():
    bad = item(); bad['settings']['length'] = 1
    assert bulk([('valid.png', png())], bad).status_code == 422
    assert bulk([('a.png', b'a')] * 51).status_code == 422
    families._jobs['existing'] = {'state': 'running'}
    families._jobs['second'] = {'state': 'queued'}
    families._jobs['third'] = {'state': 'queued'}
    assert bulk([('a.png', b'a')]).status_code == 429
    assert not list(families.FAMILY_ROOT.rglob('*.stl'))


def test_twenty_maps_keep_all_successes_and_common_variants(monkeypatch):
    seen = []
    def build(masks, settings):
        seen.append(settings.model_dump())
        return trimesh.creation.cylinder(radius=12.5, height=70, sections=16), [], {}
    monkeypatch.setattr(families.roller, 'build', build)
    settings = item(variants=['F', 'H'], depth=1.6)
    settings.update(pair_reliefs=True)
    settings['settings']['smoothing'] = .17
    result = bulk([(f'Map {i+1:02d}.png', b'bad map' if i == 9 else png()) for i in range(20)], settings).json()
    assert result['completed'] == 20 and result['succeeded'] == 19 and result['failed'] == 1
    assert result['results'][9]['state'] == 'failed' and result['results'][-1]['state'] == 'complete'
    assert len(seen) == 19 * 4
    assert all(s['depth'] == 1.6 and s['smoothing'] == .17 for s in seen)
    assert {s['bore'] for s in seen} == {0, 8}
    assert {s['invert'] for s in seen} == {False, True}
    assert len(client.get('/api/families').json()['families']) == 19
    assert len(list(families.FAMILY_ROOT.rglob('*.stl'))) == 76


def test_progress_remains_readable_while_a_map_is_meshing(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def build(masks, settings):
        entered.set()
        assert release.wait(10)
        return trimesh.creation.cylinder(radius=12.5, height=70, sections=16), [], {}
    monkeypatch.setattr(families.roller, 'build', build)
    with ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setattr(families, '_executor', executor)
        try:
            response = bulk([('first.png', png()), ('second.png', png())])
            assert response.status_code == 202
            job_id = response.json()['job_id']
            assert entered.wait(5)
            status = client.get(f'/api/families/jobs/{job_id}')
            assert status.status_code == 200 and status.json()['state'] == 'running'
            assert status.json()['completed'] == 0
        finally:
            release.set()
    assert client.get(f'/api/families/jobs/{job_id}').json()['succeeded'] == 2
