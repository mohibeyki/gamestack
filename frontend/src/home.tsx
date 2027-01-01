import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Gamepad2 } from 'lucide-react';
import { api, Board, Card, Column, PlayNextOption } from './api';
import { Entry, nowPlaying, reconnectNotice, splitEndless } from './cards';
import { errorText } from './format';
import { GameDetail } from './game';
import { GridSkeleton } from './library/GridSkeleton';
import { Tile } from './library/Tile';
import { OnSaleSection } from './onsale';
import { OutNowSection } from './outnow';
import { PlayNextSection } from './playnextsection';
import { UpNextSection } from './upnext';
import { useLoad } from './hooks';
import { moveCardWithUndo } from './moves';
import { Toast, useToast } from './toast';
import { Notice } from './ui';
import './library.css';
import './home.css';

const HOME_PICKS = 3;
const DEFAULT_COLUMNS = 6;
const WIDE_GRID = 4;
const PSN_NOTICE_KEY = 'gamestack.homePsnNoticeDismissed';
const psnNoticeDismissed = () => { try { return window.sessionStorage.getItem(PSN_NOTICE_KEY) === '1'; } catch { return false; } };

function PsnNotice() {
  const { data } = useLoad(() => api.integrations(), [], '');
  const [dismissed, setDismissed] = useState(psnNoticeDismissed);
  const text = reconnectNotice(data?.psn);
  if (!text || dismissed) return null;
  const dismiss = () => { setDismissed(true); try { window.sessionStorage.setItem(PSN_NOTICE_KEY, '1'); } catch { } };
  return <Notice kind="warning" role="status" dismissLabel="Dismiss PlayStation notice" onDismiss={dismiss}><span>{text} <Link to="/account">Reconnect</Link></span></Notice>;
}

function useGridColumns() {
  const [grid, setGrid] = useState<HTMLElement | null>(null);
  const [columns, setColumns] = useState(DEFAULT_COLUMNS);
  useLayoutEffect(() => {
    if (!grid) return;
    const measure = () => {
      const tracks = window.getComputedStyle(grid).gridTemplateColumns?.split(' ').filter(track => track.endsWith('px')).length;
      if (tracks) setColumns(tracks);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(grid);
    return () => observer.disconnect();
  }, [grid]);
  return [setGrid, columns] as const;
}

export default function HomePage() {
  const [board, setBoard] = useState<Board | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [menuFor, setMenuFor] = useState<number | null>(null);
  const [allPlaying, setAllPlaying] = useState(false);
  const [playingGrid, columnCount] = useGridColumns();
  const [detailId, setDetailId] = useState<number | null>(null);
  const [toast, setToast] = useToast();

  const [upNext, setUpNext] = useState<Card[]>([]);
  const [outNow, setOutNow] = useState<Card[]>([]);
  const [onSale, setOnSale] = useState<Card[]>([]);
  const [playNext, setPlayNext] = useState<PlayNextOption[]>([]);

  const [savingUpNext, setSavingUpNext] = useState(false);
  const latestRefresh = useRef(0);

  const refresh = useCallback(async () => {
    const mine = ++latestRefresh.current;
    api.upNext().then(result => { if (mine === latestRefresh.current) setUpNext(result.cards ?? []); }, () => undefined);
    api.outNow().then(result => { if (mine === latestRefresh.current) setOutNow(result.cards ?? []); }, () => undefined);
    api.onSale().then(result => { if (mine === latestRefresh.current) setOnSale(result.cards ?? []); }, () => undefined);
    api.playNext({}).then(result => { if (mine === latestRefresh.current) setPlayNext(result.options ?? []); }, () => { if (mine === latestRefresh.current) setPlayNext([]); });
    try { setBoard(await api.board()); setError(''); }
    catch (e) { setError(errorText(e, 'Could not load your games')); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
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
  const { main: playing, endless } = useMemo(() => splitEndless(nowPlaying(entries)), [entries]);
  const detail = detailId == null ? null : entries.find(entry => entry.card.id === detailId) ?? null;
  const inBoard = (cards: Card[]) => cards.filter(card => entries.some(entry => entry.card.id === card.id));
  const upNextCards = inBoard(upNext);
  const outNowCards = inBoard(outNow);
  const onSaleCards = inBoard(onSale);
  const playNextPicks = playNext.flatMap(option => {
    const card = entries.find(entry => entry.card.id === option.card_id)?.card;
    return card ? [{ option, card }] : [];
  }).slice(0, HOME_PICKS);

  async function moveCard(card: Card, target: Column) {
    setMenuFor(null);
    try {
      const undo = await moveCardWithUndo(board?.columns ?? [], card.id, target.id); setError('');
      if (undo) setToast({ message: `Moved ${card.game.name} to ${target.name}`, undo: () => { setToast(null); void undoMove(undo); } });
    }
    catch (e) { setError(errorText(e, 'Could not move game')); }
    await refresh();
  }
  async function undoMove(undo: () => Promise<void>) {
    let failure = '';
    try { await undo(); }
    catch (e) { failure = errorText(e, 'Could not undo the move'); }
    await refresh();
    if (failure) setError(failure);
  }
  async function hideCard(card: Card) {
    setMenuFor(null);
    try { await api.hideCard(card.id, true); setError(''); }
    catch (e) { setError(errorText(e, 'Could not hide game')); }
    await refresh();
  }
  async function reorderUpNext(cardIds: number[]) {
    setSavingUpNext(true);
    try { const saved = await api.setUpNext(cardIds); latestRefresh.current++; setUpNext(saved.cards); setError(''); void refresh(); }
    catch (e) { setError(errorText(e, 'Could not update Up Next')); }
    finally { setSavingUpNext(false); }
  }
  const nothingToShow = [playing, endless, upNextCards, playNextPicks, outNowCards, onSaleCards].every(list => list.length === 0);
  const firstRows = columnCount * (columnCount < WIDE_GRID ? 2 : 1);
  const open = (entry: Entry) => setDetailId(entry.card.id);

  const tile = (entry: Entry & { pinned: boolean }) => <Tile key={entry.card.id} entry={entry} columns={columns} compact={false} showLastPlayed pinned={entry.pinned} selecting={false} selected={false}
    menuOpen={menuFor === entry.card.id} onOpen={() => open(entry)} onToggleMenu={() => setMenuFor(menuFor === entry.card.id ? null : entry.card.id)} onMove={column => void moveCard(entry.card, column)} onHide={() => void hideCard(entry.card)} />;

  if (loading) return <main className="page library-page" aria-busy="true"><div className="library-head"><div><h1>Home</h1>
    <p className="subheading" role="status">Loading your games…</p></div></div><GridSkeleton /></main>;
  return <main className="page library-page">
    <div className="library-head"><div><h1>Home</h1></div></div>
    <PsnNotice />
    {error && <Notice kind="error" onDismiss={() => setError('')}>{error}</Notice>}
    <UpNextSection cards={upNextCards} onOpen={card => setDetailId(card.id)} onChange={ids => void reorderUpNext(ids)} saving={savingUpNext} />
    {playing.length > 0 && <section className="home-section">
      <div className="home-section-head"><h2>Now playing</h2><p className="subheading">{[`${playing.length} ${playing.length === 1 ? 'game' : 'games'}`, endless.length > 0 && `${endless.length} endless`].filter(Boolean).join(' · ')}</p></div>
      <div ref={playingGrid} className="tile-grid" aria-label="Now playing">{(allPlaying ? playing : playing.slice(0, firstRows)).map(tile)}</div>
      {!allPlaying && playing.length > firstRows && <button type="button" className="button button-secondary home-more" onClick={() => setAllPlaying(true)}>Show all ({playing.length})</button>}</section>}
    <PlayNextSection picks={playNextPicks} onOpen={card => setDetailId(card.id)} />
    <OutNowSection cards={outNowCards} onOpen={card => setDetailId(card.id)} />
    <OnSaleSection cards={onSaleCards} onOpen={card => setDetailId(card.id)} />

    {endless.length > 0 && <section className="home-section"><div className="home-section-head"><h2>Endless</h2><p className="subheading">Games you keep coming back to</p></div>
      <div className="tile-grid" aria-label="Endless">{endless.map(tile)}</div></section>}
    {nothingToShow && !error && <div className="library-empty"><Gamepad2 size={24} /><h2>Nothing is being played right now</h2>
      <p>Games you play show up here for two weeks, and so do the ones you move to Playing. Nothing has been played lately.</p>
      <Link className="button button-primary" to="/library">Browse your library</Link></div>}

    {toast && <div className="float-stack"><Toast toast={toast} onClose={() => setToast(null)} /></div>}
    {detail && <GameDetail card={detail.card} status={detail.column.name} onClose={() => setDetailId(null)} onSaved={refresh} />}
  </main>;
}
