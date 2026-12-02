import json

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
    monkeypatch.setattr(families.roller, 'build', lambda *_: (trimesh.creation.cylinder(radius=12.5, height=70, sections=16), [], {}))


def create(name='Christmas', source=None):
    return client.post('/api/families/batch', data={'config': json.dumps({
        'line': 'C', 'line_name': name, 'title': 'Snowflakes', 'items': [item()],
    })}, files={'mini': ('Snowflakes.png', png() if source is None else source, 'image/png')})


def lines():
    response = client.get('/api/families/lines')
    assert response.status_code == 200
    return {entry['letter']: entry for entry in response.json()['lines']}


def test_named_lines_are_visible_locked_and_survive_restart():
    assert len(lines()) == 26 and not any(entry['locked'] for entry in lines().values())
    assert create().json()['state'] == 'complete'
    families._jobs.clear()
    assert lines()['C'] == {'letter': 'C', 'name': 'Christmas', 'locked': True}
    assert lines()['D'] == {'letter': 'D', 'name': '', 'locked': False}


def test_single_and_bulk_cannot_reassign_reserved_letter():
    create()
    renamed = create('Autumn')
    assert renamed.status_code == 409 and 'Christmas' in renamed.json()['detail']
    bulk = client.post('/api/families/bulk', data={'config': json.dumps({
        'line': 'C', 'line_name': 'Autumn', 'item': item(),
    })}, files=[('images', ('Leaf.png', png(), 'image/png'))])
    assert bulk.status_code == 202 and bulk.json()['failed'] == 1
    assert 'Christmas' in bulk.json()['results'][0]['error']
    assert lines()['C']['name'] == 'Christmas'
    assert len(client.get('/api/families').json()['families']) == 1


def test_existing_line_uses_canonical_name_when_omitted_or_differently_cased():
    create()
    for name in ['', 'christmas']:
        response = create(name)
        assert response.status_code == 202 and response.json()['family']['line_name'] == 'Christmas'


def test_queued_job_protects_letter_from_conflicting_assignment(monkeypatch):
    class DeferredExecutor:
        def submit(self, function, *args):
            self.function, self.args = function, args
    executor = DeferredExecutor()
    monkeypatch.setattr(families, '_executor', executor)
    queued = create(source=b'not PNG')
    assert queued.status_code == 202 and queued.json()['state'] == 'queued'
    assert lines()['C']['locked'] is True
    assert create('Autumn').status_code == 409
    executor.function(*executor.args)
    # An unsuccessful first attempt does not create a permanent designation.
    assert lines()['C']['locked'] is False
