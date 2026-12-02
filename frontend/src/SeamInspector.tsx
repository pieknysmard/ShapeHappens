import { useEffect, useRef, useState } from 'react';

type Preview = { seam: string; image: string; processing: { crop_box?: number[] }; inspection: { width_fraction: number } };
type Source = { blob: Blob; image: HTMLImageElement; id: number };
const clamp = (value: number) => Math.min(1, Math.max(0, value));

function approximateSeam(image: HTMLImageElement, width: number, height: number, crop: boolean, position: number, mirror: boolean) {
  const map = document.createElement('canvas'); map.width = width; map.height = height;
  const context = map.getContext('2d')!;
  const cropWidth = crop ? Math.floor(image.naturalWidth / 2) : image.naturalWidth;
  const left = crop ? Math.floor((image.naturalWidth - cropWidth) * position) : 0;
  context.imageSmoothingQuality = 'high';
  context.drawImage(image, left, 0, cropWidth, image.naturalHeight, 0, 0, width, height);
  const pixels = context.getImageData(0, 0, width, height);
  for (let i = 0; i < pixels.data.length; i += 4) {
    const gray = pixels.data[i + 3] < 128 ? 255 : Math.round(.299 * pixels.data[i] + .587 * pixels.data[i + 1] + .114 * pixels.data[i + 2]);
    pixels.data[i] = pixels.data[i + 1] = pixels.data[i + 2] = gray; pixels.data[i + 3] = 255;
  }
  context.putImageData(pixels, 0, 0);
  let periodic = map;
  if (mirror) {
    periodic = document.createElement('canvas'); periodic.width = width * 2; periodic.height = height;
    const mirrored = periodic.getContext('2d')!;
    mirrored.drawImage(map, 0, 0); mirrored.translate(width * 2, 0); mirrored.scale(-1, 1); mirrored.drawImage(map, 0, 0);
  }
  const side = Math.max(1, Math.round(periodic.width * .075));
  const strip = document.createElement('canvas'); strip.width = side * 2; strip.height = height;
  const output = strip.getContext('2d')!;
  output.drawImage(periodic, periodic.width - side, 0, side, height, 0, 0, side, height);
  output.drawImage(periodic, 0, 0, side, height, side, 0, side, height);
  return strip.toDataURL('image/png');
}

export function SeamInspector({ preset, label, width, height, file, sourceUrl, crop, position, mirror, disabled, onPosition }: {
  preset: string; label: string; width: number; height: number; file: File | null; sourceUrl: string;
  crop: boolean; position: number; mirror: boolean; disabled: boolean; onPosition: (position: number) => void;
}) {
  const [source, setSource] = useState<Source | null>(null);
  const [approximate, setApproximate] = useState('');
  const [exact, setExact] = useState<{ key: string; preview: Preview } | null>(null);
  const [error, setError] = useState('');
  const [dragging, setDragging] = useState(false);
  const serial = useRef(0);
  const pointer = useRef<{ x: number; position: number; width: number } | null>(null);
  const key = source ? `${source.id}:${position}:${crop}:${mirror}` : '';
  const ready = Boolean(exact && exact.key === key);

  useEffect(() => {
    const controller = new AbortController(); let objectUrl = '';
    setSource(null); setApproximate(''); setExact(null); setError('');
    if (!file && !sourceUrl) return;
    async function load() {
      try {
        let blob: Blob;
        if (file) blob = file;
        else {
          const response = await fetch(sourceUrl, { signal: controller.signal });
          if (!response.ok) throw new Error('Saved artwork could not be loaded.');
          blob = await response.blob();
        }
        if (controller.signal.aborted) return;
        objectUrl = URL.createObjectURL(blob);
        const image = new Image(); image.src = objectUrl; await image.decode();
        if (!controller.signal.aborted) setSource({ blob, image, id: ++serial.current });
      } catch (e) { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : String(e)); }
    }
    void load();
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [file, sourceUrl]);

  useEffect(() => {
    if (!source) return;
    const frame = requestAnimationFrame(() => {
      setApproximate(approximateSeam(source.image, width, height, crop, position, mirror));
    });
    return () => cancelAnimationFrame(frame);
  }, [source, width, height, crop, position, mirror]);

  useEffect(() => {
    if (!source) return;
    const controller = new AbortController(); let timer: ReturnType<typeof setTimeout>;
    setError('');
    async function update() {
      try {
        const form = new FormData(); form.append('image', source!.blob, 'artwork.png');
        form.append('preset', preset); form.append('center_crop', String(crop)); form.append('crop_position', String(position)); form.append('mirror', String(mirror));
        const response = await fetch('/api/families/artwork-preview', { method: 'POST', body: form, signal: controller.signal });
        if (response.status === 429) { if (!controller.signal.aborted) timer = setTimeout(update, 300); return; }
        const preview = await response.json();
        if (!response.ok) throw new Error(typeof preview.detail === 'string' ? preview.detail : 'Could not prepare the seam preview.');
        if (!controller.signal.aborted) setExact({ key, preview });
      } catch (e) { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : String(e)); }
    }
    timer = setTimeout(update, 150);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [source, key, preset, crop, position, mirror]);

  if (!file && !sourceUrl) return null;
  const display = ready ? exact!.preview.seam : approximate;
  const range = source ? source.image.naturalWidth - Math.floor(source.image.naturalWidth / 2) : 1;
  const step = 1 / range;
  return <section className="seam-inspector" aria-label={`${label} seam inspection`}>
    <div className="seam-title"><strong>Inspect wrap seam · 15% width</strong><span className={ready ? 'seam-ready' : ''}>{error ? 'Preview unavailable' : ready ? 'Exact crop preview' : 'Updating exact preview…'}</span></div>
    <p className="hint">Right edge → join ← left edge. {crop ? 'Drag artwork horizontally to shift the cut-out. Scroll down to inspect the full roller length.' : 'Enable double-width cropping to move the cut-out; this view is inspection only.'}</p>
    {display ? <div className={`seam-view ${dragging ? 'dragging' : ''}`} role="slider" aria-label={`${label} draggable seam preview`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={position * 100} aria-disabled={disabled || !crop} tabIndex={disabled ? -1 : 0}
      onPointerDown={e => { if (disabled || !crop || !source || e.button !== 0) return; if ((e.target as HTMLElement).closest('button')) return; pointer.current = { x: e.clientX, position, width: e.currentTarget.clientWidth }; e.currentTarget.setPointerCapture(e.pointerId); setDragging(true); }}
      onPointerMove={e => { if (!(e.buttons & 1)) { pointer.current = null; setDragging(false); return; } if (pointer.current && !disabled && crop) onPosition(clamp(pointer.current.position - (e.clientX - pointer.current.x) / pointer.current.width * .15)); }}
      onPointerUp={() => { pointer.current = null; setDragging(false); }} onPointerCancel={() => { pointer.current = null; setDragging(false); }} onLostPointerCapture={() => { pointer.current = null; setDragging(false); }}
      onKeyDown={e => { if (!crop || disabled) return; if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); onPosition(clamp(position + (e.key === 'ArrowRight' ? step : -step))); } }}>
      <div className="seam-image-wrap"><img src={display} draggable={false} alt={`${label} final wrap seam, right and left edges joined at the centre line`} /><span className="seam-guide" aria-hidden="true" /></div>
    </div> : <p className="hint">Loading artwork…</p>}
    <label className="seam-position"><span>Crop position · {(position * 100).toFixed(2)}%</span><input aria-label={`${label} crop position`} type="range" min={0} max={1} step={.0001} value={position} disabled={disabled || !crop || !source} onChange={e => onPosition(Number(e.target.value))} /></label>
    <div className="seam-actions"><button type="button" disabled={disabled || !crop} onClick={() => onPosition(.5)}>Centre crop</button><span>{crop && source ? `Window starts at X ${Math.floor(range * position)} px in the original` : 'No crop applied'}</span></div>
    <p className="hint">{ready ? 'Uses the exact processed depth map. Mesh smoothing is applied later; inspect the STL too.' : 'Live view is approximate while moving. Wait for “Exact crop preview” before the final visual check.'}{mirror ? ' Mirror tiling is included in this seam view.' : ''}</p>
    {error && <p className="error" role="alert">{error}</p>}
    {ready && <details><summary>See full cut-out</summary><img className="seam-full-crop" src={exact!.preview.image} alt={`${label} complete processed cut-out`} /></details>}
  </section>;
}
