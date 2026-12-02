import json

import pytest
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


def fail(data=b'broken PNG', settings=None):
    config = {'line': 'B', 'line_name': 'Botanical', 'item': settings or item()}
    response = client.post('/api/families/bulk', data={'config': json.dumps(config)},
                           files=[('images', ('Recover me.png', data, 'image/png'))])
    assert response.status_code == 202, response.text
    result = response.json()['results'][0]
    assert result['state'] == 'failed' and result['recovery_id']
    return result['recovery_id'], config


def test_failure_reason_source_and_settings_survive_server_restart_then_settings_fix():
    settings = item(); settings['center_crop'] = True
    source = png()
    ticket_id, config = fail(source, settings)
    families._jobs.clear()  # Simulate fresh server memory; recovery lives on disk.
    tickets = client.get('/api/families/recovery').json()['tickets']
    assert len(tickets) == 1
    ticket = tickets[0]
    assert ticket['id'] == ticket_id and ticket['state'] == 'pending'
    assert 'aspect' in ticket['error'].lower()
    assert 'crop' in ticket['suggestion'].lower()
    assert ticket['config'] == families.BulkRequest.model_validate(config).model_dump()
    assert client.get(ticket['source_url']).content == source
    config['item']['center_crop'] = False
    retry = client.post(f'/api/families/recovery/{ticket_id}/retry', data={'config': json.dumps(config)})
    assert retry.status_code == 202, retry.text
    assert retry.json()['succeeded'] == 1
    family_id = retry.json()['results'][0]['family_id']
    saved = client.get(f'/api/families/{family_id}').json()
    assert saved['title'] == 'Recover me'
    assert saved['items'][0]['center_crop'] is False
    assert client.get('/api/families/recovery').json()['tickets'] == []
    resolved = client.get(f'/api/families/recovery/{ticket_id}').json()
    assert resolved['state'] == 'resolved' and resolved['family_id'] == family_id
    assert client.post(f'/api/families/recovery/{ticket_id}/retry').status_code == 409


def test_repeated_failure_stays_visible_and_replacement_fixes_only_that_map():
    ticket_id, _ = fail()
    repeated = client.post(f'/api/families/recovery/{ticket_id}/retry')
    assert repeated.status_code == 202 and repeated.json()['failed'] == 1
    ticket = client.get(f'/api/families/recovery/{ticket_id}').json()
    assert ticket['attempts'] == 2 and len(ticket['history']) == 2
    assert client.get(ticket['source_url']).content == b'broken PNG'
    fixed = client.post(f'/api/families/recovery/{ticket_id}/retry', files={'image': ('Corrected map.png', png(), 'image/png')})
    assert fixed.status_code == 202 and fixed.json()['succeeded'] == 1
    ticket = client.get(f'/api/families/recovery/{ticket_id}').json()
    assert ticket['filename'] == 'Corrected map.png' and ticket['state'] == 'resolved'
    assert client.get(ticket['source_url']).content == png()
    assert (families.recovery_dir(ticket_id) / 'source-000.png').read_bytes() == b'broken PNG'
    assert len(ticket['history']) == 3
    assert len(client.get('/api/families').json()['families']) == 1


def test_retry_validation_does_not_remove_failure_or_source():
    ticket_id, config = fail()
    config['item']['settings']['length'] = 999
    assert client.post(f'/api/families/recovery/{ticket_id}/retry', data={'config': json.dumps(config)}).status_code == 422
    ticket = client.get(f'/api/families/recovery/{ticket_id}').json()
    assert ticket['state'] == 'pending' and ticket['attempts'] == 1
    assert client.get(ticket['source_url']).content == b'broken PNG'
    assert client.get('/api/families/recovery/invalid/source').status_code == 422


def test_oversize_source_requires_replacement_and_is_not_silently_truncated():
    ticket_id, _ = fail(b'x' * (12 * 1024 * 1024 + 1))
    ticket = client.get(f'/api/families/recovery/{ticket_id}').json()
    assert ticket['source_available'] is False
    assert '12 MB' in ticket['error']
    assert client.post(f'/api/families/recovery/{ticket_id}/retry').status_code == 422
    fixed = client.post(f'/api/families/recovery/{ticket_id}/retry', files={'image': ('Smaller map.png', png(), 'image/png')})
    assert fixed.status_code == 202 and fixed.json()['succeeded'] == 1


def test_interrupted_retry_becomes_actionable_after_restart():
    ticket_id, _ = fail()
    ticket = families.read_recovery(ticket_id)
    ticket.update(state='retrying', job_id='lost-after-restart')
    families.write_recovery(ticket)
    listed = client.get('/api/families/recovery').json()['tickets'][0]
    assert listed['state'] == 'pending'
    assert 'interrupted' in listed['error']
    assert client.get(listed['source_url']).content == b'broken PNG'


def test_unexpected_error_is_reported_with_actual_reason(monkeypatch):
    def broken(*args):
        raise RuntimeError('Mesher could not resolve the pattern seam')
    monkeypatch.setattr(families.roller, 'build', broken)
    ticket_id, _ = fail(png())
    ticket = client.get(f'/api/families/recovery/{ticket_id}').json()
    assert 'RuntimeError' in ticket['error'] and 'pattern seam' in ticket['error']


def test_duplicate_retry_is_rejected_without_losing_recovery(monkeypatch):
    settings = item(); settings['center_crop'] = True
    ticket_id, config = fail(png(), settings)
    class DeferredExecutor:
        def submit(self, function, *args):
            self.function, self.args = function, args
    executor = DeferredExecutor()
    monkeypatch.setattr(families, '_executor', executor)
    config['item']['center_crop'] = False
    first = client.post(f'/api/families/recovery/{ticket_id}/retry', data={'config': json.dumps(config)})
    assert first.status_code == 202 and first.json()['state'] == 'queued'
    assert client.post(f'/api/families/recovery/{ticket_id}/retry').status_code == 409
    assert client.get('/api/families/recovery').json()['tickets'][0]['state'] == 'retrying'
    executor.function(*executor.args)
    assert client.get(f'/api/families/recovery/{ticket_id}').json()['state'] == 'resolved'
