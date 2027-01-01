import { ReactNode, useEffect, useState } from 'react';
import { Check, Eye, EyeOff, Gamepad2, Plus, Search, Star, Target, Trash2, Trophy, X } from 'lucide-react';
import { AchievementsSection } from './achievements';
import { api, Card, CardTarget, Column, GameSummary, MatchRef, SteamPrice, SteamSource } from './api';
import { PlaytimeHistory } from './activity';
import { timeToBeatText } from './timetobeat';
import { coverUrl, shortDay, livePrice } from './format';
import { useAction } from './hooks';
import { hoursPlayed, PLAYTIME_UNKNOWN, playtimeUnknown, showsPlay, UP_NEXT_LIMIT } from './cards';
import { queueUpNext } from './moves';
import { TARGET_LABEL } from './completion';
import { Modal } from './modal';
import { Notice } from './ui';

export function Cover({ game, small = false }: { game: GameSummary; small?: boolean }) {
  const src = coverUrl(game.cover_url);
  return src ? <img className={small ? 'cover cover-small' : 'cover'} src={src} alt="" loading="lazy" /> : <div 
    className={small ? 'cover cover-small cover-placeholder' : 'cover cover-placeholder'}><Gamepad2 /></div>;
}

function StoreLine({ item, gameName }: { item: SteamSource; gameName: string }) {
  const minutes = item.playtime_forever ?? 0;
  const psn = item.platform === 'PlayStation';
  const gog = item.platform === 'GOG';
  const lastPlayed = (item.platform === 'Nintendo' || item.platform === 'Xbox') && item.last_played_at ? `last played ${new Date(item.last_played_at).toLocaleDateString()}` : '';
  const facts = [psn && item.platforms?.length ? item.platforms.join(', ') : '', minutes > 0 ? `${(minutes / 60).toFixed(1)} h played` : item.playtime_forever === 0 || item.playtime_forever == null ? (showsPlay(item) ? PLAYTIME_UNKNOWN : item.playtime_forever === 0 ? 'Not played yet' : '') : '', lastPlayed].filter(Boolean);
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

type PickerTools = { busy: boolean; run: (task: () => Promise<void>, fallback: string) => Promise<void>; choose: (ref: MatchRef) => Promise<void> };

export function MatchPicker({ initialQuery, label, onChoose, actions, beforeResults }: {
  initialQuery: string; label: string; onChoose: (ref: MatchRef) => Promise<void>; actions?: (tools: PickerTools) => ReactNode; beforeResults?: (tools: PickerTools) => ReactNode;
}) {
  const [query, setQuery] = useState(initialQuery);
  const [ref, setRef] = useState('');
  const [results, setResults] = useState<GameSummary[]>([]);
  const { busy, error, run } = useAction();
  const search = () => run(async () => setResults((await api.searchIGDB(query.trim())).results), 'IGDB search failed');
  const choose = (next: MatchRef) => run(() => onChoose(next), 'Could not save match');
  const tools: PickerTools = { busy, run, choose };
  return <>
    <form className="unmatched-search" onSubmit={e => { e.preventDefault(); void search(); }}>
      <input value={query} onChange={e => setQuery(e.target.value)} aria-label={`Search IGDB for ${label}`} />
      <button className="button button-secondary" disabled={busy || !query.trim()}><Search size={15} /> Find match</button>{actions?.(tools)}</form>
    <form className="unmatched-search" onSubmit={e => { e.preventDefault(); void choose({ igdb_ref: ref.trim() }); }}>
      <input value={ref} onChange={e => setRef(e.target.value)} aria-label={`IGDB ID or link for ${label}`} placeholder="IGDB ID or igdb.com game link" />
      <button className="button button-secondary" disabled={busy || !ref.trim()}>Use ID or link</button></form>
    {error && <p className="inline-error">{error}</p>}{beforeResults?.(tools)}
    {results.length > 0 && <div className="match-results">
      {results.map(game => <button key={game.igdb_id} className="match-result" disabled={busy} onClick={() => void choose({ igdb_id: game.igdb_id })}>
        <Cover game={game} small /><span>{game.name}<small>IGDB #{game.igdb_id}</small></span><Check size={15} /></button>)}</div>}
  </>;
}

const editableFields = (card: Card) => ({ notes: card.notes ?? '', user_rating: card.user_rating ?? null, finish_date: card.finish_date || null, target: card.target ?? null, target_price_cents: card.target_price_cents ?? null });

const toCents = (text: string) => {
  const cents = Math.round(Number(text) * 100);
  return cents > 0 ? cents : null;
};

const priceText = (price: SteamPrice) => [price.final, price.original && `was ${price.original}`, price.ends_at && `ends ${shortDay(price.ends_at)}`].filter(Boolean).join(', ');

export function GameDetail({ card, status, onClose, onSaved, onMatched, onRemove }: { card: Card; status?: string; onClose: () => void; onSaved: () => Promise<void>; onMatched?: (igdbId: number) => void; onRemove?: (saveEdits: () => Promise<void>) => void }) {
  const [opened] = useState(() => editableFields(card));
  const [notes, setNotes] = useState(card.notes ?? '');
  const [rating, setRating] = useState(card.user_rating == null ? '' : String(card.user_rating));
  const [finishDate, setFinishDate] = useState(card.finish_date ?? '');
  const [target, setTarget] = useState<CardTarget | null>(card.target ?? null);
  const [targetPrice, setTargetPrice] = useState(card.target_price_cents == null ? '' : (card.target_price_cents / 100).toFixed(2));
  const { busy: saving, error, run } = useAction();
  const price = card.price && livePrice(card.price);
  const { busy: hiding, error: hideError, run: runHide } = useAction();
  const { busy: queuing, error: upNextError, run: runUpNext } = useAction();
  const [changing, setChanging] = useState(false);
  const [upNextCount, setUpNextCount] = useState(0);
  useEffect(() => { api.upNext().then(({ cards }) => setUpNextCount(cards.length)).catch(() => undefined); }, [card.id, card.up_next_position]);
  const queueFull = card.up_next_position == null && upNextCount >= UP_NEXT_LIMIT;
  const toggleHidden = () => runHide(async () => { await api.hideCard(card.id, !card.hidden); await onSaved(); }, card.hidden ? 'Could not unhide the game' : 'Could not hide the game');
  const toggleUpNext = () => runUpNext(async () => {
    await queueUpNext(card.id, card.up_next_position == null);
    await onSaved();
  }, 'Could not update Up Next');
  async function saveEdits() {
    const fields: ReturnType<typeof editableFields> = { notes, user_rating: rating === '' ? null : Number(rating), finish_date: finishDate || null, target, target_price_cents: toCents(targetPrice) };
    const changed = Object.entries(fields).filter(([key, value]) => value !== opened[key as keyof typeof opened]);
    if (changed.length) await api.updateCard(card.id, Object.fromEntries(changed));
  }
  const save = () => run(async () => { await saveEdits(); await onSaved(); onClose(); }, 'Save failed');
  const hours = hoursPlayed(card);
  const beat = timeToBeatText(card.game);
  const facts = [
    card.game.release_date?.slice(0, 4),
    hours != null && hours > 0 ? `${hours < 10 ? hours.toFixed(1) : Math.round(hours)} h played` : playtimeUnknown(card) ? PLAYTIME_UNKNOWN : hours === 0 ? 'Not played yet' : '',
    card.game.aggregated_rating != null ? `IGDB ${Math.round(card.game.aggregated_rating)}/100` : '',
  ].filter(Boolean);
  const stores = [...new Set(card.stores.map(item => item.platform))];
  return <Modal label={card.game.name} className="detail-modal" onClose={onClose}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button>
    <div className="detail-header">
      <Cover game={card.game} />
      <div className="detail-hero-main">
        <div className="detail-chips">{status && <span className="status-chip">{status}</span>}{stores.map(name => <span className="pill" key={name}>{name}</span>)}
          <span className="pill" title="IGDB ID">IGDB #{card.igdb_id}</span></div>
        <h2>{card.game.name}</h2>
        {card.hidden && <p className="hidden-note" role="status"><EyeOff size={14} aria-hidden="true" /><span>Hidden: left out of your lists, stats and Home.</span>
          <button type="button" className="button button-secondary" disabled={hiding} onClick={() => void toggleHidden()}><Eye size={14} aria-hidden="true" /> Unhide</button></p>}
        {facts.length > 0 && <p className="detail-facts">{facts.join(' · ')}</p>}
        {beat && <p className="detail-facts detail-beat">Time to beat: {beat}</p>}
        <div className="rating-control" role="group" aria-label="Your rating from 1 to 5 stars">
          {[1, 2, 3, 4, 5].map(value => <button key={value} type="button" className={`rating-star ${Number(rating) >= value ? 'selected' : ''}`} aria-label={`${value} out of 5 stars`} aria-pressed={Number(rating) === value} onClick={() => setRating(String(value))}>
            <Star size={20} fill={Number(rating) >= value ? 'currentColor' : 'none'} /></button>)}{rating && <button type="button" className="rating-clear" onClick={() => setRating('')}>Clear</button>}</div>
        <div className="target-control" role="group" aria-label="Your target for this game">
          <span className="target-label"><Target size={14} aria-hidden="true" />Target</span>
          {([[null, 'None'], ...Object.entries(TARGET_LABEL)] as [CardTarget | null, string][]).map(([value, label]) =>
            <button key={label} type="button" aria-pressed={target === value} className={`target-option ${target === value ? 'selected' : ''}`} onClick={() => setTarget(value)}>{label}</button>)}
          {target === 'endless' && <p className="target-hint">No ending: kept out of backlog figures</p>}</div>
      </div>
    </div>
    <div className="detail-fields">
      <label className="field-label">Finish date<span className="date-row"><input type="date" value={finishDate} onChange={e => setFinishDate(e.target.value)} />{finishDate && <button type="button" className="rating-clear" onClick={() => setFinishDate('')}>Clear</button>}</span></label>
      <label className="field-label">Notes<textarea rows={3} value={notes} onChange={e => setNotes(e.target.value)} placeholder="Your notes…" /></label>
    </div>
    {price && <div className="detail-section"><h3>Steam price</h3>
      <p className="price-line">{priceText(price)}</p>
      {price.lowest_seen && <p>Lowest price seen</p>}
      <p><a href={price.url} target="_blank" rel="noreferrer">Open in Steam</a></p>
      <label className="field-label target-price">Target price<input type="number" inputMode="decimal" min="0" step="0.01" placeholder="No target price" aria-describedby="target-price-hint" value={targetPrice} onChange={e => setTargetPrice(e.target.value)} /></label>
      <p id="target-price-hint" className="target-hint">With a target price, a sale counts only at or below it.</p></div>}
    {card.stores.length > 0 && <div className="detail-section"><h3>Stores</h3>
      {card.stores.map(item => <StoreLine key={`${item.platform}:${item.app_id}`} item={item} gameName={card.game.name} />)}</div>}
    {changing && <div className="detail-section"><h3>Change match</h3>
      <p className="muted">Choose the right IGDB game. Your stores, status, rating and notes move to it.</p>
      <MatchPicker initialQuery={card.game.name} label={card.game.name}
        onChoose={async ref => {
          await saveEdits();
          const { game } = await api.changeMatch(card.igdb_id, ref);
          if (onMatched) onMatched(game.igdb_id); else { await onSaved(); onClose(); }
        }} /></div>}
    <PlaytimeHistory igdbId={card.igdb_id} />
    <AchievementsSection igdbId={card.igdb_id} />
    {card.dlc.length > 0 && <div className="detail-section"><h3>DLC / expansions</h3><ul className="detail-dlc">{card.dlc.map(item => <li key={item.igdb_id}>{item.name}</li>)}</ul></div>}
    <div className="detail-actions">
      {!card.hidden && <button className="button button-secondary" disabled={queuing || queueFull} onClick={() => void toggleUpNext()}>
        {queueFull ? `Up Next is full (${UP_NEXT_LIMIT} games)` : card.up_next_position == null ? 'Add to Up Next' : 'Remove from Up Next'}</button>}
      {!card.hidden && <button className="button button-secondary" disabled={hiding} onClick={() => void toggleHidden()} title="Leave this game out of your lists and stats">
        <EyeOff size={14} aria-hidden="true" /> Hide</button>}
      <button className="button button-secondary" aria-expanded={changing} onClick={() => setChanging(open => !open)}>Wrong game? Change match</button>
      {onRemove && <button className="button button-secondary remove-button" onClick={() => onRemove(saveEdits)}>
        <Trash2 size={14} aria-hidden="true" /> Remove from library</button>}
    </div>
    <div className="detail-footer">
      {(error || hideError || upNextError) && <Notice kind="error">{error || hideError || upNextError}</Notice>}
      <div className="modal-actions"><button className="button button-secondary" onClick={onClose}>Cancel</button>
        <button className="button button-primary" disabled={saving} onClick={save}>{saving ? 'Saving…' : 'Save changes'}</button></div>
    </div>
  </Modal>;
}

export function AddGameModal({ columns, initialColumnId, onClose, onAdded }: { columns: Column[]; initialColumnId?: number; onClose: () => void; onAdded: () => Promise<void> }) {
  const [query, setQuery] = useState('');
  const [id, setId] = useState('');
  const [columnId, setColumnId] = useState(initialColumnId ?? columns.find(c => c.name.toLowerCase() === 'wishlist')?.id ?? columns[0]?.id ?? 0);
  const [results, setResults] = useState<GameSummary[]>([]);
  const { busy, error, setError, run } = useAction();
  const search = () => query.trim() ? run(async () => setResults((await api.searchIGDB(query.trim())).results), 'IGDB search failed') : undefined;
  const add = (igdbId: number) => run(async () => {
    const result = await api.addGame(igdbId, columnId);
    if (result.is_dlc) setError('This is DLC/expansion content; it is stored under its main game and does not create a board card.'); else await onAdded();
  }, 'Could not add game');
  return <Modal label="Add a game" className="add-modal" onClose={onClose}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">IGDB CATALOG</div><h2>Add a game</h2>
      <p className="modal-intro">Search by title or enter an IGDB ID. Only IGDB-verified games appear on the board.</p>
    <form className="search-form" onSubmit={e => { e.preventDefault(); void search(); }}><div className="search-box"><Search size={17} />
      <input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="Search game titles…" /></div>
      <button className="button button-primary" disabled={busy || !query.trim()}>{busy ? 'Searching…' : 'Search'}</button></form>
    <div className="id-add-row"><span>Or add by IGDB ID</span><input inputMode="numeric" value={id} onChange={e => setId(e.target.value)} placeholder="IGDB ID" />
      <button className="button button-secondary" disabled={busy || !/^\d+$/.test(id)} onClick={() => void add(Number(id))}>Add ID</button></div>
    <label className="field-label column-select-label">Put new game in<select value={columnId} onChange={e => setColumnId(Number(e.target.value))}>
      {columns.map(column => <option key={column.id} value={column.id}>{column.name}</option>)}</select></label>
    {error && <Notice kind="error">{error}</Notice>}
    <div className="igdb-results">{results.map(game => <button className="igdb-result" key={game.igdb_id} onClick={() => void add(game.igdb_id)} disabled={busy}>
      <Cover game={game} small /><span className="result-name">{game.name}<small>IGDB #{game.igdb_id}</small></span>
      {game.aggregated_rating != null && <span className="rating-chip">IGDB {Math.round(game.aggregated_rating)}/100</span>}<Plus size={17} />
      </button>)}{!results.length && query && !busy && <p className="muted">No results yet. Search IGDB to choose a verified game.</p>}</div>
    <div className="modal-actions"><button className="button button-secondary" onClick={onClose}>Close</button></div>
  </Modal>;
}
