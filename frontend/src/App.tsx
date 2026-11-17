import { useCallback, useEffect, useMemo, useState } from 'react';
import { BrowserRouter, Link, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { DndContext, DragEndEvent, PointerSensor, useSensor, useSensors } from '@dnd-kit/core';
import { useSortable } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { Check, ChevronRight, Clock3, Columns3, Cable, ShieldCheck, Gamepad2, GripVertical, Layers, LoaderCircle, Plus, RefreshCw, Repeat2, Search, Settings2, Star, X } from 'lucide-react';
import { api, Board, Card, Column, GameSummary, IntegrationStatuses, SyncRun, UnmatchedSteamItem } from './api';
import { ProfileGate, useProfile } from './profiles';
import './style.css';
import './cards.css';
import { BoardColumnView, ColumnNameEditor } from './BoardColumn';

function Cover({ game, small = false }: { game: GameSummary; small?: boolean }) {
  const src = game.cover_url?.replace(/t_thumb/, 't_cover_big');
  return src ? <img className={small ? 'cover cover-small' : 'cover'} src={src} alt="" loading="lazy" /> : <div className={small ? 'cover cover-small cover-placeholder' : 'cover cover-placeholder'}><Gamepad2 /></div>;
}

function SortableCard({ card, onOpen }: { card: Card; onOpen: () => void }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: `card-${card.id}` });
  const style = { transform: CSS.Transform.toString(transform), transition, opacity: isDragging ? 0.35 : 1 };
  const hours = card.stores.reduce((sum, item) => sum + (item.playtime_forever ?? 0), 0) / 60;
  return <article ref={setNodeRef} style={style} className={`game-card ${isDragging ? 'is-dragging' : ''}`} onClick={onOpen}>
    <div className="card-art"><Cover game={card.game} /></div>
    <button className="drag-handle" aria-label={`Drag ${card.game.name}`} {...attributes} {...listeners} onClick={event => event.stopPropagation()}><GripVertical size={16} /></button>
    <div className="card-content">
      <div className="card-eyebrow">
        <span>{card.stores.length > 0 ? 'Steam' : 'Library'}</span>
        {card.game.release_date && <><span aria-hidden="true">·</span><span>{card.game.release_date.slice(0, 4)}</span></>}
      </div>
      <h3 className="card-heading"><button className="card-open" title={card.game.name} onClick={event => { event.stopPropagation(); onOpen(); }}>{card.game.name}</button></h3>
      <div className="card-footer">
        <span className={`card-playtime ${hours === 0 ? 'is-unplayed' : ''}`}><Clock3 size={12} aria-hidden="true" />{hours > 0 ? `${hours.toFixed(hours < 10 ? 1 : 0)}h played` : card.stores.length > 0 ? 'Not played' : 'No playtime'}</span>
        {card.user_rating != null && <span className="card-rating" aria-label={`Your rating: ${card.user_rating} out of 5`}><Star size={12} fill="currentColor" aria-hidden="true" />{card.user_rating}/5</span>}
      </div>
      {card.dlc.length > 0 && <details className="card-expansions" onClick={event => event.stopPropagation()}>
        <summary><Layers size={12} aria-hidden="true" /><span>{card.dlc.length} DLC / expansions</span><ChevronRight size={13} className="expansion-chevron" aria-hidden="true" /></summary>
        <ul>{card.dlc.map(item => <li key={item.igdb_id}>{item.name}</li>)}</ul>
      </details>}
    </div>
  </article>;
}

function BoardPage() {
  const [board, setBoard] = useState<Board | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [detail, setDetail] = useState<Card | null>(null);
  const [adding, setAdding] = useState(false);
  const [addingColumnId, setAddingColumnId] = useState<number | undefined>();
  const [creatingColumn, setCreatingColumn] = useState(false);
  const [filter, setFilter] = useState('');
  const [busy, setBusy] = useState(false);
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }));
  const refresh = useCallback(async () => {
    try { setBoard(await api.board()); setError(''); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not load board'); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  const allCards = useMemo(() => board?.columns.flatMap(column => column.cards) ?? [], [board]);
  const totalGames = allCards.length;
  const visible = (cards: Card[]) => cards.filter(card => card.game.name.toLowerCase().includes(filter.toLowerCase().trim()));

  async function onDragEnd(event: DragEndEvent) {
    const activeId = String(event.active.id);
    const overId = event.over ? String(event.over.id) : '';
    if (!activeId.startsWith('card-') || !overId || !board) return;
    if (overId === activeId) return;
    const cardId = Number(activeId.slice(5));
    const card = allCards.find(item => item.id === cardId);
    if (!card) return;
    let targetColumn: Column | undefined;
    let beforeCardId: number | null = null;
    if (overId.startsWith('column-')) targetColumn = board.columns.find(item => item.id === Number(overId.slice(7)));
    if (overId.startsWith('card-')) {
      const overCard = allCards.find(item => item.id === Number(overId.slice(5)));
      if (!overCard) return;
      targetColumn = board.columns.find(col => col.cards.some(c => c.id === overCard.id));
      beforeCardId = overCard.id === card.id ? null : overCard.id;
    }
    if (!targetColumn) return;
    setBusy(true);
    try { await api.moveCard(card.id, targetColumn.id, beforeCardId); await refresh(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not move game'); }
    finally { setBusy(false); }
  }

  async function addColumn(name: string) {
    await api.createColumn(name);
    await refresh();
    setCreatingColumn(false);
  }
  async function renameColumn(column: Column, name: string) {
    if (name === column.name) return;
    await api.renameColumn(column.id, name);
    await refresh();
  }
  function openAddGame(columnId?: number) {
    setAddingColumnId(columnId);
    setAdding(true);
  }
  async function deleteColumn(column: Column) {
    if (column.cards.length) { setError('Move the cards out of this column before deleting it.'); return; }
    if (!window.confirm(`Delete “${column.name}”?`)) return;
    try { await api.deleteColumn(column.id); await refresh(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not delete column'); }
  }
  async function moveColumn(column: Column, direction: -1 | 1) {
    if (!board) return;
    const sorted = [...board.columns].sort((a, b) => a.position - b.position);
    const index = sorted.findIndex(item => item.id === column.id);
    const target = index + direction;
    if (target < 0 || target >= sorted.length) return;
    [sorted[index], sorted[target]] = [sorted[target], sorted[index]];
    try { await api.reorderColumns(sorted.map(item => item.id)); await refresh(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not reorder columns'); }
  }

  if (loading) return <div className="page-loading"><LoaderCircle className="spin" /> Loading your board…</div>;
  return <main className="page board-page">
    <div className="page-title-row">
      <div><div className="eyebrow">MAKE TIME FOR GREAT GAMES</div><h1>Your library<span className="total-count">{totalGames} {totalGames === 1 ? 'title' : 'titles'}</span></h1><p className="subheading">A little less backlog. A little more play.</p></div>
      <div className="page-actions"><button className="button button-primary" onClick={() => openAddGame()}><Plus size={17} /> Add game</button></div>
    </div>
    <div className="board-toolbar">
      <div className="board-view"><Columns3 size={16} /><span>Board view</span><span className="toolbar-divider" /><span className="toolbar-hint">Drag to make it yours</span></div>
      <label className="search-box"><Search size={16} /><input aria-label="Find a game" value={filter} onChange={e => setFilter(e.target.value)} placeholder="Find a game…" />{filter && <button type="button" className="search-clear" aria-label="Clear search" onClick={() => setFilter('')}><X size={14} /></button>}</label>
    </div>
    {filter.trim() && <p className="filter-summary" role="status" aria-label="Search results">{visible(allCards).length} matching {visible(allCards).length === 1 ? 'game' : 'games'} · <button onClick={() => setFilter('')}>Clear filter</button></p>}
    {error && <div className="notice notice-error"><span>{error}</span><button onClick={() => setError('')}><X size={16} /></button></div>}
    {busy && <div className="syncing-line"><LoaderCircle className="spin" size={15} /> Saving board order…</div>}
    <DndContext sensors={sensors} onDragEnd={onDragEnd}>
      <div className="board-scroller"><div className="board-columns">
        {board?.columns.map((column, index) => <BoardColumnView key={column.id} column={column} cards={visible(column.cards)} filtering={!!filter.trim()} canMoveLeft={index > 0} canMoveRight={index < board.columns.length - 1} onOpen={setDetail} onRename={renameColumn} onDelete={deleteColumn} onMoveColumn={moveColumn} onAdd={() => openAddGame(column.id)} renderCard={(card, onOpen) => <SortableCard key={card.id} card={card} onOpen={onOpen} />} />)}
        <div className="new-column-slot">{creatingColumn ? <ColumnNameEditor onSave={addColumn} onCancel={() => setCreatingColumn(false)} /> : <button className="add-column" onClick={() => setCreatingColumn(true)}><span><Plus size={18} /></span><strong>Add column</strong><small>Make room for another chapter</small></button>}</div>
      </div></div>
    </DndContext>
    {totalGames === 0 && <div className="welcome-empty"><div className="welcome-icon"><Gamepad2 /></div><h2>Your board is ready</h2><p>Search IGDB to add a game, or connect Steam in the Sync tab to match your library.</p><button className="button button-primary" onClick={() => openAddGame()}><Plus size={16} /> Add your first game</button></div>}
    {detail && <GameDetail card={detail} onClose={() => setDetail(null)} onSaved={refresh} />}
    {adding && <AddGameModal initialColumnId={addingColumnId} columns={board?.columns ?? []} onClose={() => setAdding(false)} onAdded={async () => { setAdding(false); await refresh(); }} />}
  </main>;
}

function GameDetail({ card, onClose, onSaved }: { card: Card; onClose: () => void; onSaved: () => Promise<void> }) {
  const [notes, setNotes] = useState(card.notes ?? '');
  const [rating, setRating] = useState(card.user_rating == null ? '' : String(card.user_rating));
  const [finishDate, setFinishDate] = useState(card.finish_date ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  async function save() {
    setSaving(true); setError('');
    try { await api.updateCard(card.id, { notes, user_rating: rating === '' ? null : Number(rating), finish_date: finishDate || null }); await onSaved(); onClose(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Save failed'); }
    finally { setSaving(false); }
  }
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}><section className="modal detail-modal">
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button>
    <div className="detail-header"><Cover game={card.game} /><div><div className="eyebrow">IGDB #{card.igdb_id}</div><h2>{card.game.name}</h2>{card.game.release_date && <p>{card.game.release_date}</p>}</div></div>
    {card.stores.length > 0 && <div className="detail-section"><h3>Stores</h3>{card.stores.map(item => <p key={item.app_id}>Steam · {item.title}{item.playtime_forever != null ? ` · ${(item.playtime_forever / 60).toFixed(1)} hours` : ''}</p>)}</div>}
    {card.dlc.length > 0 && <div className="detail-section"><h3>DLC / expansions</h3><ul className="detail-dlc">{card.dlc.map(item => <li key={item.igdb_id}>{item.name}</li>)}</ul></div>}
    <div className="field-label"><span>Your rating · 1–5 stars</span><div className="rating-control" role="group" aria-label="Your rating from 1 to 5 stars">{[1, 2, 3, 4, 5].map(value => <button key={value} type="button" className={`rating-star ${Number(rating) >= value ? 'selected' : ''}`} aria-label={`${value} out of 5 stars`} aria-pressed={Number(rating) === value} onClick={() => setRating(String(value))}><Star size={22} fill={Number(rating) >= value ? 'currentColor' : 'none'} /></button>)}{rating && <button type="button" className="rating-clear" onClick={() => setRating('')}>Clear</button>}</div></div>
    <label className="field-label">Finish date<input type="date" value={finishDate} onChange={e => setFinishDate(e.target.value)} /></label>
    <label className="field-label">Notes<textarea rows={4} value={notes} onChange={e => setNotes(e.target.value)} placeholder="Your notes…" /></label>
    {error && <div className="notice notice-error">{error}</div>}
    <div className="modal-actions"><button className="button button-secondary" onClick={onClose}>Cancel</button><button className="button button-primary" disabled={saving} onClick={save}>{saving ? 'Saving…' : 'Save changes'}</button></div>
  </section></div>;
}

function AddGameModal({ columns, initialColumnId, onClose, onAdded }: { columns: Column[]; initialColumnId?: number; onClose: () => void; onAdded: () => Promise<void> }) {
  const [query, setQuery] = useState('');
  const [id, setId] = useState('');
  const [columnId, setColumnId] = useState(initialColumnId ?? columns.find(c => c.name.toLowerCase() === 'wishlist')?.id ?? columns[0]?.id ?? 0);
  const [results, setResults] = useState<GameSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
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
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}><section className="modal add-modal">
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">IGDB CATALOG</div><h2>Add a game</h2><p className="modal-intro">Search by title or enter an IGDB ID. Only IGDB-verified games appear on the board.</p>
    <form className="search-form" onSubmit={e => { e.preventDefault(); void search(); }}><div className="search-box"><Search size={17} /><input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="Search game titles…" /></div><button className="button button-primary" disabled={busy || !query.trim()}>{busy ? 'Searching…' : 'Search'}</button></form>
    <div className="id-add-row"><span>Or add by IGDB ID</span><input inputMode="numeric" value={id} onChange={e => setId(e.target.value)} placeholder="IGDB ID" /><button className="button button-secondary" disabled={busy || !/^\d+$/.test(id)} onClick={() => void add(Number(id))}>Add ID</button></div>
    <label className="field-label column-select-label">Put new game in<select value={columnId} onChange={e => setColumnId(Number(e.target.value))}>{columns.map(column => <option key={column.id} value={column.id}>{column.name}</option>)}</select></label>
    {error && <div className="notice notice-error">{error}</div>}
    <div className="igdb-results">{results.map(game => <button className="igdb-result" key={game.igdb_id} onClick={() => void add(game.igdb_id)} disabled={busy}><Cover game={game} small /><span className="result-name">{game.name}<small>IGDB #{game.igdb_id}</small></span>{game.aggregated_rating != null && <span className="rating-chip">IGDB {Math.round(game.aggregated_rating)}/100</span>}<Plus size={17} /></button>)}{!results.length && query && !busy && <p className="muted">No results yet. Search IGDB to choose a verified game.</p>}</div>
    <div className="modal-actions"><button className="button button-secondary" onClick={onClose}>Close</button></div>
  </section></div>;
}

type IntegrationName = 'steam' | 'igdb';
function SyncPage() {
  const [statuses, setStatuses] = useState<IntegrationStatuses | null>(null);
  const [runs, setRuns] = useState<SyncRun[]>([]);
  const [unmatched, setUnmatched] = useState<UnmatchedSteamItem[]>([]);
  const [allItemsCount, setAllItemsCount] = useState(0);
  const [modal, setModal] = useState<IntegrationName | null>(null);
  const [activeRun, setActiveRun] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [syncBusy, setSyncBusy] = useState(false);
  const reload = useCallback(async () => {
    try {
      const [status, history, queue, sourceItems] = await Promise.all([api.integrations(), api.syncRuns(), api.unmatched(), api.steamItems()]);
      setStatuses(status); setRuns(history.runs); setUnmatched(queue.items); setAllItemsCount(sourceItems.items.length);
      // Pick a sync that is still running (e.g. after a page reload) back up so its result is reported.
      const inFlight = history.runs.find(run => run.status === 'queued' || run.status === 'running');
      if (inFlight) { setActiveRun(current => current ?? inFlight.id); setSyncBusy(true); }
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not load sync status'); }
  }, []);
  useEffect(() => { void reload(); }, [reload]);
  useEffect(() => {
    if (activeRun == null) return;
    let stopped = false;
    const poll = async () => {
      try {
        const run = await api.syncRun(activeRun);
        if (stopped) return;
        if (run.status === 'completed' || run.status === 'failed') {
          setSyncBusy(false); setActiveRun(null); setNotice(run.status === 'completed' ? 'Steam sync completed.' : 'Steam sync failed. See details below.'); await reload();
        }
      } catch { /* transient poll error; retry */ }
    };
    const timer = window.setInterval(() => void poll(), 1800);
    void poll();
    return () => { stopped = true; window.clearInterval(timer); };
  }, [activeRun, reload]);
  async function startSync() {
    setSyncBusy(true); setError(''); setNotice('');
    try { const run = await api.startSteamSync(); setActiveRun(run.id); }
    catch (e) { setSyncBusy(false); setError(e instanceof Error ? e.message : 'Could not start sync'); }
  }
  return <main className="page sync-page">
    <div className="page-title-row"><div><div className="eyebrow">EVERYTHING IN ONE PLACE</div><h1>Connections</h1><p className="subheading">Bring your games together. Sync on your terms.</p></div><span className="privacy-note"><ShieldCheck size={16} /> Credentials are encrypted on the server</span></div>
    {error && <div className="notice notice-error"><span>{error}</span><button onClick={() => setError('')}><X size={16} /></button></div>}
    {notice && <div className="notice notice-success"><Check size={17} />{notice}<button onClick={() => setNotice('')}><X size={16} /></button></div>}
    <div className="sync-overview" aria-label="Sync overview">
      <div><span>Steam entries</span><strong>{statuses ? allItemsCount : '—'}</strong><small>Stored in your library</small></div>
      <div><span>Needs a match</span><strong>{statuses ? unmatched.length : '—'}</strong><small>Ready for your review</small></div>
      <div><span>Recent syncs</span><strong>{statuses ? runs.length : '—'}</strong><small>Recorded sync attempts</small></div>
    </div>
    <div className="section-title"><div><h2>Your integrations</h2><p>A game catalog and your stores, connected.</p></div></div>
    <section className="integration-grid">
      <IntegrationCard title="IGDB" description="Canonical game catalog, title search, and metadata." connected={!!statuses?.igdb.configured} onConfigure={() => setModal('igdb')} />
      <IntegrationCard title="Steam" description="Owned games, playtime, and last-played data." connected={!!statuses?.steam.configured} hint={statuses?.steam.steam_id_hint ?? undefined} onConfigure={() => setModal('steam')} />
    </section>
    <section className="sync-action-panel"><div><h2>Steam library</h2><p>{allItemsCount ? `${allItemsCount} source entries saved locally` : 'No Steam library has been synced yet.'} Syncing updates stored data and matches games to IGDB.</p></div><button className="button button-primary" onClick={() => void startSync()} disabled={syncBusy || !statuses?.steam.configured || !statuses?.igdb.configured}>{syncBusy ? <><LoaderCircle className="spin" size={16} /> Syncing…</> : <><RefreshCw size={16} /> Sync Steam now</>}</button></section>
    {(!statuses?.steam.configured || !statuses?.igdb.configured) && <div className="notice notice-info">Configure both IGDB and Steam before starting a sync.</div>}
    <section className="sync-section"><div className="section-title"><div><h2>Unmatched titles</h2><p>Choose an IGDB game for each title. A successful match adds it to the board.</p></div><span className="count-badge">{unmatched.length}</span></div>
      {unmatched.length ? <div className="unmatched-list">{unmatched.map(item => <UnmatchedRow key={item.app_id} item={item} onMatched={reload} />)}</div> : <div className="empty-state"><Check size={20} /><span>No unmatched main games or DLC.</span></div>}
    </section>
    <section className="sync-section"><div className="section-title"><div><h2>Recent syncs</h2><p>Previous Steam sync results.</p></div></div>
      {runs.length ? <div className="run-list">{runs.map(run => <SyncRunRow key={run.id} run={run} />)}</div> : <div className="empty-state">No syncs yet.</div>}
    </section>
    {modal && <IntegrationModal name={modal} onClose={() => setModal(null)} onSaved={async msg => { setModal(null); setNotice(msg); await reload(); }} />}
  </main>;
}

function IntegrationCard({ title, description, connected, hint, onConfigure }: { title: string; description: string; connected: boolean; hint?: string; onConfigure: () => void }) {
  return <article className="integration-card"><div className={`integration-logo ${title.toLowerCase()}`}>{title === 'Steam' ? 'S' : 'IG'}</div><div className="integration-body"><div className="integration-heading"><h2>{title}</h2><span className={`connection-state ${connected ? 'is-connected' : ''}`}><i />{connected ? 'Connected' : 'Not connected'}</span></div><p>{description}</p>{hint && <small>SteamID {hint}</small>}</div><button className="button button-secondary" onClick={onConfigure}><Settings2 size={15} /> Configure</button></article>;
}

function IntegrationModal({ name, onClose, onSaved }: { name: IntegrationName; onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [steamId, setSteamId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [configured, setConfigured] = useState(false);
  const [sharedKey, setSharedKey] = useState(false);
  useEffect(() => { api.integrations().then(s => { setConfigured(s[name].configured); setSharedKey(!!s.steam.shared_key); }).catch(() => undefined); }, [name]);
  async function saveAndTest() {
    setBusy(true); setError(''); setMessage('');
    try {
      let successMessage: string;
      if (name === 'igdb') {
        if ((!clientId.trim() || !clientSecret) && !configured) throw new Error('Enter both Twitch Client ID and Client Secret.');
        if (clientId.trim() || clientSecret) await api.saveIGDB(clientId.trim() || undefined, clientSecret || undefined);
        const result = await api.testIGDB();
        successMessage = `Connected to IGDB${result.sample_result_count ? ' · search succeeded' : ''}.`;
      } else {
        if (!configured && !/^\d{17}$/.test(steamId.trim())) throw new Error('Enter your 17-digit SteamID64.');
        if (!configured && !sharedKey && !apiKey.trim()) throw new Error('Enter your Steam API key and 17-digit SteamID64.');
        if (apiKey.trim() || steamId.trim()) await api.saveSteam(apiKey.trim() || undefined, steamId.trim() || undefined);
        const result = await api.testSteam();
        successMessage = `Connected as ${result.persona_name}.`;
      }
      setMessage(successMessage);
      await onSaved(successMessage);
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not save or test the connection'); }
    finally { setBusy(false); }
  }
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}><section className="modal credentials-modal">
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">INTEGRATION SETUP</div><h2>Connect {name === 'igdb' ? 'IGDB' : 'Steam'}</h2>
    <p className="modal-intro">Credentials are encrypted in the server database and never sent back to the browser. They are used only by the backend.</p>
    {name === 'igdb' ? <><label className="field-label">Twitch Client ID<input autoComplete="off" value={clientId} onChange={e => setClientId(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : ''} /></label><label className="field-label">Twitch Client Secret<input type="password" autoComplete="new-password" value={clientSecret} onChange={e => setClientSecret(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : ''} /></label><p className="help-text">IGDB credentials are created in the Twitch developer console.</p></> : <><label className="field-label">SteamID64<input autoComplete="off" inputMode="numeric" value={steamId} onChange={e => setSteamId(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : '17-digit SteamID64'} /></label><label className="field-label">Steam Web API key{sharedKey ? ' (optional)' : ''}<input type="password" autoComplete="new-password" value={apiKey} onChange={e => setApiKey(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : sharedKey ? 'This server already provides one' : ''} /></label><p className="help-text">Your Steam game details must be visible to the Steam Web API.</p></>}
    {error && <div className="notice notice-error">{error}</div>}{message && <div className="notice notice-success">{message}</div>}
    <div className="modal-actions"><button className="button button-secondary" onClick={onClose}>Cancel</button><button className="button button-primary" disabled={busy} onClick={() => void saveAndTest()}>{busy ? 'Saving & testing…' : 'Save & test connection'}</button></div>
  </section></div>;
}

function UnmatchedRow({ item, onMatched }: { item: UnmatchedSteamItem; onMatched: () => Promise<void> }) {
  const [query, setQuery] = useState(item.title);
  const [results, setResults] = useState<GameSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function search() {
    setBusy(true); setError('');
    try { setResults((await api.searchIGDB(query.trim())).results); }
    catch (e) { setError(e instanceof Error ? e.message : 'IGDB search failed'); }
    finally { setBusy(false); }
  }
  async function choose(game: GameSummary) {
    setBusy(true); setError('');
    try { await api.matchSteam(item.app_id, game.igdb_id); await onMatched(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not save match'); }
    finally { setBusy(false); }
  }
  async function markOther() {
    setBusy(true); setError('');
    try { await api.classifySteam(item.app_id, 'other'); await onMatched(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not classify item'); }
    finally { setBusy(false); }
  }
  return <article className="unmatched-item"><div className="unmatched-title"><div><strong>{item.title}</strong><small>Steam App {item.app_id}{item.playtime_forever ? ` · ${(item.playtime_forever / 60).toFixed(1)}h` : ''}</small></div><span className="pill">{item.app_type}</span></div><form className="unmatched-search" onSubmit={e => { e.preventDefault(); void search(); }}><input value={query} onChange={e => setQuery(e.target.value)} aria-label={`Search IGDB for ${item.title}`} /><button className="button button-secondary" disabled={busy || !query.trim()}><Search size={15} /> Find match</button><button type="button" className="button button-secondary" disabled={busy} onClick={() => void markOther()}>Not a game / hide</button></form>{error && <p className="inline-error">{error}</p>}{results.length > 0 && <div className="match-results">{results.map(game => <button key={game.igdb_id} className="match-result" disabled={busy} onClick={() => void choose(game)}><Cover game={game} small /><span>{game.name}<small>IGDB #{game.igdb_id}</small></span><Check size={15} /></button>)}</div>}</article>;
}

function SyncRunRow({ run }: { run: SyncRun }) {
  const summary = run.summary ?? {};
  return <div className="run-row"><div className={`run-status status-${run.status}`}><span />{run.status}</div><div className="run-description"><strong>Steam sync #{run.id}</strong><small>{new Date(run.started_at).toLocaleString()}</small>{run.error_message && <small className="inline-error">{run.error_message}</small>}{run.status === 'completed' && <small>{summary.steam_items ?? 0} entries · {summary.already_matched ?? 0} already linked · {summary.matched_by_app_id ?? 0} ID matches · {summary.matched_by_title ?? 0} title matches · {summary.unmatched ?? 0} unmatched · {summary.removed ?? 0} removed</small>}</div></div>;
}

function Navigation() {
  const location = useLocation().pathname;
  const { profile, switchProfile } = useProfile();
  return <>
    <header className="app-header">
      <Link to="/" className="brand"><span className="brand-mark"><Gamepad2 size={22} /></span><span>gamestack<span className="brand-caption">A home for your games</span></span></Link>
      <div className="nav-label">WORKSPACE</div>
      <nav aria-label="Main navigation">
        <Link className={location === '/' ? 'active' : ''} aria-current={location === '/' ? 'page' : undefined} to="/"><Columns3 size={18} />Board</Link>
        <Link className={location.startsWith('/sync') ? 'active' : ''} aria-current={location.startsWith('/sync') ? 'page' : undefined} to="/sync"><Cable size={18} />Sync</Link>
      </nav>
      <div className="sidebar-bottom"><div className="sidebar-note"><Gamepad2 size={22} /><p>More playing.<br /><strong>Less keeping track.</strong></p></div><button className="local-badge profile-switch" onClick={switchProfile} title="Switch profile" aria-label={`Playing as ${profile.name}. Switch profile`}><span /> <b className="badge-name">{profile.name}</b><Repeat2 size={14} /></button></div>
    </header>
    <div className="workspace-bar"><div><span>Workspace</span><ChevronRight size={14} /><strong>{location.startsWith('/sync') ? 'Connections' : location.startsWith('/games/') ? 'Game details' : 'Game board'}</strong></div><span className="workspace-private"><ShieldCheck size={14} /> {profile.name}’s board</span></div>
  </>;
}

function NotFound() { return <div className="page-loading"><h1>Page not found</h1><Link to="/">Back to board</Link></div>; }

export default function App() {
  return <ProfileGate><Workspace /></ProfileGate>;
}

function Workspace() {
  return <BrowserRouter><Navigation /><Routes><Route path="/" element={<BoardPage />} /><Route path="/sync" element={<SyncPage />} /><Route path="/games/:id" element={<DetailRoute />} /><Route path="*" element={<NotFound />} /></Routes><footer className="app-footer">Gamestack · your private game library</footer></BrowserRouter>;
}

function DetailRoute() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState('');
  useEffect(() => { if (id) api.gameDetail(Number(id)).then(setData).catch(e => setError(e.message)); }, [id]);
  if (error) return <main className="page"><div className="notice notice-error">{error}</div></main>;
  if (!data) return <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>;
  const card = data.card ? { ...data.card, id: data.card.id, game: data.game, stores: data.stores, dlc: data.dlc, position: 0 } as Card : null;
  return <main className="page"><button className="button button-secondary" onClick={() => navigate(-1)}>← Back</button><h1>{data.game.name}</h1>{card ? <GameDetail card={card} onClose={() => navigate(-1)} onSaved={async () => { setData(await api.gameDetail(Number(id))); }} /> : <p>This game has no board card.</p>}</main>;
}
