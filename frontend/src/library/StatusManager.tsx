import { useState } from 'react';
import { ArrowDown, ArrowUp, Pencil, Plus, Trash2, X } from 'lucide-react';
import { api, Board, Column } from '../api';
import { errorText } from '../format';
import { Modal } from '../modal';

export function StatusManager({ columns, hidden, onClose, onChanged, onError }: { columns: Column[]; hidden: NonNullable<Board['hidden']>; onClose: () => void; onChanged: () => Promise<void>; onError: (message: string) => void }) {
  const [editing, setEditing] = useState<number | 'new' | null>(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const sorted = [...columns].sort((a, b) => a.position - b.position);
  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    try { await action(); await onChanged(); setEditing(null); }
    catch (e) { onError(errorText(e, 'Could not update statuses')); }
    finally { setBusy(false); }
  }
  async function swap(index: number, direction: -1 | 1) {
    const next = [...sorted];
    [next[index], next[index + direction]] = [next[index + direction], next[index]];
    await run(() => api.reorderColumns(next.map(item => item.id)));
  }
  const editor = (onSave: () => Promise<unknown>) => <form className="status-editor" onSubmit={event => { event.preventDefault(); if (name.trim()) void run(onSave); }}>
    <input autoFocus aria-label="Status name" maxLength={100} value={name} onChange={event => setName(event.target.value)} 
      onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); setEditing(null); } }} />
    <button className="button button-primary" disabled={busy || !name.trim()}>Save</button>
    <button type="button" className="button button-secondary" onClick={() => setEditing(null)}>Cancel</button>
  </form>;
  return <Modal label="Manage statuses" className="status-modal" onClose={onClose}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button>
    <div className="eyebrow">LIBRARY</div><h2>Manage statuses</h2>
    <p className="modal-intro">Statuses are the tabs along the top. Rename them, change their order, or add your own.</p>
    <ul className="status-list">
      {sorted.map((column, index) => {
        const hiddenCount = hidden.filter(card => card.column_id === column.id).length;
        const count = column.cards.length + hiddenCount;
        return <li key={column.id}>
        {editing === column.id ? editor(() => api.renameColumn(column.id, name.trim())) : <>
          <span className="status-name">{column.name}<small>{count} {count === 1 ? 'game' : 'games'}{hiddenCount > 0 && `, ${hiddenCount} hidden`}</small></span>
          <button className="icon-button" aria-label={`Rename ${column.name}`} disabled={busy} onClick={() => { setName(column.name); setEditing(column.id); }}><Pencil size={14} /></button>
          <button className="icon-button" aria-label={`Move ${column.name} earlier`} disabled={busy || index === 0} onClick={() => void swap(index, -1)}><ArrowUp size={14} /></button>
          <button className="icon-button" aria-label={`Move ${column.name} later`} disabled={busy || index === sorted.length - 1} onClick={() => void swap(index, 1)}><ArrowDown size={14} /></button>
          <button className="icon-button danger" aria-label={`Delete ${column.name}`} disabled={busy || count > 0} 
            title={count ? 'Move its games to another status first' : 'Delete this empty status'} 
            onClick={() => { if (window.confirm(`Delete “${column.name}”?`)) void run(() => api.deleteColumn(column.id)); }}><Trash2 size={14} /></button>
        </>}
      </li>;
      })}
    </ul>
    {editing === 'new' ? editor(() => api.createColumn(name.trim())) : <button className="button button-secondary" onClick={() => { setName(''); setEditing('new'); }}>
      <Plus size={15} /> Add status</button>}
  </Modal>;
}
