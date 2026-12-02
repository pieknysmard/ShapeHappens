export type RollerLine = { letter: string; name: string; locked: boolean };

export function resolvedLineName(lines: RollerLine[], letter: string, draft: string) {
  return lines.find(line => line.letter === letter && line.locked)?.name || draft;
}

export function LineSelector({ lines, letter, name, onLetter, onName, prefix = '', lockLetter = false }: {
  lines: RollerLine[]; letter: string; name: string; onLetter: (letter: string) => void;
  onName: (name: string) => void; prefix?: string; lockLetter?: boolean;
}) {
  const selected = lines.find(line => line.letter === letter);
  const locked = Boolean(selected?.locked);
  const displayName = resolvedLineName(lines, letter, name);
  return <>
    <label className="line-choice">Line letter<select aria-label={`${prefix}Line letter`} disabled={lockLetter || !lines.length} value={letter} onChange={e => {
      const next = e.target.value;
      onLetter(next); onName(lines.find(line => line.letter === next)?.name || '');
    }}>{lines.map(line => <option key={line.letter} value={line.letter}>{line.locked ? `${line.letter} — ${line.name} · reserved` : `${line.letter} — Available`}</option>)}</select></label>
    <label className="line-choice">Line type / name<input aria-label={`${prefix}Line name`} className={locked ? 'line-name-locked' : ''} value={displayName} readOnly={locked} required={!locked} disabled={!lines.length} maxLength={80} placeholder="e.g. Botanical" onChange={e => onName(e.target.value)} />
      <small>{locked ? `🔒 ${letter} is reserved for ${displayName}. Name locked.` : 'Name an available letter. It locks to this line after the first successful save.'}</small>
    </label>
  </>;
}
