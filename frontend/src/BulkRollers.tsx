import { useEffect, useRef, useState } from 'react';
import { SeamInspector } from './SeamInspector';
import { LineSelector, resolvedLineName, type RollerLine } from './LineSelector';

const presets = {
  standard: { label: 'Standard · 100 × Ø40 mm', diameter: 40, length: 100, width: 1257, height: 1000 },
  mini: { label: 'Mini · 70 × Ø25 mm', diameter: 25, length: 70, width: 785, height: 700 },
  extended: { label: 'Extended · 150 × Ø30 mm', diameter: 30, length: 150, width: 942, height: 1500 },
};
type Preset = keyof typeof presets;
type Row = { index: number; filename: string; title: string; state: string; family_id?: string; error?: string; saved_to?: string; recovery_id?: string; recovery_error?: string };
type Job = { job_id: string; state: string; completed: number; total: number; succeeded: number; failed: number; current: string; results: Row[]; error?: string };
type RecoveryConfig = { line: string; line_name: string; item: { preset: Preset; center_crop: boolean; crop_position: number; pair_reliefs: boolean; variants: string[]; hole_diameter: number; settings: { depth: number; quality: string; smoothing: number; min_wall: number; seamless: boolean } } };
type Recovery = { id: string; state: string; filename: string; error: string; suggestion: string; attempts: number; source_available: boolean; source_url: string | null; config: RecoveryConfig; history: { state: string; error?: string; utc: string }[] };
const storageKey = 'shapehappens-bulk-job';
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.detail || data.error || 'Request failed.'), { status: response.status });
  return data;
}

export function BulkRollers({ lines, line, lineName, disabled, onComplete, onOpen }: { lines: RollerLine[]; line: string; lineName: string; disabled: boolean; onComplete: () => void; onOpen: (id: string) => void }) {
  const [files, setFiles] = useState<File[]>([]);
  const [bulkLine, setBulkLine] = useState(line);
  const [bulkLineName, setBulkLineName] = useState(lineName);
  const [expanded, setExpanded] = useState(true);
  const [preset, setPreset] = useState<Preset>('standard');
  const [depth, setDepth] = useState(1);
  const [quality, setQuality] = useState('standard');
  const [smoothing, setSmoothing] = useState(.06);
  const [minWall, setMinWall] = useState(.8);
  const [crop, setCrop] = useState(true);
  const [position, setPosition] = useState(.5);
  const [mirror, setMirror] = useState(false);
  const [full, setFull] = useState(true);
  const [hole, setHole] = useState(false);
  const [diameter, setDiameter] = useState(8);
  const [pair, setPair] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [jobId, setJobId] = useState<string | null>(() => localStorage.getItem(storageKey));
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState('');
  const [recoveries, setRecoveries] = useState<Recovery[]>([]);
  const [recovery, setRecovery] = useState<Recovery | null>(null);
  const [recoveryError, setRecoveryError] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const formElement = useRef<HTMLFormElement>(null);
  const completion = useRef(onComplete);
  completion.current = () => { onComplete(); void refreshRecovery(); };
  const busy = submitting || Boolean(jobId);
  async function refreshRecovery() {
    try { setRecoveries((await request<{ tickets: Recovery[] }>('/api/families/recovery')).tickets); setRecoveryError(''); }
    catch (e) { setRecoveryError(e instanceof Error ? e.message : String(e)); }
  }
  useEffect(() => { void refreshRecovery(); }, []);
  async function fixFailed(id: string) {
    if (busy || disabled) return;
    setSubmitting(true); setError('');
    try {
      const ticket = await request<Recovery>(`/api/families/recovery/${id}`);
      if (ticket.state !== 'pending') { await refreshRecovery(); throw new Error('This roller is already being retried or has been saved. Refresh the recovery list.'); }
      const config = ticket.config, item = config.item;
      setRecovery(ticket); setFiles([]); setBulkLine(config.line); setBulkLineName(config.line_name);
      setPreset(item.preset); setDepth(item.settings.depth); setQuality(item.settings.quality);
      setSmoothing(item.settings.smoothing); setMinWall(item.settings.min_wall);
      setCrop(item.center_crop); setPosition(item.crop_position); setMirror(item.settings.seamless);
      setFull(item.variants.includes('F')); setHole(item.variants.includes('H'));
      setDiameter(item.hole_diameter); setPair(item.pair_reliefs); setExpanded(true);
      formElement.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setSubmitting(false); }
  }
  useEffect(() => {
    if (!jobId) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const state = await request<Job>(`/api/families/jobs/${jobId}`);
        if (disposed) return;
        setJob(state); setError('');
        if (state.state === 'complete' || state.state === 'failed') {
          setJobId(null); completion.current();
        } else timer = setTimeout(poll, 1000);
      } catch (e) {
        if (disposed) return;
        if (e instanceof Error && 'status' in e && e.status === 404) {
          localStorage.removeItem(storageKey); setJobId(null);
          setError('This progress report expired. Completed rollers remain in Saved families; retained failures are in Failed rollers to fix.');
          completion.current(); return;
        }
        setError(e instanceof Error ? e.message : String(e));
        timer = setTimeout(poll, 4000);
      }
    }
    void poll();
    return () => { disposed = true; clearTimeout(timer); };
  }, [jobId]);
  function choose(selected: File[]) {
    if (busy || disabled) return;
    setFiles(recovery ? selected.slice(0, 1) : selected); setError('');
  }
  async function generate(event: React.FormEvent) {
    event.preventDefault();
    if (busy || disabled || (!files.length && !recovery)) return;
    if (recovery && !recovery.source_available && !files.length) { setError('Upload a replacement PNG for this roller.'); return; }
    if (!full && !hole) { setError('Choose Solid, Hole, or both.'); return; }
    if (files.length > 50) { setError('Choose at most 50 maps per batch.'); return; }
    setSubmitting(true); setError('');
    try {
      const size = presets[preset];
      const form = new FormData();
      form.append('config', JSON.stringify({ line: bulkLine, line_name: resolvedLineName(lines, bulkLine, bulkLineName), item: {
        preset, center_crop: crop, crop_position: position, pair_reliefs: pair,
        variants: [...(full ? ['F'] : []), ...(hole ? ['H'] : [])], hole_diameter: diameter,
        settings: { mode: 'roller', diameter: size.diameter, length: size.length, bore: 0, depth, quality, smoothing, min_wall: minWall, seamless: mirror, invert: false, proportions: false },
      } }));
      if (recovery) { if (files[0]) form.append('image', files[0]); }
      else files.forEach(file => form.append('images', file));
      const state = await request<Job>(recovery ? `/api/families/recovery/${recovery.id}/retry` : '/api/families/bulk', { method: 'POST', body: form });
      localStorage.setItem(storageKey, state.job_id); setJob(state); setJobId(state.job_id);
      if (recovery) { setRecovery(null); setFiles([]); }
      void refreshRecovery();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setSubmitting(false); }
  }
  const numeric = (label: string, value: number, setter: (v: number) => void, min: number, max: number, step: number) => <label className="field"><span>{label}</span><input aria-label={`Bulk ${label}`} type="number" required value={Number.isFinite(value) ? value : ''} min={min} max={max} step={step} onChange={e => setter(e.target.value === '' ? NaN : Number(e.target.value))} /></label>;
  return <details className="panel bulk-rollers" open={expanded} onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>Bulk create rollers · multiple maps, common settings</summary>
    <p>Each map becomes a separate saved family. Titles come from filenames; family numbers are automatic. A failed map is skipped while the rest continue.</p>
    <form ref={formElement} onSubmit={generate}><fieldset className="family-fieldset" disabled={busy || disabled}>
      {recovery && <div className="recovery-edit"><strong>Fixing: {recovery.filename}</strong><p className="bulk-failure">{recovery.error}</p><p>{recovery.suggestion}</p><p>{recovery.source_available ? 'The original source is retained. Retry with it, or choose one replacement PNG below.' : 'This source could not be retained in full. Choose a replacement PNG below.'}</p>{recovery.source_url && <a href={recovery.source_url} download>Download retained source</a>} <button type="button" onClick={() => { setRecovery(null); setFiles([]); setError(''); }}>Return to new bulk creation</button></div>}
      <div className="family-upload" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); choose(Array.from(e.dataTransfer.files)); }}>
        <strong>{files.length ? (recovery ? `Replacement: ${files[0].name}` : `${files.length} maps selected`) : recovery ? `${recovery.source_available ? 'Retained map' : 'Replace map'}: ${recovery.filename}` : 'Drop your roller maps here'}</strong>
        <span>{recovery ? 'Optional replacement · one PNG, up to 12 MB.' : 'Up to 50 PNGs · 12 MB each · 256 MB total. A new selection replaces the list.'}</span>
        <input ref={input} hidden type="file" multiple={!recovery} accept="image/png" aria-label="Bulk roller maps" onChange={e => { choose(Array.from(e.currentTarget.files || [])); e.currentTarget.value = ''; }} />
        <button type="button" onClick={() => input.current?.click()}>{recovery ? 'Choose replacement PNG' : 'Choose roller maps'}</button>
        {recovery?.source_available && files.length > 0 && <button type="button" onClick={() => setFiles([])}>Use retained source instead</button>}
      </div>
      <div className="bulk-settings">
        <div><LineSelector lines={lines} letter={bulkLine} name={bulkLineName} prefix="Bulk " onLetter={setBulkLine} onName={setBulkLineName} />
          <label className="field"><span>Roller size for all maps</span><select aria-label="Bulk roller size" value={preset} onChange={e => setPreset(e.target.value as Preset)}>{Object.entries(presets).map(([key, p]) => <option key={key} value={key}>{p.label}</option>)}</select></label>
          {numeric('Recess depth (mm)', depth, setDepth, .1, 20, .1)}
          <label className="field"><span>Mesh quality</span><select aria-label="Bulk mesh quality" value={quality} onChange={e => setQuality(e.target.value)}><option value="draft">Draft · 0.4 mm</option><option value="standard">Standard · 0.12 mm</option><option value="fine">Fine · 0.08 mm</option></select></label>
          {numeric('Smoothing (mm)', smoothing, setSmoothing, 0, 1, .01)}{numeric('Minimum wall (mm)', minWall, setMinWall, .4, 5, .1)}
        </div><div>
          <label className="check"><input type="checkbox" checked={crop} onChange={e => setCrop(e.target.checked)} />Crop double-width artwork</label>
          {crop && <label className="seam-position">Shared crop position · {(position * 100).toFixed(0)}%<input aria-label="Bulk crop position" type="range" min={0} max={1} step={.001} value={position} onChange={e => setPosition(Number(e.target.value))} /></label>}
          <p className="hint">50% crops the center. All maps use this crop position. You can reopen an individual saved family to inspect its seam and adjust it.</p>
          <label className="check"><input type="checkbox" checked={mirror} onChange={e => setMirror(e.target.checked)} />Mirror tiling (changes artwork)</label>
          <div className="body-options"><label><input type="checkbox" checked={full} onChange={e => setFull(e.target.checked)} />Solid · F</label><label><input type="checkbox" checked={hole} onChange={e => setHole(e.target.checked)} />Hole · H</label></div>
          {hole && numeric('Hole diameter (mm)', diameter, setDiameter, .1, 180, .1)}
          <label className="check"><input type="checkbox" checked={pair} onChange={e => setPair(e.target.checked)} />Generate both embossed and debossed versions</label>
          <p className="hint">When off, generates embossed clay (recessed roller) only. Original PNGs, processed PNGs, STLs and settings use the existing roller-families storage.</p>
        </div>
      </div>
      {recovery && (recovery.source_available || files[0]) && <SeamInspector preset={preset} label="Recovery map" width={presets[preset].width} height={presets[preset].height} file={files[0] || null} sourceUrl={recovery.source_url || ''} crop={crop} position={position} mirror={mirror} disabled={busy || disabled} onPosition={setPosition} />}
      {files.length > 0 && <details><summary>Selected maps ({files.length})</summary><ol className="bulk-file-list">{files.map((file, i) => <li key={i}>{file.name} → {file.name.replace(/\.[^.]+$/, '')}</li>)}</ol></details>}
      <button className="primary" disabled={(!files.length && !recovery) || busy || disabled} type="submit">{busy ? 'Creating rollers…' : recovery ? 'Retry this roller with these settings' : `Create ${files.length || ''} roller families`}</button>
    </fieldset></form>
    {error && <div className="error" role="alert">{error}</div>}
    {job && <div className="family-progress" role="status"><strong>{job.state === 'complete' ? 'Bulk creation finished' : job.state === 'failed' ? 'Bulk creation stopped' : 'Bulk creation in progress'} · {job.completed}/{job.total} maps</strong><progress value={job.completed} max={job.total} /><span>{job.succeeded} saved · {job.failed} skipped{job.current ? ` · ${job.current}` : ''}</span>{job.error && <p className="error">{job.error}</p>}
      <ol className="bulk-file-list">{job.results.map(row => <li key={row.index}><strong>{row.filename}</strong> — {row.state === 'complete' ? <><span>Saved as {row.family_id}</span> <button disabled={disabled} onClick={() => onOpen(row.family_id!)}>Open family</button></> : <><span className="bulk-failure">Failed: {row.error}</span>{row.recovery_id && <button disabled={busy || disabled} onClick={() => void fixFailed(row.recovery_id!)}>Fix & retry</button>}</>}{row.recovery_error && <p className="bulk-failure">{row.recovery_error}</p>}</li>)}</ol>
    </div>}
    <section className="bulk-recovery"><h3>Failed rollers to fix ({recoveries.length})</h3><p className="hint">Errors, sources and settings are retained on disk across browser refreshes and server restarts. Fix one roller at a time; successful families stay saved.</p><button disabled={busy} onClick={() => void refreshRecovery()}>Refresh failed rollers</button>{recoveryError && <p className="error">{recoveryError}</p>}
      {!recoveries.length && <p className="hint">No retained failures need attention.</p>}
      {recoveries.map(ticket => <article className="recovery-ticket" key={ticket.id}><strong>{ticket.filename}</strong><p className="bulk-failure">{ticket.error}</p><p>{ticket.suggestion}</p><span>{ticket.attempts} failed attempt{ticket.attempts === 1 ? '' : 's'} · {ticket.state === 'retrying' ? 'Retry in progress' : 'Needs attention'}</span><div><button disabled={busy || disabled || ticket.state !== 'pending'} onClick={() => void fixFailed(ticket.id)}>Fix settings / replace PNG & retry</button>{ticket.source_url && <a href={ticket.source_url} download>Download source</a>}</div><details><summary>Attempt history</summary>{ticket.history.map((attempt, i) => <p key={i}>{new Date(attempt.utc).toLocaleString()} · {attempt.error || attempt.state}</p>)}</details></article>)}
    </section>
  </details>;
}
