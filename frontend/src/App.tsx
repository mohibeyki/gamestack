import { useCallback, useEffect, useState } from 'react';
import { BrowserRouter, Link, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { Cable, Check, Gamepad2, Library, LoaderCircle, RefreshCw, Repeat2, Search, Settings2, ShieldCheck, X } from 'lucide-react';
import { api, Card, GameSummary, IntegrationStatuses, SyncRun, UnmatchedSteamItem } from './api';
import { ProfileGate, useProfile } from './profiles';
import './style.css';
import { Cover, GameDetail } from './game';
import LibraryPage from './library';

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
  return <header className="app-header">
    <Link to="/" className="brand"><span className="brand-mark"><Gamepad2 size={20} /></span><span className="brand-name">gamestack</span></Link>
    <nav aria-label="Main navigation">
      <Link className={location === '/' ? 'active' : ''} aria-current={location === '/' ? 'page' : undefined} to="/"><Library size={18} />Library</Link>
      <Link className={location.startsWith('/sync') ? 'active' : ''} aria-current={location.startsWith('/sync') ? 'page' : undefined} to="/sync"><Cable size={18} />Sync</Link>
    </nav>
    <button className="profile-switch" onClick={switchProfile} title="Switch profile" aria-label={`Playing as ${profile.name}. Switch profile`}><span className="profile-dot" aria-hidden="true">{profile.name.slice(0, 1).toUpperCase()}</span><b className="badge-name">{profile.name}</b><Repeat2 size={14} aria-hidden="true" /></button>
  </header>;
}

function NotFound() { return <div className="page-loading"><h1>Page not found</h1><Link to="/">Back to library</Link></div>; }

export default function App() {
  return <ProfileGate><Workspace /></ProfileGate>;
}

function Workspace() {
  return <BrowserRouter><Navigation /><Routes><Route path="/" element={<LibraryPage />} /><Route path="/sync" element={<SyncPage />} /><Route path="/games/:id" element={<DetailRoute />} /><Route path="*" element={<NotFound />} /></Routes></BrowserRouter>;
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
  return <main className="page"><button className="button button-secondary" onClick={() => navigate(-1)}>← Back</button><h1>{data.game.name}</h1>{card ? <GameDetail card={card} onClose={() => navigate(-1)} onSaved={async () => { setData(await api.gameDetail(Number(id))); }} /> : <p>This game is not in your library.</p>}</main>;
}
