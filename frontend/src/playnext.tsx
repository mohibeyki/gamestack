import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Dices, Gamepad2 } from 'lucide-react';
import { api, Board, PlayNext, PlayNextOption, PlayNextStatus } from './api';
import './library.css';
import './playnext.css';
import { coverUrl, errorText } from './format';
import { GameDetail } from './game';
import { moveCardWithUndo, queueUpNext } from './moves';
import { Toast, useToast } from './toast';
import { Notice } from './ui';

const TIME_LIMITS = [null, 5, 10, 20] as const;

export const keepHours = (text: string) => text.replace(/(\d) h\b/g, '$1\u00a0h');

function PlayNextCover({ option }: { option: PlayNextOption }) {
  const url = coverUrl(option.cover_url);
  return url ? <img src={url} alt="" loading="lazy" /> : <span className="playnext-cover-fallback"><Gamepad2 size={20} aria-hidden="true" /></span>;
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: string }) {
  return <button type="button" className={on ? 'chip on' : 'chip'} aria-pressed={on} onClick={onClick}>{children}</button>;
}

type RowActions = {
  onOpen: () => void; onStart?: () => void; onUpNext: () => void; onSnooze: () => void; onSkip?: () => void;
};

function Row({ option, disabled, onOpen, onStart, onUpNext, onSnooze, onSkip }: { option: PlayNextOption; disabled: boolean } & RowActions) {
  const titleId = `playnext-${option.card_id}`;
  const action = (label: string, run: () => void, kind = 'button-secondary') =>
    <button type="button" className={`button ${kind}`} disabled={disabled} aria-describedby={titleId} onClick={run}>{label}</button>;
  return <li className="playnext-item" tabIndex={-1} aria-labelledby={titleId}>
    <button type="button" className="playnext-cover" tabIndex={-1} aria-hidden="true" onClick={onOpen}><PlayNextCover option={option} /></button>
    <div className="playnext-body">
      <span className="playnext-label">{option.label}</span>
      <h2><button type="button" id={titleId} className="playnext-name" onClick={onOpen}>{option.name}</button></h2>
      <p className="playnext-reason">{keepHours(option.reason)}</p>
      <p className="playnext-details">{keepHours(option.details)}</p>
    </div>
    <div className="playnext-actions">
      {onStart && action('Start playing', onStart, 'button-primary')}
      {action('Add to Up Next', onUpNext)}
      {action('Not now', onSnooze)}
      {onSkip && action('Not interested', onSkip)}
    </div>
  </li>;
}

export default function PlayNextPage() {
  const [maxHours, setMaxHours] = useState<number | null>(null);
  const [store, setStore] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  const [data, setData] = useState<PlayNext | null>(null);
  const [board, setBoard] = useState<Board | null>(null);
  const [loading, setLoading] = useState(true);
  const [acting, setActing] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [detailId, setDetailId] = useState<number | null>(null);
  const [toast, setToast] = useToast();
  const latestRefresh = useRef(0);
  const params = useRef({ maxHours, store, round });
  params.current = { maxHours, store, round };
  const heading = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const focusRow = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    const mine = ++latestRefresh.current;
    const asked = params.current;
    setLoading(true);
    try {
      const [next, cards] = await Promise.all([api.playNext(asked), api.board()]);
      if (mine !== latestRefresh.current) return;
      setData(next); setBoard(cards); setLoadError('');
      if (next.options.length === 0 && asked.round > 0) setRound(0);
    }
    catch (e) { if (mine === latestRefresh.current) setLoadError(errorText(e, 'Could not load suggestions')); }
    finally { if (mine === latestRefresh.current) setLoading(false); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh, maxHours, store, round]);
  useEffect(() => {
    if (focusRow.current == null || loading) return;
    const rows = list.current?.children;
    const target = rows?.[Math.min(focusRow.current, rows.length - 1)] ?? heading.current;
    (target as HTMLElement | null)?.focus({ preventScroll: true });
    focusRow.current = null;
  }, [data, loading]);

  const chooseTime = (hours: number | null) => { setMaxHours(hours); setRound(0); };
  const chooseStore = (key: string | null) => { setStore(key); setRound(0); };
  const showRound = (next: number) => { setRound(next); heading.current?.focus(); };

  async function act(index: number | null, change: () => Promise<{ message: string; undo?: () => Promise<unknown> } | void>) {
    setActing(true); setActionError(''); setToast(null);
    try {
      const done = await change();
      focusRow.current = index;
      const undo = done?.undo;
      if (done) setToast({ message: done.message, undo: undo && (() => { setToast(null); void act(null, async () => { await undo(); }); }) });
    }
    catch (e) { setActionError(errorText(e, 'Could not update the game')); }
    await refresh();
    setActing(false);
  }
  const move = (option: PlayNextOption, status: PlayNextStatus) => async () => {
    const undo = await moveCardWithUndo(board?.columns ?? [], option.card_id, status.id);
    return { message: `Moved ${option.name} to ${status.name}`, undo };
  };
  const upNext = (option: PlayNextOption) => async () => {
    const before = await queueUpNext(option.card_id, true);
    return { message: `Added ${option.name} to Up Next`, undo: () => api.setUpNext(before) };
  };
  const snooze = (option: PlayNextOption) => async () => {
    await api.snooze(option.card_id);
    return { message: `${option.name} is set aside for 30 days`, undo: () => api.unsnooze(option.card_id) };
  };

  const detailColumn = board?.columns.find(column => column.cards.some(card => card.id === detailId));
  const detail = detailColumn?.cards.find(card => card.id === detailId);
  const filtered = maxHours != null || store != null;
  const busy = loading || acting;
  const { playing_status: playing, skip_status: skip } = data ?? {};

  return <main className="page playnext-page">
    <div className="page-title-row"><div><h1 ref={heading} tabIndex={-1}>What to play next</h1>
      <p className="subheading">A few games from your library, each for a different reason.</p></div></div>
    <div className="playnext-filters">
      <div className="chips" role="group" aria-label="Time">
        {TIME_LIMITS.map(hours => <Chip key={hours ?? 'any'} on={maxHours === hours} onClick={() => chooseTime(hours)}>{hours == null ? 'Any length' : `Up to ${hours} h`}</Chip>)}
      </div>
      {(data?.stores.length ?? 0) > 1 && <div className="chips" role="group" aria-label="Store">
        <Chip on={store == null} onClick={() => chooseStore(null)}>All stores</Chip>
        {data!.stores.map(item => <Chip key={item.key} on={store === item.key} onClick={() => chooseStore(item.key)}>{item.name}</Chip>)}
      </div>}
    </div>
    {loadError && <Notice kind="error">{loadError}</Notice>}
    {actionError && <Notice kind="error" onDismiss={() => setActionError('')}>{actionError}</Notice>}
    {!data && !loadError && <p className="playnext-loading" role="status">Looking through your library…</p>}
    {data && data.options.length === 0 && !loading && (filtered
      ? <div className="library-empty"><Dices size={34} aria-hidden="true" /><h2>Nothing fits</h2>
        <p>No game fits these choices. Try more time or another store.</p>
        <button type="button" className="button button-primary" onClick={() => { chooseTime(null); chooseStore(null); }}>Clear choices</button></div>
      : <div className="library-empty"><Dices size={34} aria-hidden="true" /><h2>Nothing to suggest yet</h2>
        <p>Add games or connect a store. Games you own and did not finish show up here.</p>
        <Link className="button button-primary" to="/library">Go to your library</Link></div>)}
    {data && data.options.length > 0 && <>
      <ul className="playnext-list" ref={list} aria-label="Suggestions" aria-busy={loading}>
        {data.options.map((option, index) => <Row key={option.card_id} option={option} disabled={busy}
          onOpen={() => setDetailId(option.card_id)}
          onStart={playing ? () => void act(index, move(option, playing)) : undefined}
          onUpNext={() => void act(index, upNext(option))}
          onSnooze={() => void act(index, snooze(option))}
          onSkip={skip ? () => void act(index, move(option, skip)) : undefined} />)}
      </ul>
      {(data.has_more || round > 0) && <button type="button" className="button button-secondary playnext-more" disabled={busy}
        onClick={() => showRound(data.has_more ? round + 1 : 0)}><Dices size={16} aria-hidden="true" /> {data.has_more ? 'Show others' : 'Start over'}</button>}
    </>}

    {toast && <div className="float-stack"><Toast toast={toast} onClose={() => setToast(null)} /></div>}
    {detail && <GameDetail card={detail} status={detailColumn!.name} onClose={() => setDetailId(null)} onSaved={refresh} />}
  </main>;
}
