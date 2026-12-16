import { MouseEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { DndContext, DragEndEvent, DragOverlay, DragStartEvent, MouseSensor, TouchSensor, useDroppable, useSensor, useSensors } from '@dnd-kit/core';
import { CheckSquare, ChevronDown, Dices, Eye, EyeOff, Gamepad2, LoaderCircle, MoveRight, Plus, Search, Settings2, Trash2, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { api, ApiError, Board, BulkPrevious, Card, Column } from './api';
import { DEFAULT_SORT, Entry, FILTERS, FilterKey, gogReconnectNotice, isWishlist, joinList, pickCandidates, reconnectNotice, remember, remembered, sortEntries, SORTS, SortKey } from './cards';
import { useAuth } from './auth';
import { errorText, STORE_NAME, userKey } from './format';
import { useLoad } from './hooks';
import { useSyncActivity } from './syncactivity';
import { BULK_BATCH, chunks, putBack, restorePlaces } from './moves';
import { AddGameModal, GameDetail } from './game';
import { PickModal } from './library/PickModal';
import { GridSkeleton } from './library/GridSkeleton';
import { StatusManager } from './library/StatusManager';
import { Tile } from './library/Tile';
import { Notice } from './ui';
import './library.css';

const ALL = 'all';
const HIDDEN = 'hidden'; // the tab of hidden games; no status has this id (they are numbers)
const PAGE_SIZE = 60;
const SYNC_POLL_MS = 4000;

function StatusTab({ id, label, count, active, onSelect }: { id: string; label: string; count: number; active: boolean; onSelect: () => void }) {
  const { setNodeRef, isOver } = useDroppable({ id: `tab-${id}`, disabled: id === ALL || id === HIDDEN });
  return <button ref={setNodeRef} role="tab" aria-selected={active} className={`tab ${active ? 'on' : ''} ${isOver ? 'drop' : ''}`} onClick={onSelect}>{label}<b>{count}</b></button>;
}


export default function LibraryPage() {
  const userId = useAuth().session?.user?.id;
  const [board, setBoard] = useState<Board | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [tab, setTab] = useState<string>(() => remembered(userKey('tab', userId)) ?? ALL);
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<SortKey>(() => (SORTS.some(item => item.key === remembered('sort')) ? remembered('sort') as SortKey : DEFAULT_SORT));
  const [filters, setFilters] = useState<Set<FilterKey>>(new Set());
  const [compact, setCompact] = useState(() => remembered('density') === 'compact');
  const [showWishlist, setShowWishlist] = useState(() => remembered(userKey('wishlist', userId)) !== 'hidden');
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
  const searchRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState<Entry | null>(null);
  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 8 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 6 } }),
  );

  const latestRefresh = useRef(0); // an answer that is no longer the newest request would put a moved card back
  const refresh = useCallback(async () => {
    const request = ++latestRefresh.current;
    try {
      const answer = await api.board();
      if (request === latestRefresh.current) { setBoard(answer); setError(''); }
    }
    catch (e) { if (request === latestRefresh.current) setError(errorText(e, 'Could not load your library')); }
    finally { if (request === latestRefresh.current) setLoading(false); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  // Opening the app can start a background store sync (the server does it once a day) and the board says which
  // stores are syncing, including ones that very request queued. While any is, show it and keep reloading:
  // the reload that reports none left already carries the new playtime and games.
  const syncingStores = board?.syncing ?? [];
  const isSyncing = syncingStores.length > 0;
  const { check: checkSyncs } = useSyncActivity();
  useEffect(() => { if (isSyncing) checkSyncs(); }, [isSyncing, checkSyncs]); // so the top bar shows a sync the server just started
  useEffect(() => {
    if (!isSyncing) return;
    const timer = window.setInterval(() => void refresh(), SYNC_POLL_MS);
    return () => window.clearInterval(timer);
  }, [isSyncing, refresh]);
  const syncing = syncingStores.map(store => STORE_NAME[store] ?? store);

  // A PlayStation or GOG sign-in that is about to expire (or already has) is worth a nudge; the notices are optional.
  const { data: integrations } = useLoad(() => api.integrations(), [], '');
  const [dismissed, setDismissed] = useState<string[]>([]);
  const reconnects = [
    { key: 'psn', text: reconnectNotice(integrations?.psn), label: 'Dismiss reconnect notice' },
    { key: 'gog', text: gogReconnectNotice(integrations?.gog), label: 'Dismiss GOG reconnect notice' },
  ].filter(item => item.text && !dismissed.includes(item.key));

  // Keyboard: "/" jumps to the search box, as on most sites, unless you are already typing somewhere. Escape closes the
  // innermost thing first: a cover's Move menu, then the bulk "Move to…" menu, then select mode. Dialogs handle their own.
  const modalOpen = detailId != null || adding || managing || picking;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (modalOpen) return;
      if (event.key === 'Escape') {
        if (menuFor != null) setMenuFor(null);
        else if (bulkMenu) setBulkMenu(false);
        else if (selecting) endSelecting();
        return;
      }
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target;
      if (target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))) return;
      event.preventDefault();
      searchRef.current?.focus();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [modalOpen, menuFor, bulkMenu, selecting]);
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
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, [menuFor]);

  const columns = useMemo(() => [...(board?.columns ?? [])].sort((a, b) => a.position - b.position), [board]);
  const entries = useMemo(() => columns.flatMap(column => column.cards.map(card => ({ card, column }))), [columns]);
  // Hidden games come apart from the columns (so nothing above counts them); each keeps its status.
  const hiddenEntries = useMemo(() => (board?.hidden ?? []).flatMap(card => {
    const column = columns.find(item => item.id === card.column_id);
    return column ? [{ card: { ...card, hidden: true }, column }] : [];
  }), [board, columns]);
  const everyEntry = useMemo(() => [...entries, ...hiddenEntries], [entries, hiddenEntries]);
  const needle = query.trim().toLowerCase();
  const filtering = needle !== '' || filters.size > 0;
  const matches = useCallback((entry: Entry) =>
    (!needle || entry.card.game.name.toLowerCase().includes(needle)) && [...filters].every(key => FILTERS.find(item => item.key === key)!.test(entry.card)),
  [needle, filters]);
  const filtered = useMemo(() => entries.filter(matches), [entries, matches]);
  const filteredHidden = useMemo(() => hiddenEntries.filter(matches), [hiddenEntries, matches]);
  const hasWishlist = columns.some(column => isWishlist(column.name));
  // The All tab (and its count) leaves the Wishlist status out while the switch is off.
  const allList = useMemo(() => showWishlist ? filtered : filtered.filter(entry => !isWishlist(entry.column.name)), [filtered, showWishlist]);
  const counts = useMemo(() => {
    const result = new Map<string, number>([[ALL, allList.length]]);
    for (const column of columns) result.set(String(column.id), 0);
    for (const entry of filtered) result.set(String(entry.column.id), (result.get(String(entry.column.id)) ?? 0) + 1);
    return result;
  }, [filtered, allList, columns]);

  // The Hidden tab exists while any game is hidden.
  const activeTab = tab === ALL || (tab === HIDDEN && hiddenEntries.length > 0) || columns.some(column => String(column.id) === tab) ? tab : ALL;
  const inHidden = activeTab === HIDDEN;
  const activeColumn = columns.find(column => String(column.id) === activeTab);
  const list = useMemo(() => sortEntries(inHidden ? filteredHidden : activeTab === ALL ? allList : filtered.filter(entry => String(entry.column.id) === activeTab), sort), [filtered, filteredHidden, allList, activeTab, inHidden, sort]);
  const visible = list.slice(0, shown);
  const selectedCount = everyEntry.reduce((n, entry) => n + (selected.has(entry.card.id) ? 1 : 0), 0);
  const pick = useMemo(() => pickCandidates(columns), [columns]);
  const detail = detailId == null ? null : everyEntry.find(entry => entry.card.id === detailId)?.card ?? null;

  const selectTab = (id: string) => { setTab(id); remember(userKey('tab', userId), id); setShown(PAGE_SIZE); setMenuFor(null); };
  const toggleFilter = (key: FilterKey) => { setFilters(current => { const next = new Set(current); if (!next.delete(key)) next.add(key); return next; }); setShown(PAGE_SIZE); };

  // Moves a card to the end of `target`. Undo puts it back where it was, before the card that followed it.
  async function moveCard(card: Card, target: Column) {
    setMenuFor(null);
    const origin = board?.columns.find(column => column.cards.some(item => item.id === card.id));
    if (!board) return;
    const index = origin ? origin.cards.findIndex(item => item.id === card.id) : -1;
    const previous: BulkPrevious | null = origin ? { card_id: card.id, column_id: origin.id, position: index, before_card_id: origin.cards[index + 1]?.id ?? null } : null;
    // Show the move straight away; the server answer replaces it (a hidden card is in no column yet).
    if (!card.hidden) setBoard(latest => latest && { ...latest, columns: latest.columns.map(column => {
      const rest = column.cards.filter(item => item.id !== card.id);
      return column.id === target.id ? { ...column, cards: [...rest, card] } : { ...column, cards: rest };
    }) });
    try {
      const { finish_date_set } = await api.moveCard(card.id, target.id, null); await refresh();
      if (previous && previous.column_id !== target.id) setToast({ message: `Moved ${card.game.name} to ${target.name}`, undo: () => { setToast(null); void undoMove([[previous]], finish_date_set); } });
    }
    catch (e) { await refresh(); setError(errorText(e, 'Could not move game')); }
  }
  // Undo of a move, newest batch first. It also clears the finish dates the move set.
  async function undoMove(batches: BulkPrevious[][], stampedIds: number[]) {
    try {
      for (const batch of [...batches].reverse()) await restorePlaces(batch);
      for (const id of stampedIds) await api.updateCard(id, { finish_date: null });
    }
    catch (e) { setError(errorText(e, 'Could not undo the move')); }
    await refresh();
  }
  // Hides or unhides games (a hidden game keeps its status), at most BULK_BATCH per request; Undo does the reverse.
  async function setHidden(cards: Card[], hidden: boolean) {
    if (bulkBusy || cards.length === 0) return;
    setMenuFor(null); setBulkBusy(true); setError('');
    let done = 0;
    try {
      for (const batch of chunks(cards.map(item => item.id), BULK_BATCH)) {
        if (batch.length === 1) await api.hideCard(batch[0], hidden); else await api.hideCards(batch, hidden);
        done += batch.length;
      }
    } catch (e) { setError(errorText(e, hidden ? 'Could not hide games' : 'Could not unhide games')); }
    await refresh();
    setBulkBusy(false);
    if (done === 0) return;
    const changed = cards.slice(0, done);
    endSelecting();
    const what = changed.length === 1 ? changed[0].game.name : `${changed.length} games`;
    setToast({ message: `${hidden ? 'Hid' : 'Unhid'} ${what}`, undo: () => { setToast(null); void setHidden(changed, !hidden); } });
  }
  // Removes games from the library after a confirmation. Undo adds each one back to its old status (the
  // server restores rating, notes and finish date) and places it before the game that followed it.
  async function removeCards(cards: Card[], beforeRemove?: () => Promise<void>) {
    if (!board || bulkBusy || cards.length === 0) return;
    const label = cards.length === 1 ? `“${cards[0].game.name}”` : `${cards.length} games`;
    const it = cards.length === 1 ? 'it' : 'them';
    if (!window.confirm(`Remove ${label} from your library? Store syncs will not add ${it} back. Ratings, notes and finish dates are kept if you add ${it} again.`)) return;
    const gone = new Set(cards.map(item => item.id));
    const info = [
      ...board.columns.flatMap(column => column.cards.map((item, index) => ({ card: item, columnId: column.id, index, followingId: column.cards[index + 1]?.id ?? null }))),
      ...hiddenEntries.map(entry => ({ card: entry.card, columnId: entry.column.id, index: 0, followingId: null })), // a hidden game comes back as a normal card
    ].filter(item => gone.has(item.card.id));
    setMenuFor(null); setBulkBusy(true); setError('');
    let removed = 0;
    try {
      if (beforeRemove) await beforeRemove(); // unsaved edits in the dialog go to the server first, so they are kept
      for (const batch of chunks(info.map(item => item.card.id), BULK_BATCH)) {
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
  async function undoRemove(items: { card: Card; columnId: number; index: number; followingId: number | null }[]) {
    const restored = new Map<number, number>(); // old card id -> id of the card added back in this undo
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
        restored.set(item.card.id, result.card_id);
        if (columnId == null || item.followingId == null) continue;
        await putBack(result.card_id, columnId, restored.get(item.followingId) ?? item.followingId).catch(() => undefined); // restored, just not in its old place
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
    if (!board || bulkBusy) return;
    const chosen = everyEntry.filter(entry => selected.has(entry.card.id) && entry.column.id !== target.id);
    setBulkMenu(false);
    if (chosen.length === 0) { setError(`The selected games are already in ${target.name}.`); return; }
    const batches: BulkPrevious[][] = [];
    const stampedIds: number[] = [];
    let failure = '';
    setBulkBusy(true); setError('');
    try {
      for (const batch of chunks(chosen.map(entry => entry.card.id), BULK_BATCH)) {
        const result = await api.moveCards(batch, target.id);
        batches.push(result.previous); stampedIds.push(...result.finish_date_set);
      }
    } catch (e) { failure = errorText(e, 'Could not move games'); }
    await refresh();
    const done = batches.reduce((sum, batch) => sum + batch.length, 0);
    if (!failure) endSelecting();
    else setError(done > 0 ? `${failure} (${done} of ${chosen.length} games were moved)` : failure);
    if (done > 0) {
      const what = done === chosen.length ? `${done} ${done === 1 ? 'game' : 'games'}` : `${done} of ${chosen.length} games`;
      setToast({ message: `Moved ${what} to ${target.name}`, undo: () => { setToast(null); void undoMove(batches, stampedIds); } });
    }
    setBulkBusy(false);
  }
  function onDragStart(event: DragStartEvent) {
    setMenuFor(null);
    setDragging(everyEntry.find(entry => `card-${entry.card.id}` === String(event.active.id)) ?? null);
  }
  function onDragEnd(event: DragEndEvent) {
    setDragging(null);
    const over = event.over ? String(event.over.id) : '';
    if (!over.startsWith('tab-')) return;
    const entry = everyEntry.find(item => `card-${item.card.id}` === String(event.active.id));
    const target = columns.find(column => `tab-${column.id}` === over);
    if (entry && target && target.id !== entry.column.id) void moveCard(entry.card, target);
  }

  if (loading) return <main className="page library-page" aria-busy="true"><div className="library-head"><div><h1>Library</h1>
    <p className="subheading" role="status">Loading your library…</p></div></div><GridSkeleton /></main>;
  const total = entries.length;
  const left = list.length - visible.length;
  const heading = inHidden ? 'Hidden games' : activeColumn?.name ?? 'All games';
  return <main className="page library-page">
    <div className="library-head">
      <div><h1>Library</h1><p className="subheading">
        {total === 0 ? 'Nothing here yet' : `${total} ${total === 1 ? 'game' : 'games'} across ${columns.length} statuses`}{syncing.length > 0 && <span className="sync-pill" role="status">
          <LoaderCircle className="spin" size={13} aria-hidden="true" />Updating from {joinList(syncing)}…</span>}</p></div>
      <div className="page-actions">{pick.cards.length > 0 && <button className="button button-secondary" onClick={() => setPicking(true)} title="Pick a game to play next">
        <Dices size={16} /> Pick for me</button>}<button className="button button-primary" onClick={() => setAdding(true)}><Plus size={16} /> Add game</button></div>
    </div>

    <DndContext sensors={sensors} onDragStart={onDragStart} onDragEnd={onDragEnd} onDragCancel={() => setDragging(null)}>
      <div className="tabs-row">
        <div className="tabs" role="tablist" aria-label="Status">
          <StatusTab id={ALL} label="All" count={counts.get(ALL) ?? 0} active={activeTab === ALL} onSelect={() => selectTab(ALL)} />
          {columns.map(column => <StatusTab key={column.id} id={String(column.id)} label={column.name} count={counts.get(String(column.id)) ?? 0} active={activeTab === String(column.id)} onSelect={() => selectTab(String(column.id))} />)}
          {hiddenEntries.length > 0 && <StatusTab id={HIDDEN} label="Hidden" count={filteredHidden.length} active={inHidden} onSelect={() => selectTab(HIDDEN)} />}
        </div>
        <button className="icon-button" onClick={() => setManaging(true)} aria-label="Manage statuses" title="Manage statuses"><Settings2 size={16} /></button>
      </div>

      <div className="toolbar">
        <label className="search-box"><Search size={16} aria-hidden="true" />
          <input ref={searchRef} aria-label="Find a game" aria-keyshortcuts="/" value={query} onChange={event => { setQuery(event.target.value); setShown(PAGE_SIZE); }} 
            placeholder={`Search ${inHidden ? 'hidden games' : activeColumn ? activeColumn.name.toLowerCase() : 'your library'}…  ( / )`} />
            {query && <button type="button" className="search-clear" aria-label="Clear search" onClick={() => setQuery('')}><X size={14} /></button>}</label>
        <label className="select-wrap"><span className="sr-only">Sort by</span>
          <select aria-label="Sort by" value={sort} onChange={event => { setSort(event.target.value as SortKey); remember('sort', event.target.value); }}>
          {SORTS.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}</select><ChevronDown size={14} aria-hidden="true" /></label>
        <button className={`button button-secondary select-toggle ${selecting ? 'on' : ''}`} aria-pressed={selecting} 
          onClick={() => selecting ? endSelecting() : setSelecting(true)} title="Select several games to move together (or Shift/Cmd-click covers)"><CheckSquare size={15} 
          aria-hidden="true" /> Select</button>
        {hasWishlist && activeTab === ALL && <label className="switch-row">
          <input type="checkbox" role="switch" checked={showWishlist} onChange={event => { setShowWishlist(event.target.checked); remember(userKey('wishlist', userId), event.target.checked ? 'shown' : 'hidden'); setShown(PAGE_SIZE); }} /> Show wishlist</label>}
        <div className="segmented" role="group" aria-label="Cover size">
          <button aria-pressed={!compact} onClick={() => { setCompact(false); remember('density', 'comfortable'); }}>Large</button>
          <button aria-pressed={compact} onClick={() => { setCompact(true); remember('density', 'compact'); }}>Compact</button>
        </div>
      </div>
      <div className="chips" role="group" aria-label="Filters">
        {FILTERS.map(item => <button key={item.key} className={`chip ${filters.has(item.key) ? 'on' : ''}`} aria-pressed={filters.has(item.key)} onClick={() => toggleFilter(item.key)}>
          {item.label}</button>)}
        {filtering && <button className="chip-clear" onClick={() => { setQuery(''); setFilters(new Set()); }}>Clear</button>}
        <span className="result-count" role="status" aria-label="Results">{list.length === 0 ? '' : `Showing ${visible.length} of ${list.length}`}</span>
      </div>

      {reconnects.map(item => <Notice key={item.key} kind="warning" role="status" dismissLabel={item.label} onDismiss={() => setDismissed(list => [...list, item.key])}>
        <span>{item.text} <Link to="/sync">Reconnect</Link></span></Notice>)}
      {error && <Notice kind="error" onDismiss={() => setError('')}>{error}</Notice>}

      <div className={`tile-grid ${compact ? 'is-compact' : ''}`} aria-label={heading}>
        {visible.map(entry => <Tile key={entry.card.id} entry={entry} columns={columns} compact={compact}
          menuOpen={menuFor === entry.card.id} selecting={selecting} selected={selected.has(entry.card.id)} onOpen={event => clickTile(entry, event)} onToggleMenu={() => setMenuFor(menuFor === entry.card.id ? null : entry.card.id)} onMove={column => void moveCard(entry.card, column)}
          onHide={inHidden ? undefined : () => void setHidden([entry.card], true)} onUnhide={inHidden ? () => void setHidden([entry.card], false) : undefined} />)}
      </div>
      <DragOverlay dropAnimation={null}>{dragging && <div className="tile-ghost">{dragging.card.game.name}</div>}</DragOverlay>
    </DndContext>

    {list.length === 0 && (filtering
      ? <div className="library-empty"><Search size={22} /><h2>No games match</h2><p>Try another title, or clear the search and filters.</p>
        <button className="button button-secondary" onClick={() => { setQuery(''); setFilters(new Set()); }}>Clear search and filters</button></div>
      : inHidden ? <div className="library-empty"><EyeOff size={24} /><h2>No hidden games</h2><p>Hide a game from its Move menu to keep it out of your lists and stats.</p></div>
      : <div className="library-empty"><Gamepad2 size={24} /><h2>{total === 0 ? 'Your library is ready' : `Nothing in ${heading} yet`}</h2><p>
        {total === 0 ? 'Search IGDB to add a game, or connect a store on the Sync page to bring in your library.' : 'Add a game here, or use Move on any cover to put it in this status.'}
          </p><button className="button button-primary" onClick={() => setAdding(true)}><Plus size={16} /> Add a game</button></div>)}
    {left > 0 && <div className="load-more"><button className="button button-secondary" onClick={() => setShown(count => count + PAGE_SIZE)}>Show {Math.min(left, PAGE_SIZE)} more</button></div>}

    {picking && pick.cards.length > 0 && <PickModal candidates={pick.cards} source={pick.source} onClose={() => setPicking(false)} onOpen={card => { setPicking(false); setDetailId(card.id); }} />}
    {(toast || selecting) && <div className="float-stack">
      {toast && <div className="toast" role="status"><span>{toast.message}</span>{toast.undo && <button onClick={toast.undo}>Undo</button>}
        <button className="toast-close" aria-label="Dismiss" onClick={() => setToast(null)}><X size={14} /></button></div>}
      {selecting && <div className="select-bar" role="region" aria-label="Selection">
        <strong>{selectedCount} selected</strong>
        <div className="select-actions">
          <div className="select-move">
            <button className="button button-primary" aria-haspopup="menu" aria-expanded={bulkMenu} disabled={selectedCount === 0 || bulkBusy} 
              onClick={() => setBulkMenu(open => !open)}>
              {bulkBusy ? <LoaderCircle className="spin" size={15} aria-hidden="true" /> : <MoveRight size={15} aria-hidden="true" />} Move to…</button>
            {bulkMenu && <div className="select-menu" role="menu" aria-label="Move selected games to">
              {columns.map(target => <button key={target.id} role="menuitem" onClick={() => void moveSelected(target)}>{target.name}</button>)}
            </div>}
          </div>
          <button className="button button-secondary" disabled={selectedCount === 0 || bulkBusy}
            onClick={() => void setHidden(everyEntry.filter(entry => selected.has(entry.card.id)).map(entry => entry.card), !inHidden)}>{inHidden ? <Eye size={15} aria-hidden="true" /> : <EyeOff size={15}
            aria-hidden="true" />} {inHidden ? 'Unhide' : 'Hide'}</button>
          <button className="button button-secondary" disabled={selectedCount === 0 || bulkBusy} 
            onClick={() => void removeCards(everyEntry.filter(entry => selected.has(entry.card.id)).map(entry => entry.card))}><Trash2 size={15} 
            aria-hidden="true" /> Remove from library</button>
          <button className="button button-secondary" disabled={selectedCount === 0} onClick={() => { setSelected(new Set()); anchorRef.current = null; setBulkMenu(false); }}>Clear</button>
          <button className="button button-secondary" onClick={endSelecting}>Done</button>
        </div>
      </div>}
    </div>}
    {detail && <GameDetail card={detail} status={everyEntry.find(entry => entry.card.id === detail.id)?.column.name} onClose={() => setDetailId(null)} onSaved={refresh} onRemove={saveEdits => void removeCards([detail], saveEdits)} />}
    {adding && <AddGameModal initialColumnId={activeColumn?.id} columns={columns} onClose={() => setAdding(false)} onAdded={async () => { setAdding(false); await refresh(); }} />}
    {managing && <StatusManager columns={columns} onClose={() => setManaging(false)} onChanged={refresh} onError={setError} />}
  </main>;
}
