import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Gamepad2 } from 'lucide-react';
import { api, Board, Card, Column } from './api';
import { Entry, isPlaying, recentlyPlayed, sortEntries } from './cards';
import { errorText } from './format';
import { GameDetail } from './game';
import { GridSkeleton, RecentStrip } from './library/RecentStrip';
import { Tile } from './library/Tile';
import { Notice } from './ui';
import './library.css';
import './home.css';

const RECENT_DAYS = 14;

export default function HomePage() {
  const [board, setBoard] = useState<Board | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [menuFor, setMenuFor] = useState<number | null>(null);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [moving, setMoving] = useState(false);

  const refresh = useCallback(async () => {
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
  const playingColumn = columns.find(column => isPlaying(column.name));
  const playing = useMemo(() => sortEntries(entries.filter(entry => isPlaying(entry.column.name)), 'recent'), [entries]);
  // Played lately but not in Playing: games that may have been forgotten in another status.
  const recent = useMemo(() => recentlyPlayed(entries.filter(entry => !isPlaying(entry.column.name)), 8, RECENT_DAYS), [entries]);
  const detail = detailId == null ? null : entries.find(entry => entry.card.id === detailId) ?? null;

  async function moveCard(card: Card, target: Column) {
    setMenuFor(null); setMoving(true);
    try { await api.moveCard(card.id, target.id, null); setError(''); }
    catch (e) { setError(errorText(e, 'Could not move game')); }
    await refresh();
    setMoving(false);
  }
  const open = (entry: Entry) => setDetailId(entry.card.id);

  if (loading) return <main className="page library-page" aria-busy="true"><div className="library-head"><div><h1>Now playing</h1>
    <p className="subheading" role="status">Loading your games…</p></div></div><GridSkeleton /></main>;
  return <main className="page library-page">
    <div className="library-head"><div><h1>Now playing</h1>
      <p className="subheading">{playing.length === 0 ? 'Nothing in progress' : `${playing.length} ${playing.length === 1 ? 'game' : 'games'} in progress`}</p></div></div>
    {error && <Notice kind="error" onDismiss={() => setError('')}>{error}</Notice>}

    {playing.length > 0 && <div className="tile-grid" aria-label="Now playing">
      {playing.map(entry => <Tile key={entry.card.id} entry={entry} columns={columns} compact={false} showLastPlayed selecting={false} selected={false}
        menuOpen={menuFor === entry.card.id} onOpen={() => open(entry)} onToggleMenu={() => setMenuFor(menuFor === entry.card.id ? null : entry.card.id)} onMove={column => void moveCard(entry.card, column)} />)}
    </div>}
    {playing.length === 0 && !error && <div className="library-empty"><Gamepad2 size={24} /><h2>Nothing is in progress</h2>
      <p>{playingColumn ? 'Move a game to Playing and it shows up here.' : 'Games in a status called “Playing” show up here. Add that status in the Library, then move a game to it.'}</p>
      <Link className="button button-primary" to="/library">Browse your library</Link></div>}

    <div className="home-recent"><RecentStrip entries={recent} title="Recently played" onOpen={card => setDetailId(card.id)}
      onMove={playingColumn ? card => void moveCard(card, playingColumn) : undefined} moveLabel="Move to Playing" busy={moving} /></div>

    {detail && <GameDetail card={detail.card} status={detail.column.name} onClose={() => setDetailId(null)} onSaved={refresh} />}
  </main>;
}
