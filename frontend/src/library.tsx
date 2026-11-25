import { MouseEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { DndContext, DragEndEvent, DragOverlay, DragStartEvent, MouseSensor, TouchSensor, useDroppable, useSensor, useSensors } from '@dnd-kit/core';
import { CheckSquare, ChevronDown, Dices, Gamepad2, LoaderCircle, MoveRight, Plus, Search, Settings2, Trash2, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { api, ApiError, Board, BulkPrevious, Card, Column } from './api';
import { Entry, FILTERS, FilterKey, gogReconnectNotice, joinList, pickCandidates, reconnectNotice, recentlyPlayed, remember, remembered, sortEntries, SORTS, SortKey } from './cards';
import { errorText, STORE_NAME } from './format';
import { AddGameModal, GameDetail } from './game';
import { PickModal } from './library/PickModal';
import { GridSkeleton, RecentStrip } from './library/RecentStrip';
import { StatusManager } from './library/StatusManager';
import { Tile } from './library/Tile';
import './library.css';

const ALL = 'all';
const PAGE_SIZE = 60;
// The server accepts at most 500 cards per bulk move.
const BULK_BATCH = 500;
const SYNC_POLL_MS = 4000;

function StatusTab({ id, label, count, active, onSelect }: { id: string; label: string; count: number; active: boolean; onSelect: () => void }) {
  const { setNodeRef, isOver } = useDroppable({ id: `tab-${id}`, disabled: id === ALL });
  return <button ref={setNodeRef} role="tab" aria-selected={active} className={`tab ${active ? 'on' : ''} ${isOver ? 'drop' : ''}`} onClick={onSelect}>{label}<b>{count}</b></button>;
}


export default function LibraryPage() {
  const [board, setBoard] = useState<Board | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [tab, setTab] = useState<string>(() => remembered('tab') ?? ALL);
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<SortKey>(() => (SORTS.some(item => item.key === remembered('sort')) ? remembered('sort') as SortKey : 'manual'));
  const [filters, setFilters] = useState<Set<FilterKey>>(new Set());
  const [compact, setCompact] = useState(() => remembered('density') === 'compact');
  const [shown, setShown] = useState(PAGE_SIZE);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  const [managing, setManaging] = useState(false);
  const [menuFor, setMenuFor] = useState<number | null>(null);
  const [picking, setPicking] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkMenu, setBulkMenu] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);
  const anchorRef = useRef<number | null>(null);
  const [toast, setToast] = useState<{ message: string; undo?: () => void } | null>(null);
  const boardRef = useRef<Board | null>(null);
  boardRef.current = board;
  const searchRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState<Entry | null>(null);
  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 8 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 6 } }),
  );

  const refresh = useCallback(async () => {
    try { setBoard(await api.board()); setError(''); }
    catch (e) { setError(errorText(e, 'Could not load your library')); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  // Opening the app can start a background store sync (the server does it once a day) and the board says which
  // stores are syncing, including ones that very request queued. While any is, show it and keep reloading:
  // the reload that reports none left already carries the new playtime and games.
  const syncingStores = board?.syncing ?? [];
  const isSyncing = syncingStores.length > 0;
  useEffect(() => {
    if (!isSyncing) return;
    const timer = window.setInterval(() => void refresh(), SYNC_POLL_MS);
    return () => window.clearInterval(timer);
  }, [isSyncing, refresh]);
  const syncing = syncingStores.map(store => STORE_NAME[store] ?? store);

  // A PlayStation sign-in that is about to expire (or already has) is worth a nudge; the notice is optional.
  const [psnNotice, setPsnNotice] = useState<string | null>(null);
  const [gogNotice, setGogNotice] = useState<string | null>(null);
  useEffect(() => {
    let stopped = false;
    api.integrations().then(status => { if (!stopped) { setPsnNotice(reconnectNotice(status?.psn)); setGogNotice(gogReconnectNotice(status?.gog)); } }).catch(() => undefined);
    return () => { stopped = true; };
  }, []);

  // "/" jumps to the search box, as on most sites, unless you are already typing somewhere.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target;
      if (target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))) return;
      if (document.querySelector('.modal-backdrop')) return;
      event.preventDefault();
      searchRef.current?.focus();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 6000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  useEffect(() => {
    if (menuFor == null) return;
    const close = (event: Event) => {
      if (event.target instanceof Element && event.target.closest('.tile-menu, .tile-move')) return;
      setMenuFor(null);
    };
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') setMenuFor(null); };
    document.addEventListener('pointerdown', close);
    document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('pointerdown', close); document.removeEventListener('keydown', escape); };
  }, [menuFor]);

  const columns = useMemo(() => [...(board?.columns ?? [])].sort((a, b) => a.position - b.position), [board]);
  const entries = useMemo(() => columns.flatMap(column => column.cards.map(card => ({ card, column }))), [columns]);
  const needle = query.trim().toLowerCase();
  const filtering = needle !== '' || filters.size > 0;
  const matches = useCallback((entry: Entry) =>
    (!needle || entry.card.game.name.toLowerCase().includes(needle)) && [...filters].every(key => FILTERS.find(item => item.key === key)!.test(entry.card)),
  [needle, filters]);
  const filtered = useMemo(() => entries.filter(matches), [entries, matches]);
  const counts = useMemo(() => {
    const result = new Map<string, number>([[ALL, filtered.length]]);
    for (const column of columns) result.set(String(column.id), 0);
    for (const entry of filtered) result.set(String(entry.column.id), (result.get(String(entry.column.id)) ?? 0) + 1);
    return result;
  }, [filtered, columns]);

  const activeTab = tab === ALL || columns.some(column => String(column.id) === tab) ? tab : ALL;
  const activeColumn = columns.find(column => String(column.id) === activeTab);
  const list = useMemo(() => sortEntries(activeTab === ALL ? filtered : filtered.filter(entry => String(entry.column.id) === activeTab), sort), [filtered, activeTab, sort]);
  const visible = list.slice(0, shown);
  const selectedCount = entries.reduce((n, entry) => n + (selected.has(entry.card.id) ? 1 : 0), 0);
  const pick = useMemo(() => pickCandidates(columns), [columns]);
  const recent = useMemo(() => recentlyPlayed(entries), [entries]);
  const detail = detailId == null ? null : entries.find(entry => entry.card.id === detailId)?.card ?? null;

  const selectTab = (id: string) => { setTab(id); remember('tab', id); setShown(PAGE_SIZE); setMenuFor(null); };
  const toggleFilter = (key: FilterKey) => { setFilters(current => { const next = new Set(current); if (!next.delete(key)) next.add(key); return next; }); setShown(PAGE_SIZE); };

  // Moves a card to the end of `target`, or before `before`. The board is always read from the ref and
  // updated functionally, so a move that finishes later (or an Undo from a toast) never works on a stale copy.
  async function moveCard(card: Card, target: Column, { undo = false, before = null }: { undo?: boolean; before?: number | null } = {}) {
    setMenuFor(null);
    const current = boardRef.current;
    if (!current) return;
    const origin = current.columns.find(column => column.cards.some(item => item.id === card.id));
    // The card that followed it, so Undo can put it back in the same place.
    const following = origin ? origin.cards[origin.cards.findIndex(item => item.id === card.id) + 1]?.id ?? null : null;
    // Show the move straight away; the server answer replaces it.
    setBoard(latest => latest && { ...latest, columns: latest.columns.map(column => {
      const rest = column.cards.filter(item => item.id !== card.id);
      if (column.id !== target.id) return { ...column, cards: rest };
      const at = before == null ? -1 : rest.findIndex(item => item.id === before);
      return { ...column, cards: at < 0 ? [...rest, card] : [...rest.slice(0, at), card, ...rest.slice(at)] };
    }) });
    try {
      await api.moveCard(card.id, target.id, before); await refresh();
      if (origin && origin.id !== target.id && !undo) setToast({ message: `Moved ${card.game.name} to ${target.name}`, undo: () => {
        setToast(null);
        const column = boardRef.current?.columns.find(item => item.id === origin.id);
        const stillThere = following != null && column?.cards.some(item => item.id === following);
        void moveCard(card, origin, { undo: true, before: stillThere ? following : null });
      } });
    }
    catch (e) { await refresh(); setError(errorText(e, 'Could not move game')); }
  }
  // Removes games from the library after a confirmation. Undo adds each one back to its old status (the
  // server restores rating, notes and finish date) and places it before the game that followed it.
  async function removeCards(cards: Card[], beforeRemove?: () => Promise<void>) {
    const current = boardRef.current;
    if (!current || bulkBusy || cards.length === 0) return;
    const label = cards.length === 1 ? `“${cards[0].game.name}”` : `${cards.length} games`;
    if (!window.confirm(`Remove ${label} from your library? Store syncs will not add ${cards.length === 1 ? 'it' : 'them'} back. Ratings, notes and finish dates are kept if you add ${cards.length === 1 ? 'it' : 'them'} again.`)) return;
    const gone = new Set(cards.map(item => item.id));
    const info = current.columns.flatMap(column => column.cards.map((item, index) => ({ card: item, columnId: column.id, index, followingIgdb: column.cards[index + 1]?.game.igdb_id ?? null })))
      .filter(item => gone.has(item.card.id));
    setMenuFor(null); setBulkBusy(true); setError('');
    const ids = info.map(item => item.card.id);
    let removed = 0;
    try {
      if (beforeRemove) await beforeRemove(); // unsaved edits in the dialog go to the server first, so they are kept
      for (let start = 0; start < ids.length; start += BULK_BATCH) {
        const batch = ids.slice(start, start + BULK_BATCH);
        if (batch.length === 1) await api.deleteCard(batch[0]); else await api.deleteCards(batch);
        removed += batch.length;
      }
    } catch (e) {
      setError(errorText(e, 'Could not remove games'));
    }
    const done = info.slice(0, removed);
    await refresh();
    setBulkBusy(false);
    if (done.length === 0) return;
    setDetailId(null); endSelecting();
    setToast({ message: done.length === 1 ? `Removed ${done[0].card.game.name} from your library` : `Removed ${done.length} games from your library`, undo: () => { setToast(null); void undoRemove(done); } });
  }
  async function undoRemove(items: { card: Card; columnId: number; index: number; followingIgdb: number | null }[]) {
    const restored = new Map<number, number>(); // igdb_id -> card id of games added back in this undo
    let failed = 0, reason = '';
    for (const item of [...items].sort((a, b) => b.index - a.index)) {
      let columnId: number | null = item.columnId;
      try {
        let result;
        try { result = await api.addGame(item.card.igdb_id, item.columnId); }
        catch (e) {
          // The old status was deleted meanwhile (400): add the game to the default place instead.
          if (!(e instanceof ApiError) || e.status !== 400) throw e;
          columnId = null;
          result = await api.addGame(item.card.igdb_id);
        }
        if (result.card_id == null) continue;
        restored.set(item.card.igdb_id, result.card_id);
        if (columnId == null) continue;
        const column = boardRef.current?.columns.find(c => c.id === columnId);
        const before = item.followingIgdb == null ? null : restored.get(item.followingIgdb) ?? column?.cards.find(c => c.game.igdb_id === item.followingIgdb)?.id ?? null;
        if (before != null) await api.moveCard(result.card_id, columnId, before).catch(() => undefined); // restored, just not in its old place
      } catch (e) { failed++; reason ||= errorText(e, 'Could not undo the removal'); }
    }
    await refresh();
    if (failed > 0) setError(`${failed} of ${items.length} ${items.length === 1 ? 'game' : 'games'} could not be added back: ${reason}`);
  }
  function endSelecting() { setSelecting(false); setSelected(new Set()); setBulkMenu(false); anchorRef.current = null; }
  // A click on a cover: opens the game, or (in select mode, or with Cmd/Ctrl held) toggles it; Shift extends from the last one.
  function clickTile(entry: Entry, event: MouseEvent) {
    const id = entry.card.id;
    const extend = event.shiftKey && anchorRef.current != null;
    if (!selecting && !extend && !event.metaKey && !event.ctrlKey) { setDetailId(id); return; }
    setSelecting(true); setMenuFor(null);
    if (extend) {
      const ids = visible.map(item => item.card.id);
      const from = ids.indexOf(anchorRef.current!), to = ids.indexOf(id);
      if (from >= 0 && to >= 0) {
        const range = ids.slice(Math.min(from, to), Math.max(from, to) + 1);
        setSelected(current => new Set([...current, ...range]));
        return;
      }
    }
    setSelected(current => { const next = new Set(current); if (!next.delete(id)) next.add(id); return next; });
    anchorRef.current = id;
  }
  // Moves the selected cards (in library order), at most BULK_BATCH per request; Undo puts each back where it was.
  async function moveSelected(target: Column) {
    const current = boardRef.current;
    if (!current || bulkBusy) return;
    const chosen = entries.filter(entry => selected.has(entry.card.id) && entry.column.id !== target.id);
    setBulkMenu(false);
    if (chosen.length === 0) { setError(`The selected games are already in ${target.name}.`); return; }
    const ids = chosen.map(entry => entry.card.id);
    const batches: BulkPrevious[][] = [];
    setBulkBusy(true); setError('');
    try {
      for (let start = 0; start < ids.length; start += BULK_BATCH) {
        const result = await api.moveCards(ids.slice(start, start + BULK_BATCH), target.id);
        batches.push(result.previous);
      }
      await refresh();
      endSelecting();
      setToast({ message: `Moved ${chosen.length} ${chosen.length === 1 ? 'game' : 'games'} to ${target.name}`, undo: () => { setToast(null); void undoBulk(batches); } });
    } catch (e) {
      await refresh();
      const done = batches.reduce((sum, batch) => sum + batch.length, 0);
      const message = errorText(e, 'Could not move games');
      setError(done > 0 ? `${message} (${done} of ${ids.length} games were moved)` : message);
      if (done > 0) setToast({ message: `Moved ${done} of ${ids.length} games to ${target.name}`, undo: () => { setToast(null); void undoBulk(batches); } });
    }
    finally { setBulkBusy(false); }
  }
  // Undo, newest batch first. Within a batch, highest old position first, so the card that followed it
  // (`before_card_id`) is already back if it moved too; if it is no longer in that status, use the end.
  async function undoBulk(batches: BulkPrevious[][]) {
    const restored = new Set<number>();
    try {
      for (const batch of [...batches].reverse()) {
        for (const item of [...batch].sort((a, b) => b.position - a.position)) {
          const column = boardRef.current?.columns.find(c => c.id === item.column_id);
          const before = item.before_card_id;
          const there = before != null && (restored.has(before) || column?.cards.some(c => c.id === before));
          await api.moveCard(item.card_id, item.column_id, there ? before : null);
          restored.add(item.card_id);
        }
      }
    } catch (e) { setError(errorText(e, 'Could not undo the move')); }
    await refresh();
  }
  useEffect(() => {
    if (!selecting) return;
    // With the "Move to…" menu open, Escape closes only the menu; a second one leaves select mode.
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || document.querySelector('.modal-backdrop')) return;
      if (bulkMenu) setBulkMenu(false); else endSelecting();
    };
    document.addEventListener('keydown', escape);
    return () => document.removeEventListener('keydown', escape);
  }, [selecting, bulkMenu]);
  function onDragStart(event: DragStartEvent) {
    setMenuFor(null);
    setDragging(entries.find(entry => `card-${entry.card.id}` === String(event.active.id)) ?? null);
  }
  function onDragEnd(event: DragEndEvent) {
    setDragging(null);
    const over = event.over ? String(event.over.id) : '';
    if (!over.startsWith('tab-')) return;
    const entry = entries.find(item => `card-${item.card.id}` === String(event.active.id));
    const target = columns.find(column => `tab-${column.id}` === over);
    if (entry && target && target.id !== entry.column.id) void moveCard(entry.card, target);
  }

  if (loading) return <main className="page library-page" aria-busy="true"><div className="library-head"><div><h1>Library</h1><p className="subheading" role="status">Loading your library…</p></div></div><GridSkeleton /></main>;
  const total = entries.length;
  const showRecent = activeTab === ALL && !filtering && !compact;
  const left = list.length - visible.length;
  const heading = activeColumn?.name ?? 'All games';
  return <main className="page library-page">
    <div className="library-head">
      <div><h1>Library</h1><p className="subheading">{total === 0 ? 'Nothing here yet' : `${total} ${total === 1 ? 'game' : 'games'} across ${columns.length} statuses`}{syncing.length > 0 && <span className="sync-pill" role="status"><LoaderCircle className="spin" size={13} aria-hidden="true" />Updating from {joinList(syncing)}…</span>}</p></div>
      <div className="page-actions">{pick.cards.length > 0 && <button className="button button-secondary" onClick={() => setPicking(true)} title="Pick a game to play next"><Dices size={16} /> Pick for me</button>}<button className="button button-primary" onClick={() => setAdding(true)}><Plus size={16} /> Add game</button></div>
    </div>

    <DndContext sensors={sensors} onDragStart={onDragStart} onDragEnd={onDragEnd} onDragCancel={() => setDragging(null)}>
      <div className="tabs-row">
        <div className="tabs" role="tablist" aria-label="Status">
          <StatusTab id={ALL} label="All" count={counts.get(ALL) ?? 0} active={activeTab === ALL} onSelect={() => selectTab(ALL)} />
          {columns.map(column => <StatusTab key={column.id} id={String(column.id)} label={column.name} count={counts.get(String(column.id)) ?? 0} active={activeTab === String(column.id)} onSelect={() => selectTab(String(column.id))} />)}
        </div>
        <button className="icon-button" onClick={() => setManaging(true)} aria-label="Manage statuses" title="Manage statuses"><Settings2 size={16} /></button>
      </div>

      <div className="toolbar">
        <label className="search-box"><Search size={16} aria-hidden="true" /><input ref={searchRef} aria-label="Find a game" aria-keyshortcuts="/" value={query} onChange={event => { setQuery(event.target.value); setShown(PAGE_SIZE); }} placeholder={`Search ${activeColumn ? activeColumn.name.toLowerCase() : 'your library'}…  ( / )`} />{query && <button type="button" className="search-clear" aria-label="Clear search" onClick={() => setQuery('')}><X size={14} /></button>}</label>
        <label className="select-wrap"><span className="sr-only">Sort by</span><select aria-label="Sort by" value={sort} onChange={event => { setSort(event.target.value as SortKey); remember('sort', event.target.value); }}>{SORTS.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}</select><ChevronDown size={14} aria-hidden="true" /></label>
        <button className={`button button-secondary select-toggle ${selecting ? 'on' : ''}`} aria-pressed={selecting} onClick={() => selecting ? endSelecting() : setSelecting(true)} title="Select several games to move together (or Shift/Cmd-click covers)"><CheckSquare size={15} aria-hidden="true" /> Select</button>
        <div className="segmented" role="group" aria-label="Cover size">
          <button aria-pressed={!compact} onClick={() => { setCompact(false); remember('density', 'comfortable'); }}>Large</button>
          <button aria-pressed={compact} onClick={() => { setCompact(true); remember('density', 'compact'); }}>Compact</button>
        </div>
      </div>
      <div className="chips" role="group" aria-label="Filters">
        {FILTERS.map(item => <button key={item.key} className={`chip ${filters.has(item.key) ? 'on' : ''}`} aria-pressed={filters.has(item.key)} onClick={() => toggleFilter(item.key)}>{item.label}</button>)}
        {filtering && <button className="chip-clear" onClick={() => { setQuery(''); setFilters(new Set()); }}>Clear</button>}
        <span className="result-count" role="status" aria-label="Results">{list.length === 0 ? '' : `Showing ${visible.length} of ${list.length}`}</span>
      </div>

      {psnNotice && <div className="notice notice-warning" role="status"><span>{psnNotice} <Link to="/sync">Reconnect</Link></span><button onClick={() => setPsnNotice(null)} aria-label="Dismiss reconnect notice"><X size={16} /></button></div>}
      {gogNotice && <div className="notice notice-warning" role="status"><span>{gogNotice} <Link to="/sync">Reconnect</Link></span><button onClick={() => setGogNotice(null)} aria-label="Dismiss GOG reconnect notice"><X size={16} /></button></div>}
      {error && <div className="notice notice-error"><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss"><X size={16} /></button></div>}

      {showRecent && <RecentStrip entries={recent} onOpen={card => setDetailId(card.id)} />}
      <div className={`tile-grid ${compact ? 'is-compact' : ''}`} aria-label={heading}>
        {visible.map(entry => <Tile key={entry.card.id} entry={entry} columns={columns} showStatus={activeTab === ALL} compact={compact}
          menuOpen={menuFor === entry.card.id} selecting={selecting} selected={selected.has(entry.card.id)} onOpen={event => clickTile(entry, event)} onToggleMenu={() => setMenuFor(menuFor === entry.card.id ? null : entry.card.id)} onMove={column => void moveCard(entry.card, column)} />)}
      </div>
      <DragOverlay dropAnimation={null}>{dragging && <div className="tile-ghost">{dragging.card.game.name}</div>}</DragOverlay>
    </DndContext>

    {list.length === 0 && (filtering
      ? <div className="library-empty"><Search size={22} /><h2>No games match</h2><p>Try another title, or clear the search and filters.</p><button className="button button-secondary" onClick={() => { setQuery(''); setFilters(new Set()); }}>Clear search and filters</button></div>
      : <div className="library-empty"><Gamepad2 size={24} /><h2>{total === 0 ? 'Your library is ready' : `Nothing in ${heading} yet`}</h2><p>{total === 0 ? 'Search IGDB to add a game, or connect Steam in the Sync tab to bring in your library.' : 'Add a game here, or use Move on any cover to put it in this status.'}</p><button className="button button-primary" onClick={() => setAdding(true)}><Plus size={16} /> Add a game</button></div>)}
    {left > 0 && <div className="load-more"><button className="button button-secondary" onClick={() => setShown(count => count + PAGE_SIZE)}>Show {Math.min(left, PAGE_SIZE)} more</button></div>}

    {picking && pick.cards.length > 0 && <PickModal candidates={pick.cards} source={pick.source} onClose={() => setPicking(false)} onOpen={card => { setPicking(false); setDetailId(card.id); }} />}
    {(toast || selecting) && <div className="float-stack">
      {toast && <div className="toast" role="status"><span>{toast.message}</span>{toast.undo && <button onClick={toast.undo}>Undo</button>}<button className="toast-close" aria-label="Dismiss" onClick={() => setToast(null)}><X size={14} /></button></div>}
      {selecting && <div className="select-bar" role="region" aria-label="Selection">
        <strong>{selectedCount} selected</strong>
        <div className="select-actions">
          <div className="select-move">
            <button className="button button-primary" aria-haspopup="menu" aria-expanded={bulkMenu} disabled={selectedCount === 0 || bulkBusy} onClick={() => setBulkMenu(open => !open)}>{bulkBusy ? <LoaderCircle className="spin" size={15} aria-hidden="true" /> : <MoveRight size={15} aria-hidden="true" />} Move to…</button>
            {bulkMenu && <div className="select-menu" role="menu" aria-label="Move selected games to">
              {columns.map(target => <button key={target.id} role="menuitem" onClick={() => void moveSelected(target)}>{target.name}</button>)}
            </div>}
          </div>
          <button className="button button-secondary" disabled={selectedCount === 0 || bulkBusy} onClick={() => void removeCards(entries.filter(entry => selected.has(entry.card.id)).map(entry => entry.card))}><Trash2 size={15} aria-hidden="true" /> Remove from library</button>
          <button className="button button-secondary" disabled={selectedCount === 0} onClick={() => { setSelected(new Set()); anchorRef.current = null; setBulkMenu(false); }}>Clear</button>
          <button className="button button-secondary" onClick={endSelecting}>Done</button>
        </div>
      </div>}
    </div>}
    {detail && <GameDetail card={detail} status={entries.find(entry => entry.card.id === detail.id)?.column.name} onClose={() => setDetailId(null)} onSaved={refresh} onRemove={saveEdits => void removeCards([detail], saveEdits)} />}
    {adding && <AddGameModal initialColumnId={activeColumn?.id} columns={columns} onClose={() => setAdding(false)} onAdded={async () => { setAdding(false); await refresh(); }} />}
    {managing && <StatusManager columns={columns} onClose={() => setManaging(false)} onChanged={refresh} onError={setError} />}
  </main>;
}
