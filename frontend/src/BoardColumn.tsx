import { CSSProperties, ReactNode, useEffect, useRef, useState } from 'react';
import { useDndContext, useDroppable } from '@dnd-kit/core';
import { SortableContext, verticalListSortingStrategy } from '@dnd-kit/sortable';
import { Check, ChevronLeft, ChevronRight, Columns3, MoreHorizontal, Pencil, Plus, Search, Trash2, X } from 'lucide-react';
import { Card, Column } from './api';
import './columns.css';

const accents = ['#b6a0df', '#8aafcd', '#c7ad81', '#85b8a1', '#bf94ac'];

export function ColumnNameEditor({ initialName = '', onSave, onCancel }: {
  initialName?: string; onSave: (name: string) => Promise<void>; onCancel: () => void;
}) {
  const [name, setName] = useState(initialName);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  return <form className="column-name-editor" onSubmit={async event => {
    event.preventDefault();
    if (!name.trim() || saving) return;
    setSaving(true); setError('');
    try { await onSave(name.trim()); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not save column'); }
    finally { setSaving(false); }
  }}>
    <label>Column name<input autoFocus maxLength={100} value={name} disabled={saving} onChange={event => setName(event.target.value)} onKeyDown={event => { if (event.key === 'Escape' && !saving) { event.preventDefault(); onCancel(); } }} /></label>
    <div className="column-editor-actions"><button type="submit" disabled={saving || !name.trim()}><Check size={14} />{saving ? 'Saving…' : 'Save'}</button><button type="button" onClick={onCancel} disabled={saving}><X size={14} />Cancel</button></div>
    {error && <p className="inline-error" role="alert">{error}</p>}
  </form>;
}

export function BoardColumnView({ column, cards, filtering, canMoveLeft, canMoveRight, onOpen, onRename, onDelete, onMoveColumn, onAdd, renderCard }: {
  column: Column; cards: Card[]; filtering: boolean; canMoveLeft: boolean; canMoveRight: boolean;
  onOpen: (card: Card) => void; onRename: (column: Column, name: string) => Promise<void>;
  onDelete: (column: Column) => void; onMoveColumn: (column: Column, direction: -1 | 1) => void;
  onAdd: () => void; renderCard: (card: Card, onOpen: () => void) => ReactNode;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: `column-${column.id}` });
  const { over } = useDndContext();
  const [actionsOpen, setActionsOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const actions = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const highlighted = isOver || cards.some(card => over?.id === `card-${card.id}`);
  const headingId = `column-title-${column.id}`;
  const actionsId = `column-actions-${column.id}`;

  useEffect(() => {
    if (!actionsOpen) return;
    const dismissOutside = (event: Event) => {
      if (event.target instanceof Node && !actions.current?.contains(event.target)) setActionsOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setActionsOpen(false); toggle.current?.focus(); }
    };
    document.addEventListener('pointerdown', dismissOutside);
    document.addEventListener('focusin', dismissOutside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', dismissOutside);
      document.removeEventListener('focusin', dismissOutside);
      document.removeEventListener('keydown', escape);
    };
  }, [actionsOpen]);

  const finishRenaming = () => { setRenaming(false); toggle.current?.focus(); };
  return <section ref={setNodeRef} aria-labelledby={headingId} className={`board-column ${highlighted ? 'column-over' : ''}`} style={{ '--column-accent': accents[column.id % accents.length] } as CSSProperties}>
    <header className="column-header">
      <div className="column-heading"><span className="column-marker" aria-hidden="true" /><h2 id={headingId}>{column.name}</h2><span className="column-count" aria-label={`${column.cards.length} ${column.cards.length === 1 ? 'game' : 'games'} in ${column.name}`}>{column.cards.length}</span></div>
      <div className="column-actions" ref={actions}>
        <button ref={toggle} className="column-options" aria-label={`Options for ${column.name}`} aria-expanded={actionsOpen} aria-controls={actionsOpen ? actionsId : undefined} onClick={() => setActionsOpen(!actionsOpen)}><MoreHorizontal size={18} /></button>
        {actionsOpen && <div className="column-popover" id={actionsId} role="group" aria-label={`${column.name} actions`}>
          <button onClick={() => { setActionsOpen(false); setRenaming(true); }}><Pencil size={14} />Rename column</button>
          <button disabled={!canMoveLeft} onClick={() => { setActionsOpen(false); onMoveColumn(column, -1); }}><ChevronLeft size={15} />Move left</button>
          <button disabled={!canMoveRight} onClick={() => { setActionsOpen(false); onMoveColumn(column, 1); }}><ChevronRight size={15} />Move right</button>
          <div className="column-popover-divider" />
          <button className="column-delete" disabled={column.cards.length > 0} title={column.cards.length ? 'Move all games out before deleting this column' : 'Delete this empty column'} onClick={() => { setActionsOpen(false); onDelete(column); }}><Trash2 size={14} />Delete column</button>
        </div>}
      </div>
    </header>
    {renaming && <ColumnNameEditor initialName={column.name} onCancel={finishRenaming} onSave={async name => { await onRename(column, name); finishRenaming(); }} />}
    <div className="column-caption">{highlighted ? 'Release to place game' : filtering ? `${cards.length} of ${column.cards.length} shown` : column.cards.length ? `${column.cards.length} ${column.cards.length === 1 ? 'game' : 'games'} in this chapter` : 'A fresh start'}</div>
    <SortableContext items={cards.map(card => `card-${card.id}`)} strategy={verticalListSortingStrategy}>
      <div className="card-stack" tabIndex={0} aria-label={`Games in ${column.name}`}>
        {cards.map(card => renderCard(card, () => onOpen(card)))}
        {cards.length === 0 && <div className="empty-column">
          <span className="empty-column-icon">{filtering && column.cards.length > 0 ? <Search size={21} /> : <Columns3 size={21} />}</span>
          <strong>{filtering && column.cards.length > 0 ? 'No matching games' : 'Room for a new adventure'}</strong>
          <p>{filtering && column.cards.length > 0 ? 'Try another title or clear your search.' : 'Drop a game here, or add one below.'}</p>
        </div>}
      </div>
    </SortableContext>
    <footer className="column-footer"><button onClick={onAdd} aria-label={`Add game to ${column.name}`}><Plus size={15} />Add game</button></footer>
  </section>;
}
