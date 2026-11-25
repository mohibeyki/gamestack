import { useEffect, useRef, useState } from 'react';
import { Gamepad2, Plus, Search, Star, Trash2, Trophy, X } from 'lucide-react';
import { AchievementsSection } from './achievements';
import { api, Card, Column, GameSummary, SteamSource } from './api';
import { PlaytimeHistory } from './activity';
import { timeToBeatText } from './timetobeat';

// Closes the topmost dialog on Escape.
export function useEscape(onClose: () => void) {
  useEffect(() => {
    const handler = (event: KeyboardEvent) => { if (event.key === 'Escape' && !event.defaultPrevented) { event.preventDefault(); onClose(); } };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);
}

const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

// Moves focus into a modal dialog when it opens, keeps Tab inside it and gives focus back to what opened it.
// Put the returned ref and tabIndex={-1} on the dialog element.
export function useDialogFocus<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  useEffect(() => {
    const dialog = ref.current;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dialog?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Tab' || !dialog) return;
      const items = [...dialog.querySelectorAll<HTMLElement>(FOCUSABLE)];
      const first = items[0], last = items[items.length - 1];
      const active = document.activeElement;
      if (!first || !last) { event.preventDefault(); return; }
      if (!dialog.contains(active)) { event.preventDefault(); first.focus(); }
      else if (event.shiftKey && (active === first || active === dialog)) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && active === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('keydown', onKey); if (opener?.isConnected) opener.focus(); };
  }, []);
  return ref;
}

export function Cover({ game, small = false }: { game: GameSummary; small?: boolean }) {
  const src = game.cover_url?.replace(/t_thumb/, 't_cover_big');
  return src ? <img className={small ? 'cover cover-small' : 'cover'} src={src} alt="" loading="lazy" /> : <div className={small ? 'cover cover-small cover-placeholder' : 'cover cover-placeholder'}><Gamepad2 /></div>;
}

function StoreLine({ item, gameName }: { item: SteamSource; gameName: string }) {
  const minutes = item.playtime_forever ?? 0;
  const psn = item.platform === 'PlayStation';
  const gog = item.platform === 'GOG';
  const facts = [psn && item.platforms?.length ? item.platforms.join(', ') : '', minutes > 0 ? `${(minutes / 60).toFixed(1)} h played` : item.playtime_forever === 0 ? 'Not played yet' : ''].filter(Boolean);
  return <div className="store-row">
    <div className="store-row-main"><strong>{item.platform}</strong>{item.title && item.title !== gameName && <small>as “{item.title}”</small>}<span>{facts.join(' · ')}</span></div>
    {psn && <div className="store-tags">
      {item.owned && <span className="pill">Owned</span>}
      {item.ps_plus && <span className="pill">PS Plus</span>}
      {item.trophy_progress != null && <span className="pill pill-trophy"><Trophy size={11} aria-hidden="true" />{item.trophy_progress}%</span>}
      {item.platinum ? <span className="pill pill-platinum"><Trophy size={11} aria-hidden="true" />Platinum</span>
        : item.perfect && <span className="pill pill-platinum"><Trophy size={11} aria-hidden="true" />100%</span>}
    </div>}
    {gog && <div className="store-tags"><span className="pill">Owned</span></div>}
    {!psn && item.achievements_total ? <div className="store-tags">
      <span className="pill pill-trophy"><Trophy size={11} aria-hidden="true" />{item.achievements_earned ?? 0} / {item.achievements_total} achievements · {item.trophy_progress ?? 0}%</span>
      {item.perfect && <span className="pill pill-platinum"><Trophy size={11} aria-hidden="true" />100%</span>}
    </div> : null}
  </div>;
}

function totalHours(card: Card): number | null {
  const known = card.stores.map(item => item.playtime_forever).filter((minutes): minutes is number => minutes != null);
  return known.length ? known.reduce((sum, minutes) => sum + minutes, 0) / 60 : null;
}

export function GameDetail({ card, status, onClose, onSaved, onRemove }: { card: Card; status?: string; onClose: () => void; onSaved: () => Promise<void>; onRemove?: (saveEdits: () => Promise<void>) => void }) {
  const [notes, setNotes] = useState(card.notes ?? '');
  const [rating, setRating] = useState(card.user_rating == null ? '' : String(card.user_rating));
  const [finishDate, setFinishDate] = useState(card.finish_date ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  useEscape(onClose);
  const dialogRef = useDialogFocus<HTMLElement>();
  async function save() {
    setSaving(true); setError('');
    try { await api.updateCard(card.id, { notes, user_rating: rating === '' ? null : Number(rating), finish_date: finishDate || null }); await onSaved(); onClose(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Save failed'); }
    finally { setSaving(false); }
  }
  // Unsaved edits are saved just before a removal (once it is confirmed), so the server keeps them with the
  // removed game's rating, notes and finish date.
  async function saveEdits() {
    const dirty = notes !== (card.notes ?? '') || rating !== (card.user_rating == null ? '' : String(card.user_rating)) || finishDate !== (card.finish_date ?? '');
    if (dirty) await api.updateCard(card.id, { notes, user_rating: rating === '' ? null : Number(rating), finish_date: finishDate || null });
  }
  const hours = totalHours(card);
  const beat = timeToBeatText(card.game);
  const facts = [
    card.game.release_date?.slice(0, 4),
    hours != null ? (hours > 0 ? `${hours < 10 ? hours.toFixed(1) : Math.round(hours)} h played` : 'Not played yet') : '',
    card.game.aggregated_rating != null ? `IGDB ${Math.round(card.game.aggregated_rating)}/100` : '',
  ].filter(Boolean);
  const stores = [...new Set(card.stores.map(item => item.platform))];
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}><section ref={dialogRef} tabIndex={-1} className="modal detail-modal" role="dialog" aria-modal="true" aria-label={card.game.name}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button>
    <div className="detail-header">
      <Cover game={card.game} />
      <div className="detail-hero-main">
        <div className="detail-chips">{status && <span className="status-chip">{status}</span>}{stores.map(name => <span className="pill" key={name}>{name}</span>)}<span className="pill" title="IGDB ID">IGDB #{card.igdb_id}</span></div>
        <h2>{card.game.name}</h2>
        {facts.length > 0 && <p className="detail-facts">{facts.join(' · ')}</p>}
        {beat && <p className="detail-facts detail-beat">Time to beat: {beat}</p>}
        <div className="rating-control" role="group" aria-label="Your rating from 1 to 5 stars">{[1, 2, 3, 4, 5].map(value => <button key={value} type="button" className={`rating-star ${Number(rating) >= value ? 'selected' : ''}`} aria-label={`${value} out of 5 stars`} aria-pressed={Number(rating) === value} onClick={() => setRating(String(value))}><Star size={20} fill={Number(rating) >= value ? 'currentColor' : 'none'} /></button>)}{rating && <button type="button" className="rating-clear" onClick={() => setRating('')}>Clear</button>}</div>
      </div>
    </div>
    <div className="detail-fields">
      <label className="field-label">Finish date<input type="date" value={finishDate} onChange={e => setFinishDate(e.target.value)} /></label>
      <label className="field-label">Notes<textarea rows={3} value={notes} onChange={e => setNotes(e.target.value)} placeholder="Your notes…" /></label>
    </div>
    {card.stores.length > 0 && <div className="detail-section"><h3>Stores</h3>{card.stores.map(item => <StoreLine key={`${item.platform}:${item.app_id}`} item={item} gameName={card.game.name} />)}</div>}
    <PlaytimeHistory igdbId={card.igdb_id} />
    <AchievementsSection igdbId={card.igdb_id} />
    {card.dlc.length > 0 && <div className="detail-section"><h3>DLC / expansions</h3><ul className="detail-dlc">{card.dlc.map(item => <li key={item.igdb_id}>{item.name}</li>)}</ul></div>}
    <div className="detail-footer">
      {error && <div className="notice notice-error">{error}</div>}
      <div className="modal-actions">{onRemove && <button className="button button-secondary remove-button" onClick={() => onRemove(saveEdits)}><Trash2 size={14} aria-hidden="true" /> Remove from library</button>}<button className="button button-secondary" onClick={onClose}>Cancel</button><button className="button button-primary" disabled={saving} onClick={save}>{saving ? 'Saving…' : 'Save changes'}</button></div>
    </div>
  </section></div>;
}

export function AddGameModal({ columns, initialColumnId, onClose, onAdded }: { columns: Column[]; initialColumnId?: number; onClose: () => void; onAdded: () => Promise<void> }) {
  const [query, setQuery] = useState('');
  const [id, setId] = useState('');
  const [columnId, setColumnId] = useState(initialColumnId ?? columns.find(c => c.name.toLowerCase() === 'wishlist')?.id ?? columns[0]?.id ?? 0);
  const [results, setResults] = useState<GameSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEscape(onClose);
  async function search() {
    if (!query.trim()) return;
    setBusy(true); setError('');
    try { setResults((await api.searchIGDB(query.trim())).results); }
    catch (e) { setError(e instanceof Error ? e.message : 'IGDB search failed'); }
    finally { setBusy(false); }
  }
  async function add(igdbId: number) {
    setBusy(true); setError('');
    try { const result = await api.addGame(igdbId, columnId); if (result.is_dlc) setError('This is DLC/expansion content; it is stored under its main game and does not create a board card.'); else await onAdded(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not add game'); }
    finally { setBusy(false); }
  }
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}><section className="modal add-modal" role="dialog" aria-modal="true" aria-label="Add a game">
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">IGDB CATALOG</div><h2>Add a game</h2><p className="modal-intro">Search by title or enter an IGDB ID. Only IGDB-verified games appear on the board.</p>
    <form className="search-form" onSubmit={e => { e.preventDefault(); void search(); }}><div className="search-box"><Search size={17} /><input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="Search game titles…" /></div><button className="button button-primary" disabled={busy || !query.trim()}>{busy ? 'Searching…' : 'Search'}</button></form>
    <div className="id-add-row"><span>Or add by IGDB ID</span><input inputMode="numeric" value={id} onChange={e => setId(e.target.value)} placeholder="IGDB ID" /><button className="button button-secondary" disabled={busy || !/^\d+$/.test(id)} onClick={() => void add(Number(id))}>Add ID</button></div>
    <label className="field-label column-select-label">Put new game in<select value={columnId} onChange={e => setColumnId(Number(e.target.value))}>{columns.map(column => <option key={column.id} value={column.id}>{column.name}</option>)}</select></label>
    {error && <div className="notice notice-error">{error}</div>}
    <div className="igdb-results">{results.map(game => <button className="igdb-result" key={game.igdb_id} onClick={() => void add(game.igdb_id)} disabled={busy}><Cover game={game} small /><span className="result-name">{game.name}<small>IGDB #{game.igdb_id}</small></span>{game.aggregated_rating != null && <span className="rating-chip">IGDB {Math.round(game.aggregated_rating)}/100</span>}<Plus size={17} /></button>)}{!results.length && query && !busy && <p className="muted">No results yet. Search IGDB to choose a verified game.</p>}</div>
    <div className="modal-actions"><button className="button button-secondary" onClick={onClose}>Close</button></div>
  </section></div>;
}
