"""Persistent roller families and bounded, transactional batch generation."""
import copy
import base64
import hashlib
import json
import logging
import re
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .geometry import roller
from .geometry.validation import export_validated
from .imaging.segment import InputError, segment
from .library import Identity, PRESETS, artwork_notes
from .models import Settings
from .imaging.roller_crop import prepare_artwork
from .imaging.seam import seam_strip

FAMILY_ROOT = Path(__file__).resolve().parents[1] / 'roller-families'
CODES = {'standard': 'S', 'mini': 'M', 'extended': 'E'}
router = APIRouter(prefix='/api/families')
_lock = threading.RLock()
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='roller-family')
_jobs = {}
_preview_gate = threading.BoundedSemaphore(2)


class FamilyItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preset: Literal['standard', 'mini', 'extended']
    settings: Settings
    variants: list[Literal['F', 'H']] = Field(default_factory=lambda: ['F'], min_length=1, max_length=2)
    hole_diameter: float = Field(8, ge=.1, le=180)
    center_crop: bool = True
    crop_position: float = Field(.5, ge=0, le=1)
    pair_reliefs: bool = True

    @model_validator(mode='after')
    def validate_geometry(self):
        diameter, length, _, _ = PRESETS[self.preset]
        if self.settings.mode != 'roller' or self.settings.diameter != diameter or self.settings.length != length or self.settings.proportions:
            raise ValueError('Family members must use their exact roller preset dimensions and fixed length.')
        if len(set(self.variants)) != len(self.variants):
            raise ValueError('Choose each body variant only once.')
        for variant in self.variants:
            variant_settings(self, variant)
        return self


def variant_settings(item, variant):
    return Settings.model_validate({**item.settings.model_dump(), 'bore': item.hole_diameter if variant == 'H' else 0})


class FamilyRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    line: str = Field('A', pattern='^[A-Z]$')
    line_name: str = Field('', max_length=80)
    number: int | None = Field(None, ge=1, le=99999)
    title: str = Field('', max_length=100)
    base_revision: int | None = Field(None, ge=1)
    items: list[FamilyItem] = Field(min_length=1, max_length=3)

    @model_validator(mode='after')
    def unique_sizes(self):
        if len({i.preset for i in self.items}) != len(self.items):
            raise ValueError('Use only one image per size in a family.')
        if self.base_revision and self.number is None:
            raise ValueError('An existing family number is required to revise a family.')
        return self


def family_dir(family_id):
    if not re.fullmatch(r'[A-Z]\d{5}', family_id):
        raise HTTPException(422, 'Family ID must be one letter and five digits.')
    return FAMILY_ROOT / family_id[0] / family_id


def latest_revision(folder):
    revisions = folder / 'revisions'
    return max([int(p.name[1:]) for p in revisions.iterdir() if p.is_dir() and re.fullmatch(r'r\d+', p.name)] or [0]) if revisions.is_dir() else 0


def read_family(family_id, revision=None):
    folder = family_dir(family_id)
    revision = revision or latest_revision(folder)
    path = folder / 'revisions' / f'r{revision:03d}' / 'family.json'
    if not revision or not path.is_file():
        raise HTTPException(404, 'Saved family revision was not found.')
    return json.loads(path.read_text(encoding='utf-8'))


def public_family(manifest):
    result = copy.deepcopy(manifest)
    base = f'/api/families/{manifest["id"]}/revisions/{manifest["revision"]}/files/'
    for item in result['items']:
        item['source_url'] = base + item['source_file']
        for variant in item['outputs']:
            for kind in ['stl', 'png', 'json']:
                variant[kind + '_url'] = base + variant[kind]
    return result


@router.get('')
def list_families():
    families = []
    if FAMILY_ROOT.is_dir():
        for folder in sorted(FAMILY_ROOT.glob('[A-Z]/[A-Z][0-9][0-9][0-9][0-9][0-9]')):
            try:
                manifest = read_family(folder.name)
                families.append({key: manifest[key] for key in ['id', 'line', 'line_name', 'number', 'title', 'revision', 'created_utc'] } | {'sizes': [i['preset'] for i in manifest['items']]})
            except (HTTPException, ValueError, OSError, KeyError):
                logging.exception('Cannot read family %s', folder.name)
    return {'families': families}


def reserved_line_name(letter):
    """Use the same canonical reservation for display and write protection."""
    name = ''
    folder = FAMILY_ROOT / letter
    if folder.is_dir():
        for existing in sorted(folder.iterdir()):
            if re.fullmatch(letter + r'\d{5}', existing.name) and latest_revision(existing):
                name = read_family(existing.name)['line_name'].strip() or name
    if not name:
        # A queued family also reserves its chosen name until it finishes, so
        # two simultaneous submissions cannot assign one letter different types.
        for job in _jobs.values():
            if job.get('state') in ['queued', 'running'] and re.fullmatch(letter + r'\d{5}', job.get('family_id', '')):
                name = job.get('line_name', '').strip()
                if name:
                    break
    return name


@router.get('/lines')
def list_lines():
    with _lock:
        lines = []
        for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
            name = reserved_line_name(letter)
            lines.append({'letter': letter, 'name': name, 'locked': bool(name)})
        return {'lines': lines}


@router.get('/jobs/{job_id}')
def job_status(job_id: str):
    with _lock:
        if job_id not in _jobs:
            raise HTTPException(404, 'Batch job not found. Reopen the saved family from the library if the server restarted.')
        return copy.deepcopy(_jobs[job_id])


def safe_stem(filename):
    # Keep the source name after the prefix, without paths, existing family prefixes or Windows punctuation.
    stem = Path((filename or 'artwork.png').replace('\\', '/')).stem
    stem = re.sub(r'^[A-Z]\d{5}-[SME][HF][_-]?', '', stem)
    return re.sub(r'[^\w.-]+', '_', stem, flags=re.UNICODE).strip('._')[:48] or 'artwork'


def progress(job_id, **values):
    with _lock:
        _jobs[job_id].update(values)


@router.post('/artwork-preview')
def artwork_preview(image: UploadFile = File(...), preset: str = Form(...), center_crop: bool = Form(True), crop_position: float = Form(.5, ge=0, le=1), mirror: bool = Form(False)):
    if preset not in PRESETS:
        raise HTTPException(422, 'Choose Standard, Mini or Extended.')
    if not _preview_gate.acquire(blocking=False):
        raise HTTPException(429, 'Preview is updating; please try again shortly.')
    try:
        original = image.file.read(12 * 1024 * 1024 + 1)
        if len(original) > 12 * 1024 * 1024:
            raise InputError('PNG file must be no larger than 12 MB.')
        processed, processing = prepare_artwork(original, preset, center_crop, crop_position)
        strip, inspection = seam_strip(processed, mirror)
        return {'image': 'data:image/png;base64,' + base64.b64encode(processed).decode(), 'seam': 'data:image/png;base64,' + base64.b64encode(strip).decode(), 'processing': processing, 'inspection': inspection}
    except InputError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        _preview_gate.release()


def process_batch(job_id, request, family_id, revision, pending, sources):
    try:
        progress(job_id, state='running')
        manifest = {'schema_version': 1, 'id': family_id, 'line': request.line, 'line_name': request.line_name.strip(), 'number': int(family_id[1:]), 'title': request.title.strip(), 'revision': revision, 'created_utc': datetime.now(timezone.utc).isoformat(), 'items': []}
        completed = 0
        for item in request.items:
            original, filename = sources[item.preset]
            data, processing = prepare_artwork(original, item.preset, item.center_crop, item.crop_position)
            outputs = []
            for variant in item.variants:
                reliefs = [('embossed', False), ('debossed', True)] if item.pair_reliefs else [('debossed' if item.settings.invert else 'embossed', item.settings.invert)]
                for relief, inverted in reliefs:
                    prefix = f'{family_id}-{CODES[item.preset]}{variant}'
                    progress(job_id, current=f'{prefix} · {relief}')
                    settings = Settings.model_validate({**variant_settings(item, variant).model_dump(), 'invert': inverted})
                    masks, _ = segment(data, 'roller', settings.tolerance)
                    notes = artwork_notes(data, settings, Identity(preset=item.preset))
                    if processing.get('colored_pixels_converted'):
                        notes.append(f'Automatically converted {processing["colored_pixels_converted"]:,} coloured pixels to 8-bit grayscale luminance before cropping, resizing and meshing. Original upload retained.')
                    if processing.get('resized'):
                        notes.append(f'Artwork centre-cropped and resized to the preset PNG dimensions (Lanczos); aspect-ratio adjustment {processing["aspect_stretch_percent"]:.2f}%. Original upload retained.')
                    mesh, warnings, dimensions = roller.build(masks, settings)
                    mesh, stl = export_validated(mesh)
                    stats = {'triangles': len(mesh.faces), 'bounds': mesh.bounds.tolist(), 'size': mesh.extents.tolist(), 'volume_mm3': float(mesh.volume), 'watertight': True, 'manifold': True, 'components': int(mesh.body_count), 'dimensions': dimensions}
                    stem = f'{prefix}_{safe_stem(filename)}' + (f'_{relief}' if item.pair_reliefs else '')
                    output = {'body': variant, 'relief': relief, 'prefix': prefix, 'stl': stem + '.stl', 'png': stem + '.png', 'json': stem + '.json', 'stats': stats, 'warnings': notes + warnings}
                    (pending / output['png']).write_bytes(data)
                    (pending / output['stl']).write_bytes(stl)
                    metadata = {'family_id': family_id, 'relief': relief, 'revision': revision, 'preset': item.preset, 'source_filename': filename, 'settings': settings.model_dump(), 'processing': processing, 'original_sha256': hashlib.sha256(original).hexdigest(), 'stats': stats, 'warnings': output['warnings'], 'source_sha256': hashlib.sha256(data).hexdigest(), 'stl_sha256': hashlib.sha256(stl).hexdigest()}
                    (pending / output['json']).write_text(json.dumps(metadata, indent=2), encoding='utf-8')
                    outputs.append(output)
                    completed += 1
                    progress(job_id, completed=completed)
                    del mesh, stl, masks
            source_file = outputs[0]['png']
            if item.center_crop or processing.get('grayscale_converted'):
                source_file = Path(source_file).stem + '_input.png'
                (pending / source_file).write_bytes(original)
            manifest['items'].append({'preset': item.preset, 'source_filename': filename, 'source_file': source_file, 'center_crop': item.center_crop, 'crop_position': item.crop_position, 'pair_reliefs': item.pair_reliefs, 'processing': processing, 'settings': {**item.settings.model_dump(), 'bore': 0, 'invert': False if item.pair_reliefs else item.settings.invert}, 'hole_diameter': item.hole_diameter, 'variants': item.variants, 'outputs': outputs})
        (pending / 'family.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        final = family_dir(family_id) / 'revisions' / f'r{revision:03d}'
        pending.rename(final)
        progress(job_id, state='complete', family=public_family(manifest), saved_to=str(final), current='')
    except Exception as exc:
        logging.exception('Roller batch %s failed', job_id)
        shutil.rmtree(pending, ignore_errors=True)
        error = str(exc) if isinstance(exc, (InputError, ValidationError)) else f'{"Storage" if isinstance(exc, OSError) else "Generation"} failed ({type(exc).__name__}): {str(exc) or "No additional detail was provided."}'
        progress(job_id, state='failed', error=error, current='')
    finally:
        sources.clear()


@router.post('/batch', status_code=202)
def submit_batch(config: str = Form(...), standard: UploadFile | None = File(None), mini: UploadFile | None = File(None), extended: UploadFile | None = File(None)):
    try:
        request = FamilyRequest.model_validate_json(config)
    except ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    uploads = {'standard': standard, 'mini': mini, 'extended': extended}
    return queue_family(request, uploads)


def queue_family(request, uploads, inline=False):
    with _lock:
        # Bound queued uploads and geometry memory. One batch is meshed at a time.
        if not inline and sum(j['state'] in ['queued', 'running'] for j in _jobs.values()) >= 3:
            raise HTTPException(429, 'Three batches are already active or queued. Wait for one to finish.')
        line_folder = FAMILY_ROOT / request.line
        known_name = reserved_line_name(request.line)
        if known_name and request.line_name.strip() and known_name.casefold() != request.line_name.strip().casefold():
            raise HTTPException(409, f'Line {request.line} is already designated {known_name}. Choose that name or another line letter.')
        if known_name:
            request.line_name = known_name
        numbers = [int(p.name[1:]) for p in line_folder.iterdir() if re.fullmatch(request.line + r'\d{5}', p.name)] if line_folder.is_dir() else []
        number = request.number or max(numbers or [0]) + 1
        if number > 99999:
            raise HTTPException(409, 'This line has no remaining five-digit family numbers.')
        family_id = f'{request.line}{number:05d}'
        folder = family_dir(family_id)
        current = latest_revision(folder)
        if any(j['family_id'] == family_id and j['state'] in ['queued', 'running'] for j in _jobs.values()):
            raise HTTPException(409, 'This family already has an active batch.')
        if current and request.base_revision != current:
            raise HTTPException(409, 'Reopen the latest family revision before saving changes. Existing files have not been overwritten.')
        if not current and request.base_revision:
            raise HTTPException(409, 'The family revision to update no longer exists.')
        previous = read_family(family_id, current) if current else None
        old_items = {i['preset']: i for i in previous['items']} if previous else {}
        if previous and not request.line_name.strip():
            request.line_name = previous['line_name']
        sources = {}
        for item in request.items:
            upload = uploads[item.preset]
            if upload:
                data = upload.file.read(12 * 1024 * 1024 + 1)
                if len(data) > 12 * 1024 * 1024:
                    raise HTTPException(422, f'{item.preset.title()} PNG exceeds 12 MB.')
                sources[item.preset] = (data, upload.filename)
            elif item.preset in old_items:
                old = old_items[item.preset]
                try:
                    sources[item.preset] = ((folder / 'revisions' / f'r{current:03d}' / old['source_file']).read_bytes(), old['source_filename'])
                except OSError as exc:
                    raise HTTPException(404, f'The saved {item.preset} source PNG is missing or unreadable. Upload a replacement.') from exc
            else:
                raise HTTPException(422, f'Upload an image for {item.preset}.')
        job_id = uuid.uuid4().hex
        pending = folder / 'revisions' / f'.pending-{job_id}'
        try:
            pending.mkdir(parents=True)
        except OSError as exc:
            raise HTTPException(507, 'Cannot create the family folder. Check disk space and permissions.') from exc
        # Retain only a bounded number of terminal job snapshots; families remain on disk.
        for old_id in list(_jobs):
            if len(_jobs) < 50:
                break
            if _jobs[old_id]['state'] in ['complete', 'failed']:
                del _jobs[old_id]
        _jobs[job_id] = {'job_id': job_id, 'state': 'queued', 'family_id': family_id, 'line_name': request.line_name, 'revision': current + 1, 'completed': 0, 'total': sum(len(i.variants) * (2 if i.pair_reliefs else 1) for i in request.items), 'current': ''}
        if not inline:
            _executor.submit(process_batch, job_id, request, family_id, current + 1, pending, sources)
            return copy.deepcopy(_jobs[job_id])
    process_batch(job_id, request, family_id, current + 1, pending, sources)
    with _lock:
        return copy.deepcopy(_jobs[job_id])


class BulkRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    line: str = Field('A', pattern='^[A-Z]$')
    line_name: str = Field('', max_length=80)
    item: FamilyItem


def bulk_title(filename):
    return Path(filename.replace('\\', '/')).stem[:100] or 'Untitled roller'


def recovery_dir(ticket_id):
    if not re.fullmatch(r'[0-9a-f]{32}', ticket_id):
        raise HTTPException(422, 'Invalid recovery ID.')
    return FAMILY_ROOT / '.bulk-recovery' / ticket_id


def write_recovery(ticket):
    folder = recovery_dir(ticket['id'])
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / 'recovery.tmp'
    temporary.write_text(json.dumps(ticket, indent=2), encoding='utf-8')
    temporary.replace(folder / 'recovery.json')


def read_recovery(ticket_id):
    path = recovery_dir(ticket_id) / 'recovery.json'
    if not path.is_file():
        raise HTTPException(404, 'This failed roller was not found.')
    ticket = json.loads(path.read_text(encoding='utf-8'))
    if ticket['state'] == 'retrying' and _jobs.get(ticket.get('job_id'), {}).get('state') not in ['queued', 'running']:
        ticket.update(state='pending', error='The retry was interrupted by a server restart. Your source and settings are retained; retry again.')
        write_recovery(ticket)
    return ticket


def recovery_hint(error):
    message = error.lower()
    if 'aspect' in message or 'double-width' in message or 'dimension' in message:
        return 'Check the roller size and image ratio. Turn off double-width crop for a finished single-width map, or replace the image.'
    if 'png' in message or 'image' in message:
        return 'Replace this file with a readable PNG. Files must be no larger than 12 MB.'
    if 'wall' in message or 'bore' in message:
        return 'Reduce recess depth or hole diameter, or choose a larger roller diameter.'
    if 'storage' in message or 'disk' in message or 'permission' in message:
        return 'Check free disk space and folder permissions, then retry with the retained source.'
    return 'Review the settings or replace the map, then retry this roller. The original source is retained when available.'


def public_recovery(ticket):
    result = copy.deepcopy(ticket)
    result['source_available'] = bool(ticket.get('source_file'))
    result['source_url'] = f'/api/families/recovery/{ticket["id"]}/source' if result['source_available'] else None
    result['suggestion'] = recovery_hint(ticket.get('error', ''))
    return result


def retain_failure(job_id, request, stage, index, entry, error):
    with _lock:
        ticket_id = entry.get('recovery_id') or uuid.uuid4().hex
        ticket = read_recovery(ticket_id) if entry.get('recovery_id') else {
            'id': ticket_id, 'created_utc': datetime.now(timezone.utc).isoformat(), 'history': [], 'attempts': 0,
        }
        source_file = ticket.get('source_file')
        source = stage / str(index)
        if not source_file and source.is_file():
            folder = recovery_dir(ticket_id)
            folder.mkdir(parents=True, exist_ok=True)
            source_file = 'source-000.png'
            shutil.copyfile(source, folder / source_file)
        now = datetime.now(timezone.utc).isoformat()
        ticket.update(state='pending', job_id=job_id, filename=entry['filename'], title=bulk_title(entry['filename']),
                      source_file=source_file, config=request.model_dump(), error=error,
                      updated_utc=now, attempts=ticket['attempts'] + 1)
        ticket['history'].append({'state': 'failed', 'error': error, 'utc': now, 'config': request.model_dump(), 'source_file': source_file})
        write_recovery(ticket)
        return ticket_id


@router.get('/recovery')
def list_recovery():
    with _lock:
        tickets = []
        for path in (FAMILY_ROOT / '.bulk-recovery').glob('*/recovery.json'):
            try:
                ticket = read_recovery(path.parent.name)
                if ticket['state'] != 'resolved':
                    tickets.append(public_recovery(ticket))
            except (OSError, ValueError, HTTPException):
                logging.exception('Cannot read failed roller recovery %s', path.parent.name)
        return {'tickets': sorted(tickets, key=lambda t: t.get('updated_utc', ''), reverse=True)}


@router.get('/recovery/{ticket_id}')
def get_recovery(ticket_id: str):
    with _lock:
        return public_recovery(read_recovery(ticket_id))


@router.get('/recovery/{ticket_id}/source')
def get_recovery_source(ticket_id: str):
    with _lock:
        ticket = read_recovery(ticket_id)
        source = ticket.get('source_file', '') or ''
        if not re.fullmatch(r'source-\d+\.png', source):
            raise HTTPException(404, 'The source was too large to retain; upload a replacement PNG.')
        path = recovery_dir(ticket_id) / source
        if not path.is_file():
            raise HTTPException(404, 'The retained source is missing; upload a replacement PNG.')
        return FileResponse(path, filename=ticket['filename'])


def process_bulk(job_id, request, stage, entries):
    progress(job_id, state='running')
    results = []
    try:
        for index, entry in enumerate(entries):
            filename = entry['filename']
            progress(job_id, current=filename)
            result = {'index': index, 'filename': filename, 'title': bulk_title(filename)}
            try:
                if entry.get('error'):
                    raise InputError(entry['error'])
                with (stage / str(index)).open('rb') as source:
                    upload = UploadFile(file=source, filename=filename)
                    family_request = FamilyRequest(line=request.line, line_name=request.line_name,
                                                   title=result['title'], items=[request.item])
                    child = queue_family(family_request, {request.item.preset: upload}, inline=True)
                if child['state'] != 'complete':
                    raise InputError(child.get('error', 'Roller generation failed.'))
                result.update(state='complete', family_id=child['family_id'], saved_to=child['saved_to'])
                if entry.get('recovery_id'):
                    try:
                        with _lock:
                            ticket = read_recovery(entry['recovery_id'])
                            ticket.update(state='resolved', family_id=child['family_id'], updated_utc=datetime.now(timezone.utc).isoformat())
                            ticket['history'].append({'state': 'complete', 'family_id': child['family_id'], 'utc': ticket['updated_utc']})
                            write_recovery(ticket)
                        result['recovery_id'] = ticket['id']
                    except Exception:
                        logging.exception('Roller saved, but recovery status could not be updated')
                        result['recovery_error'] = f'Family {child["family_id"]} was saved, but the recovery record could not be updated. Open this saved family instead of retrying again.'
            except Exception as exc:
                logging.exception('Bulk roller %s: %s failed', job_id, filename)
                error = exc.detail if isinstance(exc, HTTPException) else str(exc)
                result.update(state='failed', error=error or 'Roller generation failed.')
                try:
                    result['recovery_id'] = retain_failure(job_id, request, stage, index, entry, result['error'])
                except Exception:
                    logging.exception('Unable to retain failed roller %s', filename)
                    result['recovery_error'] = 'Could not save this failed upload for recovery. Keep your original file and check disk space and permissions.'
            results.append(result)
            progress(job_id, completed=len(results), succeeded=sum(r['state'] == 'complete' for r in results),
                     failed=sum(r['state'] == 'failed' for r in results), results=copy.deepcopy(results))
        progress(job_id, state='complete', current='')
    except Exception:
        logging.exception('Bulk roller job %s failed', job_id)
        progress(job_id, state='failed', error='Bulk processing stopped. Completed families remain saved.', current='')
    finally:
        # This directory is generated internally, never taken from upload names.
        if stage.resolve().parent == (FAMILY_ROOT / '.bulk-uploads').resolve():
            shutil.rmtree(stage, ignore_errors=True)


@router.post('/bulk', status_code=202)
def submit_bulk(config: str = Form(...), images: list[UploadFile] = File(...)):
    try:
        request = BulkRequest.model_validate_json(config)
    except ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not 1 <= len(images) <= 50:
        raise HTTPException(422, 'Choose between 1 and 50 roller maps.')
    with _lock:
        if sum(j['state'] in ['queued', 'running'] for j in _jobs.values()) >= 3:
            raise HTTPException(429, 'Three batches are already active or queued. Wait for one to finish.')
        job_id = uuid.uuid4().hex
        stage = FAMILY_ROOT / '.bulk-uploads' / job_id
        entries = []
        try:
            stage.mkdir(parents=True)
            total_bytes = 0
            for index, upload in enumerate(images):
                entry = {'filename': (upload.filename or 'artwork.png').replace('\\', '/').split('/')[-1]}
                data = upload.file.read(12 * 1024 * 1024 + 1)
                total_bytes += len(data)
                if total_bytes > 256 * 1024 * 1024:
                    raise HTTPException(413, 'Bulk upload exceeds 256 MB. Use a smaller batch.')
                if len(data) > 12 * 1024 * 1024:
                    entry['error'] = 'PNG exceeds 12 MB.'
                else:
                    (stage / str(index)).write_bytes(data)
                entries.append(entry)
            _jobs[job_id] = {'job_id': job_id, 'kind': 'bulk', 'family_id': 'bulk', 'state': 'queued',
                             'completed': 0, 'total': len(entries), 'succeeded': 0, 'failed': 0, 'results': [], 'current': ''}
            _executor.submit(process_bulk, job_id, request, stage, entries)
            return copy.deepcopy(_jobs[job_id])
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise


@router.post('/recovery/{ticket_id}/retry', status_code=202)
def retry_recovery(ticket_id: str, config: str = Form(''), image: UploadFile | None = File(None)):
    with _lock:
        ticket = read_recovery(ticket_id)
        if ticket['state'] == 'resolved':
            raise HTTPException(409, f'This roller is already saved as {ticket["family_id"]}. Open that family to make further changes.')
        if ticket['state'] == 'retrying':
            raise HTTPException(409, 'This roller already has a retry in progress.')
        if sum(j['state'] in ['queued', 'running'] for j in _jobs.values()) >= 3:
            raise HTTPException(429, 'Three batches are already active or queued. Wait for one to finish.')
        try:
            request = BulkRequest.model_validate_json(config) if config else BulkRequest.model_validate(ticket['config'])
        except ValidationError as exc:
            raise HTTPException(422, str(exc)) from exc
        folder = recovery_dir(ticket_id)
        filename = ticket['filename']
        if image:
            data = image.file.read(12 * 1024 * 1024 + 1)
            if len(data) > 12 * 1024 * 1024:
                raise HTTPException(422, 'Replacement PNG exceeds 12 MB.')
            filename = (image.filename or filename).replace('\\', '/').split('/')[-1]
            source_file = f'source-{len(list(folder.glob("source-*.png"))):03d}.png'
            (folder / source_file).write_bytes(data)
        else:
            source_file = ticket.get('source_file', '') or ''
            if not re.fullmatch(r'source-\d+\.png', source_file) or not (folder / source_file).is_file():
                raise HTTPException(422, 'Upload a replacement PNG; no complete source was retained for this file.')
        job_id = uuid.uuid4().hex
        stage = FAMILY_ROOT / '.bulk-uploads' / job_id
        try:
            stage.mkdir(parents=True)
            shutil.copyfile(folder / source_file, stage / '0')
            ticket.update(state='retrying', job_id=job_id, filename=filename, title=bulk_title(filename),
                          source_file=source_file, config=request.model_dump(), updated_utc=datetime.now(timezone.utc).isoformat())
            _jobs[job_id] = {'job_id': job_id, 'kind': 'bulk', 'family_id': 'bulk', 'state': 'queued',
                             'completed': 0, 'total': 1, 'succeeded': 0, 'failed': 0, 'results': [], 'current': ''}
            write_recovery(ticket)
            _executor.submit(process_bulk, job_id, request, stage, [{'filename': filename, 'recovery_id': ticket_id}])
            return copy.deepcopy(_jobs[job_id])
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            ticket['state'] = 'pending'
            write_recovery(ticket)
            if job_id in _jobs:
                progress(job_id, state='failed', error='Could not start this retry. Your recovery source is retained.')
            raise


@router.get('/{family_id}')
def get_family(family_id: str, revision: int | None = None):
    if revision is not None and revision < 1:
        raise HTTPException(422, 'Revision must be positive.')
    result = public_family(read_family(family_id, revision))
    result['revisions'] = sorted(int(p.name[1:]) for p in (family_dir(family_id) / 'revisions').iterdir() if re.fullmatch(r'r\d+', p.name) and p.is_dir())
    return result


@router.get('/{family_id}/revisions/{revision}/files/{filename}')
def get_file(family_id: str, revision: int, filename: str):
    manifest = read_family(family_id, revision)
    allowed = {output[kind] for item in manifest['items'] for output in item['outputs'] for kind in ['png', 'stl', 'json']}
    allowed.update(item['source_file'] for item in manifest['items'])
    if filename not in allowed:
        raise HTTPException(404, 'Family file not found.')
    path = family_dir(family_id) / 'revisions' / f'r{revision:03d}' / filename
    if not path.is_file():
        raise HTTPException(404, 'Family file is missing from disk.')
    return FileResponse(path, filename=filename)
