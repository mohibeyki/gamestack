import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Check, Download, LoaderCircle, RefreshCw, Search, Settings2, ShieldCheck, Trophy, X } from 'lucide-react';
import { ProviderIcon } from './providerIcons';
import { api, downloadExport, GameSummary, IntegrationStatuses, Store, STORES, SyncRun } from './api';
import { errorText, expiryHint, STORE_NAME, syncedAgo } from './format';
import { useAuth } from './auth';
import { Cover } from './game';
import { useAction } from './hooks';
import { Modal } from './modal';
import { GogModal, NintendoModal, PsnModal } from './psnmodal';
import { progressText, useSyncActivity } from './syncactivity';
import { Notice, StatTile } from './ui';

// The stores that open a connection dialog. Steam and Xbox are linked through sign-in on the Account page.
type IntegrationName = Exclude<Store, 'xbox'>;
type UnmatchedItem = { store: Store; id: string; title: string; app_type: string; platforms: string[]; playtime?: number | null; image?: string | null; sources?: string[]; psPlus?: boolean; trophy?: number | null };

// What to do first when nothing can sync yet, or null when at least one store is connected.
function setupHint(statuses: IntegrationStatuses): string | null {
  const { steam, psn, gog, nintendo, xbox } = statuses;
  if (steam.configured || psn?.configured || gog?.configured || nintendo?.configured || xbox?.configured) return null;
  const expired = psn?.needs_reconnect ? 'PlayStation' : gog?.needs_reconnect ? 'GOG' : nintendo?.needs_reconnect ? 'Nintendo' : xbox?.needs_reconnect ? 'Xbox' : null;
  if (expired) return `Your ${expired} sign-in has expired. Reconnect it to sync again.`;
  return 'Link Steam or Xbox on the Account page, or connect PlayStation, GOG or Nintendo, to start syncing.';
}

export default function SyncPage() {
  const { running: activeRuns, check: checkSyncs } = useSyncActivity();
  const [statuses, setStatuses] = useState<IntegrationStatuses | null>(null);
  const [runs, setRuns] = useState<SyncRun[]>([]);
  const [unmatched, setUnmatched] = useState<UnmatchedItem[]>([]);
  const [counts, setCounts] = useState<Record<Store, number>>({ steam: 0, psn: 0, gog: 0, nintendo: 0, xbox: 0 });
  const [modal, setModal] = useState<IntegrationName | null>(null);
  // The sync run being watched for each store, and the store whose sync request is on its way.
  const [watching, setWatching] = useState<Record<Store, number | null>>({ steam: null, psn: null, gog: null, nintendo: null, xbox: null });
  const [starting, setStarting] = useState<Store | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const reload = useCallback(async () => {
    try {
      const [status, history, steamQueue, steamItems, psnQueue, psnItems, gogQueue, gogItems, nintendoQueue, nintendoItems, xboxQueue, xboxItems] = await Promise.all([
        api.integrations(), api.syncRuns(),
        api.storeUnmatched('steam'), api.storeItems('steam'), api.storeUnmatched('psn'), api.storeItems('psn'), api.storeUnmatched('gog'), api.storeItems('gog'),
        api.storeUnmatched('nintendo'), api.storeItems('nintendo'), api.storeUnmatched('xbox'), api.storeItems('xbox'),
      ]);
      setStatuses(status); setRuns(history.runs); setCounts({ steam: steamItems.items.length, psn: psnItems.items.length, gog: gogItems.items.length, nintendo: nintendoItems.items.length, xbox: xboxItems.items.length });
      setUnmatched([
        ...steamQueue.items.map(item => ({ store: 'steam' as const, id: item.app_id, title: item.title, app_type: item.app_type, platforms: [], playtime: item.playtime_forever })),
        ...psnQueue.items.map(item => ({
          store: 'psn' as const, id: item.title_id, title: item.title, app_type: item.app_type, platforms: item.platforms ?? [], playtime: item.playtime_forever,
          image: item.image_url, sources: item.sources, psPlus: item.ps_plus, trophy: item.trophy_progress,
        })),
        ...gogQueue.items.map(item => ({ store: 'gog' as const, id: item.product_id, title: item.title, app_type: item.app_type, platforms: [], image: item.image_url })),
        ...nintendoQueue.items.map(item => ({ store: 'nintendo' as const, id: item.title_id, title: item.title, app_type: item.app_type, platforms: [], playtime: item.playtime_forever, image: item.image_url })),
        ...xboxQueue.items.map(item => ({ store: 'xbox' as const, id: item.title_id, title: item.title, app_type: item.app_type, platforms: [], playtime: item.playtime_forever, image: item.image_url, trophy: item.achievements_total ? Math.min(100, Math.floor((item.achievements_earned ?? 0) * 100 / item.achievements_total)) : null })),
      ]);
      // Pick a sync that is still running (e.g. after a page reload) back up so its result is reported.
      for (const store of STORES) {
        const inFlight = history.runs.find(run => run.platform === store && (run.status === 'queued' || run.status === 'running'));
        if (inFlight) setWatching(current => ({ ...current, [store]: current[store] ?? inFlight.id }));
      }
    } catch (e) { setError(errorText(e, 'Could not load sync status')); }
  }, []);
  useEffect(() => { void reload(); }, [reload]);
  // Opening a connection dialog re-reads the statuses, so it shows what the server has now.
  useEffect(() => { if (modal) api.integrations().then(setStatuses).catch(() => undefined); }, [modal]);
  // Watch each running sync until it finishes: look straight away, then every 1.8 s.
  useEffect(() => {
    const running = STORES.flatMap(store => watching[store] == null ? [] : [{ store, id: watching[store] }]);
    if (running.length === 0) return;
    let stopped = false;
    const poll = () => running.forEach(async ({ store, id }) => {
      try {
        const run = await api.syncRun(id!);
        if (stopped || (run.status !== 'completed' && run.status !== 'failed')) return;
        setNotice(run.status === 'completed' ? `${STORE_NAME[store]} sync completed.` : `${STORE_NAME[store]} sync failed. See details below.`);
        setWatching(current => ({ ...current, [store]: null }));
        void reload();
      } catch { /* transient poll error; retry */ }
    });
    poll();
    const timer = window.setInterval(poll, 1800);
    return () => { stopped = true; window.clearInterval(timer); };
  }, [watching, reload]);
  async function startSync(store: Store) {
    setStarting(store); setError(''); setNotice('');
    try { const run = await api.startSync(store); setWatching(current => ({ ...current, [store]: run.id })); checkSyncs(); }
    catch (e) { setError(errorText(e, 'Could not start sync')); }
    finally { setStarting(null); }
  }
  async function setWishlist(on: boolean) {
    setError('');
    try { await api.setSteamSettings({ import_wishlist: on }); setStatuses(current => current && { ...current, steam: { ...current.steam, import_wishlist: on } }); }
    catch (e) { setError(errorText(e, 'Could not save the setting')); }
  }
  const { session } = useAuth();
  const igdbService = statuses?.service?.igdb;
  const igdbReady = igdbService?.configured !== false;
  const ready: Record<Store, boolean> = { steam: igdbReady && !!statuses?.steam.configured, psn: igdbReady && !!statuses?.psn?.configured, gog: igdbReady && !!statuses?.gog?.configured, nintendo: igdbReady && !!statuses?.nintendo?.configured, xbox: igdbReady && !!statuses?.xbox?.configured };
  const accounts = session?.auth === 'accounts';
  const steamService = statuses?.service?.steam;
  const xboxService = statuses?.service?.xbox;
  const cardState = (store: Store): CardState => {
    if (store === 'steam') {
      const steam = statuses?.steam;
      if (steamService && !steamService.configured) return { state: 'unavailable', warning: steamService.message ?? undefined };
      if (!accounts) return { state: steam?.configured ? 'connected' : 'disconnected', identity: steam?.steam_id_hint ? `SteamID ${steam.steam_id_hint}` : undefined };
      if (steam?.linked) return { state: steam.configured ? 'connected' : 'disconnected', identity: `Linked as ${session?.user?.providers?.steam?.name ?? 'your Steam account'}`, noConfigure: true };
      return { state: 'unlinked', identity: 'Link Steam on the Account page' };
    }
    if (store === 'xbox') {
      const xbox = statuses?.xbox;
      if (xboxService && !xboxService.configured) return { state: 'unavailable', warning: xboxService.message ?? undefined };
      if (!accounts) return { state: 'unavailable', warning: 'Xbox needs sign-in, which this server has turned off.' };
      const identity = `Linked as ${xbox?.gamertag ?? session?.user?.providers?.xbox?.name ?? 'your Xbox account'}`;
      if (xbox?.needs_reconnect) return { state: 'reconnect', identity, noConfigure: true };
      return xbox?.configured ? { state: 'connected', identity, noConfigure: true } : { state: 'unlinked' };
    }
    const info = statuses?.[store];
    const identity = store === 'psn' ? statuses?.psn?.online_id : store === 'gog' ? statuses?.gog?.username : statuses?.nintendo?.nickname;
    return {
      state: info?.needs_reconnect ? 'reconnect' : info?.configured ? 'connected' : 'disconnected', identity: identity ? `Signed in as ${identity}` : undefined,
      warning: store === 'psn' && statuses?.psn?.configured && !statuses.psn.needs_reconnect ? expiryHint(statuses.psn.expires_at) ?? undefined : undefined,
    };
  };
  const total = counts.steam + counts.psn + counts.gog + counts.nintendo + counts.xbox;
  const hint = statuses && setupHint(statuses);
  return <main className="page sync-page">
    <div className="page-title-row"><div><div className="eyebrow">EVERYTHING IN ONE PLACE</div><h1>Connections</h1>
      <p className="subheading">Bring your games together. Sync on your terms.</p></div><span className="privacy-note">
      <ShieldCheck size={16} /> Credentials are encrypted on the server</span></div>
    {error && <Notice kind="error" onDismiss={() => setError('')}>{error}</Notice>}
    {notice && <Notice kind="success" onDismiss={() => setNotice('')}><Check size={17} />{notice}</Notice>}
    <div className="sync-overview" aria-label="Sync overview">
      <StatTile label="Library entries" value={statuses ? String(total) : '—'} note="Stored in your library" />
      <StatTile label="Needs a match" value={statuses ? String(unmatched.length) : '—'} note="Ready for your review" />
      <StatTile label="Recent syncs" value={statuses ? String(runs.length) : '—'} note="Recorded sync attempts" />
    </div>
    {igdbService && !igdbService.configured && igdbService.message && <Notice kind="info">{igdbService.message}</Notice>}
    <div className="section-title"><div><h2>Your stores</h2><p>Each store is connected for you alone. Signing in syncs them in the background.</p></div></div>
    <section className="integration-grid">
      {STORES.map(store => <StoreCard key={store} store={store} {...cardState(store)} count={counts[store]} unmatched={unmatched.filter(item => item.store === store).length}
        lastRun={runs.find(run => run.platform === store && (run.status === 'completed' || run.status === 'failed'))} stage={activeRuns.find(run => run.platform === store)}
        busy={starting === store || watching[store] != null} ready={ready[store]} onSync={() => void startSync(store)} onConfigure={() => store !== 'xbox' && setModal(store)}
        wishlist={store === 'steam' && statuses?.steam.configured ? { on: statuses.steam.import_wishlist !== false, onChange: on => void setWishlist(on) } : undefined} />)}
    </section>
    {hint && <Notice kind="info">{hint}</Notice>}
    <section className="sync-section" id="unmatched-titles"><div className="section-title"><div><h2>Unmatched titles</h2>
      <p>Choose an IGDB game for each title. A successful match adds it to your library.</p></div><span className="count-badge">{unmatched.length}</span></div>
      {unmatched.length ? <div className="unmatched-list">{unmatched.map(item => <UnmatchedRow key={`${item.store}:${item.id}`} item={item} onMatched={reload} />)}
        </div> : <div className="empty-state"><Check size={20} /><span>No unmatched main games or DLC.</span></div>}
    </section>
    <section className="sync-section"><div className="section-title"><div><h2>Recent syncs</h2><p>Previous sync results.</p></div></div>
      {runs.length ? <div className="run-list">{runs.map(run => <SyncRunRow key={run.id} run={run} />)}</div> : <div className="empty-state">No syncs yet.</div>}
    </section>
    <ExportSection />
    {modal && <IntegrationModal name={modal} statuses={statuses} onClose={() => setModal(null)} onSaved={async msg => { setModal(null); setNotice(msg); await reload(); }} />}
  </main>;
}

function ExportSection() {
  const [busy, setBusy] = useState<'json' | 'csv' | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  async function save(format: 'json' | 'csv') {
    setBusy(format); setMessage(null);
    try { setMessage({ ok: true, text: `Saved ${await downloadExport(format)}.` }); }
    catch (e) { setMessage({ ok: false, text: errorText(e, 'Export failed') }); }
    finally { setBusy(null); }
  }
  return <section className="sync-section"><div className="section-title"><div><h2>Export library</h2>
    <p>Download your games, statuses, ratings, notes and store progress as a portable copy (not a full backup). Connections and credentials are never included.</p>
    </div></div>
    <div className="export-actions">
      <button className="button button-secondary" onClick={() => void save('json')} disabled={busy !== null}>
        {busy === 'json' ? <LoaderCircle className="spin" size={16} /> : <Download size={16} />} Export JSON</button>
      <button className="button button-secondary" onClick={() => void save('csv')} disabled={busy !== null}>
        {busy === 'csv' ? <LoaderCircle className="spin" size={16} /> : <Download size={16} />} Export CSV</button>
    </div>
    {message && <Notice kind={message.ok ? 'success' : 'error'} role="status">{message.text}</Notice>}
  </section>;
}

const STORE_BLURB: Record<Store, string> = {
  steam: 'Owned games, playtime, and last-played data.',
  psn: 'Owned and played games, playtime and trophies, PS3 to PS5 (unofficial API).',
  gog: 'Owned games and titles (unofficial API; no playtime).',
  nintendo: 'Switch playtime and last played, from the Parental Controls app (unofficial API; no owned list).',
  xbox: 'Played games, playtime and achievements, Xbox 360 to Series X|S (no owned list).',
};

type CardState = { state: 'connected' | 'disconnected' | 'reconnect' | 'unlinked' | 'unavailable'; identity?: string; warning?: string; noConfigure?: boolean };
type StoreCardProps = CardState & {
  store: Store; count: number; unmatched: number; lastRun?: SyncRun; stage?: SyncRun; busy: boolean; ready: boolean;
  onSync: () => void; onConfigure: () => void; wishlist?: { on: boolean; onChange: (on: boolean) => void };
};

const STATE_LABEL: Record<CardState['state'], string> = { connected: 'Connected', disconnected: 'Not connected', reconnect: 'Sign-in expired — reconnect', unlinked: 'Not connected', unavailable: 'Not set up' };

// One card per store: status, last sync, store options and the one action that fits the state.
function StoreCard({ store, state, identity, warning, noConfigure, count, unmatched, lastRun, stage, busy, ready, onSync, onConfigure, wishlist }: StoreCardProps) {
  const name = STORE_NAME[store];
  const connected = state === 'connected';
  const failed = lastRun?.status === 'failed';
  return <article className={`integration-card is-${state}`}>
    <div className="integration-head"><span className={`integration-logo ${store}`}><ProviderIcon provider={store === 'psn' ? 'playstation' : store} size={24} /></span>
      <div className="integration-heading"><h2>{name}</h2><span className={`connection-state ${connected ? 'is-connected' : ''}`}><i />{STATE_LABEL[state]}</span></div></div>
    <div className="integration-body"><p>{STORE_BLURB[store]}</p>
      {identity && <small>{identity}</small>}{warning && <small className="inline-error">{warning}</small>}
      {connected && <>
        <small className="sync-last">{failed ? 'Last sync failed' : lastRun ? `Synced ${syncedAgo(Date.parse(lastRun.finished_at ?? lastRun.started_at))}` : 'Not synced yet'}{count ? ` · ${count} in your library` : ''}</small>
        {stage && <small className="sync-stage" role="status">{progressText(stage).replace(`${name}: `, '')}</small>}
        {lastRun?.error_message && <small className="inline-error">{lastRun.error_message}</small>}
        {lastRun && !failed && <RunNotes run={lastRun} store={store} />}
        {unmatched > 0 && <button className="link-button" onClick={() => document.getElementById('unmatched-titles')?.scrollIntoView?.({ behavior: 'smooth' })}>
          {unmatched} {unmatched === 1 ? 'needs' : 'need'} a match</button>}
      </>}
      {wishlist && <label className="wishlist-toggle switch-row"><input type="checkbox" checked={wishlist.on} onChange={e => wishlist.onChange(e.target.checked)} /> Import Steam wishlist</label>}</div>
    <div className="integration-actions">
      {connected && <button className="button button-primary" onClick={onSync} disabled={busy || !ready}>{busy ? <><LoaderCircle className="spin" size={15} /> Syncing…</> : <><RefreshCw size={15} /> Sync now</>}
        {' '}<span className="sr-only">{name}</span></button>}
      {state === 'unlinked' && (store === 'xbox' ? <a className="button button-primary" href="/api/auth/xbox/login?link=1">Link Xbox</a> : <Link className="button button-primary" to="/account">Link Steam</Link>)}
      {state === 'reconnect' && noConfigure && <a className="button button-primary" href="/api/auth/xbox/login?link=1"><Settings2 size={15} /> Reconnect <span className="sr-only">{name}</span></a>}
      {(state === 'disconnected' || (state === 'reconnect' && !noConfigure) || (connected && !noConfigure)) && <button className={`button ${connected ? 'button-secondary' : 'button-primary'}`} onClick={onConfigure}>
        <Settings2 size={15} /> {state === 'reconnect' ? 'Reconnect' : state === 'disconnected' ? 'Connect' : 'Configure'}{' '}<span className="sr-only">{name}</span></button>}
    </div>
  </article>;
}

function IntegrationModal({ name, statuses, onClose, onSaved }: { name: IntegrationName; statuses: IntegrationStatuses | null; onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  if (name === 'psn') return <PsnModal configured={!!statuses?.psn?.configured} onClose={onClose} onSaved={onSaved} />;
  if (name === 'nintendo') return <NintendoModal configured={!!statuses?.nintendo?.configured} onClose={onClose} onSaved={onSaved} />;
  if (name === 'gog') return <GogModal configured={!!statuses?.gog?.configured} loginUrl={statuses?.gog?.login_url} onClose={onClose} onSaved={onSaved} />;
  return <SteamIdModal configured={!!statuses?.steam.configured} onClose={onClose} onSaved={onSaved} />;
}

function SteamIdModal({ configured, onClose, onSaved }: { configured: boolean; onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  const [steamId, setSteamId] = useState('');
  const { busy, error, run } = useAction();
  function saveAndTest() {
    void run(async () => {
      if (!configured && !/^\d{17}$/.test(steamId.trim())) throw new Error('Enter your 17-digit SteamID64.');
      if (steamId.trim()) await api.saveSteam(steamId.trim());
      const result = await api.testSteam();
      await onSaved(`Connected as ${result.persona_name}.`);
    }, 'Could not save or test the connection');
  }
  return <Modal label="Connect Steam" className="credentials-modal" onClose={onClose}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">INTEGRATION SETUP</div><h2>Connect Steam</h2>
    <p className="modal-intro">This server has no sign-in, so enter your SteamID yourself. The Steam Web API key is set on the server.</p>
    <label className="field-label">SteamID64<input autoComplete="off" inputMode="numeric" value={steamId} onChange={e => setSteamId(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : '17-digit SteamID64'} />
    </label><p className="help-text">Your Steam game details must be visible to the Steam Web API.</p>
    {error && <Notice kind="error">{error}</Notice>}
    <div className="modal-actions"><button className="button button-secondary" onClick={onClose}>Cancel</button>
      <button className="button button-primary" disabled={busy} onClick={saveAndTest}>{busy ? 'Saving & testing…' : 'Save & test connection'}</button></div>
  </Modal>;
}

function UnmatchedRow({ item, onMatched }: { item: UnmatchedItem; onMatched: () => Promise<void> }) {
  const [query, setQuery] = useState(item.title);
  const [results, setResults] = useState<GameSummary[]>([]);
  const { busy, error, run } = useAction();
  const search = () => run(async () => setResults((await api.searchIGDB(query.trim())).results), 'IGDB search failed');
  const choose = (game: GameSummary) => run(async () => { await api.matchItem(item.store, item.id, game.igdb_id); await onMatched(); }, 'Could not save match');
  // Suggestions for PlayStation titles load once the row scrolls into view (straight away without IntersectionObserver).
  const rowRef = useRef<HTMLElement>(null);
  const [candidates, setCandidates] = useState<GameSummary[] | null>(null);
  useEffect(() => {
    if (item.store !== 'psn') return;
    let stopped = false;
    const load = () => { api.psnCandidates(item.id).then(result => { if (!stopped) setCandidates((result.candidates ?? []).slice(0, 6)); }).catch(() => undefined); };
    const node = rowRef.current;
    if (typeof IntersectionObserver === 'undefined' || !node) { load(); return () => { stopped = true; }; }
    const observer = new IntersectionObserver(entries => { if (entries.some(entry => entry.isIntersecting)) { observer.disconnect(); load(); } });
    observer.observe(node);
    return () => { stopped = true; observer.disconnect(); };
  }, [item.store, item.id]);
  const markOther = () => run(async () => { await api.classifyItem(item.store, item.id, 'other'); await onMatched(); }, 'Could not classify item');
  const sourceNames: Record<string, string> = { purchased: 'Owned', played: 'Played', trophies: 'Trophies' };
  return <article ref={rowRef} className="unmatched-item"><div className="unmatched-title">
    {item.image && <img className="unmatched-thumb" src={item.image} alt="" loading="lazy" />}<div><strong>{item.title}</strong><small>
    {item.store === 'steam' ? `Steam App ${item.id}` : item.store === 'gog' ? `GOG product ${item.id}` : item.store === 'nintendo' ? `Nintendo title ${item.id}` : item.store === 'xbox' ? `Xbox title ${item.id}` : item.platforms.join(' · ') || 'PlayStation'}{item.playtime ? ` · ${(item.playtime / 60).toFixed(1)}h` : ''}
      </small></div><span className="unmatched-pills"><span className="pill">{STORE_NAME[item.store]}</span>{item.app_type !== 'game' && <span className="pill">
      {item.app_type === 'dlc' ? 'DLC' : item.app_type}</span>}{(item.sources ?? []).map(source => <span key={source} className="pill">{sourceNames[source] ?? source}
      </span>)}{item.psPlus && <span className="pill">PS Plus</span>}{item.trophy != null && <span className="pill pill-trophy"><Trophy size={11} aria-hidden="true" />
      {item.trophy}%</span>}</span></div><form className="unmatched-search" onSubmit={e => { e.preventDefault(); void search(); }}><input value={query} 
      onChange={e => setQuery(e.target.value)} aria-label={`Search IGDB for ${item.title}`} /><button className="button button-secondary" disabled={busy || !query.trim()}>
      <Search size={15} /> Find match</button><button type="button" className="button button-secondary" disabled={busy} 
      onClick={() => void markOther()}>Not a game / hide</button></form>{error && <p className="inline-error">{error}</p>}{item.store === 'psn' && candidates != null && (candidates.length > 0
    ? <div className="suggestions"><small>Suggestions</small><div className="match-results">
      {candidates.map(game => <button key={game.igdb_id} className="match-result" aria-label={`Match ${game.name}`} disabled={busy} onClick={() => void choose(game)}>
      <Cover game={game} small /><span>{game.name}<small>{game.release_date?.slice(0, 4) ?? `IGDB #${game.igdb_id}`}</small></span><Check size={15} /></button>)}</div></div>
    : <p className="suggestions-empty">No suggestions</p>)}{results.length > 0 && <div className="match-results">
      {results.map(game => <button key={game.igdb_id} className="match-result" disabled={busy} onClick={() => void choose(game)}><Cover game={game} small /><span>{game.name}
      <small>IGDB #{game.igdb_id}</small></span><Check size={15} /></button>)}</div>}</article>;
}

const SOURCE_LABEL: Record<string, string> = { purchased: 'Purchased list', played: 'Played list', trophies: 'Trophy list', achievements: 'Achievements', wishlist: 'Wishlist', 'title details': 'Xbox playtime and achievements' };

// What each store's sync summary shows: [summary key, label, show even when zero], joined with " · ".
type SummaryRow = [key: string, label: string, always: boolean];
const SUMMARY_ROWS: Record<Store, SummaryRow[]> = {
  steam: [['steam_items', 'entries', true], ['already_matched', 'already linked', true], ['matched_by_app_id', 'ID matches', true], ['matched_by_title', 'title matches', true],
    ['unmatched', 'unmatched', true], ['removed', 'removed', true], ['achievements_checked', 'games checked for achievements', false]],
  psn: [['psn_items', 'entries', true], ['already_matched', 'already linked', true], ['matched_by_store_id', 'ID matches', false], ['matched_by_platform_search', 'platform matches', false],
    ['matched_by_title', 'title matches', true], ['unmatched', 'unmatched', true], ['removed', 'removed', true], ['trophy_titles', 'trophy titles', false], ['linked_trophies', 'linked', false],
    ['ps_plus_unplayed', 'unplayed PS Plus games skipped', false], ['other_items', 'apps and demos ignored', false]],
  gog: [['gog_items', 'entries', true], ['already_matched', 'already linked', true], ['matched_by_gog_id', 'ID matches', true], ['matched_by_title', 'title matches', true],
    ['unmatched', 'unmatched', true], ['removed', 'removed', true], ['other_items', 'non-games ignored', false]],
  nintendo: [['nintendo_items', 'titles', true], ['already_matched', 'already linked', true], ['matched_by_platform_search', 'platform matches', false], ['matched_by_title', 'title matches', true],
    ['unmatched', 'unmatched', true], ['unnamed', 'without a name yet', false]],
  xbox: [['xbox_items', 'titles', true], ['already_matched', 'already linked', true], ['matched_by_platform_search', 'platform matches', false], ['matched_by_title', 'title matches', true],
    ['unmatched', 'unmatched', true], ['achievements_checked', 'read for achievements', false]],
};

function SyncRunRow({ run }: { run: SyncRun }) {
  const summary = run.summary as Record<string, number>;
  const store: Store = STORES.find(name => name === run.platform) ?? 'steam';
  const line = SUMMARY_ROWS[store].filter(([key, , always]) => always || summary[key]).map(([key, label]) => `${summary[key] ?? 0} ${label}`).join(' · ');
  return <div className="run-row"><div className={`run-status status-${run.status}`}><span />{run.status}</div><div className="run-description"><strong>
    {STORE_NAME[store]} sync #{run.id}</strong><small>{new Date(run.started_at).toLocaleString()}</small>
    {run.error_message && <small className="inline-error">{run.error_message}</small>}
    {run.status === 'completed' && <small>{line}</small>}
    {run.status === 'completed' && <RunNotes run={run} store={store} />}</div></div>;
}

function RunNotes({ run, store }: { run: SyncRun; store: Store }) {
  const { skipped_sources: skippedSources, ...rest } = run.summary ?? {};
  const summary = rest as Record<string, number>;
  return <>{run.summary.note && <small>{run.summary.note}</small>}
    {store === 'steam' && summary.wishlist_items !== undefined && <small>
      {summary.wishlist_items} wishlisted on Steam, {summary.wishlist_added ?? 0} added{summary.wishlist_unmatched ? ` · ${summary.wishlist_unmatched} not matched to IGDB` : ''}</small>}
    {(skippedSources ?? []).map(skipped => <small key={skipped.source} className="inline-warning">{SOURCE_LABEL[skipped.source] ?? skipped.source} unavailable: {skipped.error}</small>)}</>;
}
