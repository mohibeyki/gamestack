import { useCallback, useEffect, useRef, useState } from 'react';
import { BrowserRouter, Link, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { Award, BarChart3, Cable, CalendarClock, Check, Download, Gamepad2, Library, LoaderCircle, RefreshCw, Repeat2, Search, Settings2, ShieldCheck, Trophy, X } from 'lucide-react';
import { api, downloadExport, Card, GameSummary, IntegrationStatuses, SyncRun } from './api';
import { ProfileGate, useProfile } from './profiles';
import './style.css';
import { Cover, GameDetail } from './game';
import AchievementsPage from './achievements';
import LibraryPage from './library';
import StatsPage from './stats';
import ReviewPage from './review';
import UpcomingPage from './upcoming';

type IntegrationName = 'steam' | 'igdb' | 'psn' | 'gog';
type Store = 'steam' | 'psn' | 'gog';
const STORE_NAME: Record<Store, string> = { steam: 'Steam', psn: 'PlayStation', gog: 'GOG' };
type UnmatchedItem = { store: Store; id: string; title: string; app_type: string; platforms: string[]; playtime?: number | null; image?: string | null; sources?: string[]; psPlus?: boolean; trophy?: number | null };

// Polls one in-flight sync run until it finishes; there is at most one poller per store.
function useRunPoller(runId: number | null, onDone: (status: string) => void) {
  const done = useRef(onDone);
  done.current = onDone;
  useEffect(() => {
    if (runId == null) return;
    let stopped = false;
    const poll = async () => {
      try {
        const run = await api.syncRun(runId);
        if (!stopped && (run.status === 'completed' || run.status === 'failed')) { stopped = true; done.current(run.status); }
      } catch { /* transient poll error; retry */ }
    };
    const timer = window.setInterval(() => void poll(), 1800);
    void poll();
    return () => { stopped = true; window.clearInterval(timer); };
  }, [runId]);
}

function expiryHint(expiresAt?: string | null): string | null {
  if (!expiresAt) return null;
  const days = Math.ceil((new Date(expiresAt).getTime() - Date.now()) / 86400000);
  if (Number.isNaN(days) || days > 14) return null;
  return days <= 0 ? 'Sign-in has expired' : `Sign-in expires in ${days} day${days === 1 ? '' : 's'}`;
}

function SyncPage() {
  const [statuses, setStatuses] = useState<IntegrationStatuses | null>(null);
  const [runs, setRuns] = useState<SyncRun[]>([]);
  const [unmatched, setUnmatched] = useState<UnmatchedItem[]>([]);
  const [counts, setCounts] = useState<Record<Store, number>>({ steam: 0, psn: 0, gog: 0 });
  const [modal, setModal] = useState<IntegrationName | null>(null);
  const [activeRun, setActiveRun] = useState<Record<Store, number | null>>({ steam: null, psn: null, gog: null });
  const [busy, setBusy] = useState<Record<Store, boolean>>({ steam: false, psn: false, gog: false });
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const reload = useCallback(async () => {
    try {
      const [status, history, steamQueue, steamItems, psnQueue, psnItems, gogQueue, gogItems] = await Promise.all([api.integrations(), api.syncRuns(), api.unmatched(), api.steamItems(), api.psnUnmatched(), api.psnItems(), api.gogUnmatched(), api.gogItems()]);
      setStatuses(status); setRuns(history.runs); setCounts({ steam: steamItems.items.length, psn: psnItems.items.length, gog: gogItems.items.length });
      setUnmatched([
        ...steamQueue.items.map(item => ({ store: 'steam' as const, id: item.app_id, title: item.title, app_type: item.app_type, platforms: [], playtime: item.playtime_forever })),
        ...psnQueue.items.map(item => ({ store: 'psn' as const, id: item.title_id, title: item.title, app_type: item.app_type, platforms: item.platforms ?? [], playtime: item.playtime_forever, image: item.image_url, sources: item.sources, psPlus: item.ps_plus, trophy: item.trophy_progress })),
        ...gogQueue.items.map(item => ({ store: 'gog' as const, id: item.product_id, title: item.title, app_type: item.app_type, platforms: [], image: item.image_url })),
      ]);
      // Pick a sync that is still running (e.g. after a page reload) back up so its result is reported.
      for (const store of ['steam', 'psn', 'gog'] as const) {
        const inFlight = history.runs.find(run => run.platform === store && (run.status === 'queued' || run.status === 'running'));
        if (inFlight) { setActiveRun(current => current[store] == null ? { ...current, [store]: inFlight.id } : current); setBusy(current => ({ ...current, [store]: true })); }
      }
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not load sync status'); }
  }, []);
  useEffect(() => { void reload(); }, [reload]);
  const finished = (store: Store) => (status: string) => {
    setBusy(current => ({ ...current, [store]: false })); setActiveRun(current => ({ ...current, [store]: null }));
    setNotice(status === 'completed' ? `${STORE_NAME[store]} sync completed.` : `${STORE_NAME[store]} sync failed. See details below.`); void reload();
  };
  useRunPoller(activeRun.steam, finished('steam'));
  useRunPoller(activeRun.psn, finished('psn'));
  useRunPoller(activeRun.gog, finished('gog'));
  async function startSync(store: Store) {
    setBusy(current => ({ ...current, [store]: true })); setError(''); setNotice('');
    try { const run = await ({ steam: api.startSteamSync, psn: api.startPSNSync, gog: api.startGOGSync })[store](); setActiveRun(current => ({ ...current, [store]: run.id })); }
    catch (e) { setBusy(current => ({ ...current, [store]: false })); setError(e instanceof Error ? e.message : 'Could not start sync'); }
  }
  async function setWishlist(on: boolean) {
    setError('');
    try { await api.setSteamSettings({ import_wishlist: on }); setStatuses(current => current && { ...current, steam: { ...current.steam, import_wishlist: on } }); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not save the setting'); }
  }
  const igdbReady = !!statuses?.igdb.configured;
  const ready: Record<Store, boolean> = { steam: igdbReady && !!statuses?.steam.configured, psn: igdbReady && !!statuses?.psn?.configured, gog: igdbReady && !!statuses?.gog?.configured };
  const total = counts.steam + counts.psn + counts.gog;
  return <main className="page sync-page">
    <div className="page-title-row"><div><div className="eyebrow">EVERYTHING IN ONE PLACE</div><h1>Connections</h1><p className="subheading">Bring your games together. Sync on your terms.</p></div><span className="privacy-note"><ShieldCheck size={16} /> Credentials are encrypted on the server</span></div>
    {error && <div className="notice notice-error"><span>{error}</span><button onClick={() => setError('')}><X size={16} /></button></div>}
    {notice && <div className="notice notice-success"><Check size={17} />{notice}<button onClick={() => setNotice('')}><X size={16} /></button></div>}
    <div className="sync-overview" aria-label="Sync overview">
      <div><span>Library entries</span><strong>{statuses ? total : '—'}</strong><small>Stored in your library</small></div>
      <div><span>Needs a match</span><strong>{statuses ? unmatched.length : '—'}</strong><small>Ready for your review</small></div>
      <div><span>Recent syncs</span><strong>{statuses ? runs.length : '—'}</strong><small>Recorded sync attempts</small></div>
    </div>
    <div className="section-title"><div><h2>Your integrations</h2><p>A game catalog and your stores, connected.</p></div></div>
    <section className="integration-grid">
      <IntegrationCard title="IGDB" description="Canonical game catalog, title search, and metadata." connected={!!statuses?.igdb.configured} onConfigure={() => setModal('igdb')} />
      <IntegrationCard title="Steam" description="Owned games, playtime, and last-played data." connected={!!statuses?.steam.configured} hint={statuses?.steam.steam_id_hint ? `SteamID ${statuses.steam.steam_id_hint}` : undefined} onConfigure={() => setModal('steam')} />
      <IntegrationCard title="PlayStation" description="Owned and played games, playtime and trophies, PS3 to PS5 (unofficial API)." connected={!!statuses?.psn?.configured} needsReconnect={!!statuses?.psn?.needs_reconnect} hint={statuses?.psn?.online_id ? `Signed in as ${statuses.psn.online_id}` : undefined} warning={statuses?.psn?.configured && !statuses.psn.needs_reconnect ? expiryHint(statuses.psn.expires_at) ?? undefined : undefined} onConfigure={() => setModal('psn')} />
      <IntegrationCard title="GOG" description="Owned games and titles (unofficial API; no playtime)." connected={!!statuses?.gog?.configured} needsReconnect={!!statuses?.gog?.needs_reconnect} hint={statuses?.gog?.username ? `Signed in as ${statuses.gog.username}` : undefined} onConfigure={() => setModal('gog')} />
    </section>
    {(['steam', 'psn', 'gog'] as const).map(store => <SyncPanel key={store} store={store} count={counts[store]} busy={busy[store]} ready={ready[store]} onSync={() => void startSync(store)} wishlist={store === 'steam' && statuses?.steam.configured ? { on: statuses.steam.import_wishlist !== false, onChange: on => void setWishlist(on) } : undefined} />)}
    {statuses && (!igdbReady || (!statuses.steam.configured && !statuses.psn?.configured && !statuses.gog?.configured)) && <div className="notice notice-info">{!igdbReady ? 'Connect IGDB first: it is how synced games are matched to your library.' : (statuses.psn?.needs_reconnect || statuses.gog?.needs_reconnect) && !statuses.steam.configured ? `Your ${statuses.psn?.needs_reconnect ? 'PlayStation' : 'GOG'} sign-in has expired. Reconnect it to sync again.` : 'Connect Steam, PlayStation or GOG to start syncing.'}</div>}
    <section className="sync-section"><div className="section-title"><div><h2>Unmatched titles</h2><p>Choose an IGDB game for each title. A successful match adds it to your library.</p></div><span className="count-badge">{unmatched.length}</span></div>
      {unmatched.length ? <div className="unmatched-list">{unmatched.map(item => <UnmatchedRow key={`${item.store}:${item.id}`} item={item} onMatched={reload} />)}</div> : <div className="empty-state"><Check size={20} /><span>No unmatched main games or DLC.</span></div>}
    </section>
    <section className="sync-section"><div className="section-title"><div><h2>Recent syncs</h2><p>Previous sync results.</p></div></div>
      {runs.length ? <div className="run-list">{runs.map(run => <SyncRunRow key={run.id} run={run} />)}</div> : <div className="empty-state">No syncs yet.</div>}
    </section>
    <ExportSection />
    {modal && <IntegrationModal name={modal} onClose={() => setModal(null)} onSaved={async msg => { setModal(null); setNotice(msg); await reload(); }} />}
  </main>;
}

function ExportSection() {
  const [busy, setBusy] = useState<'json' | 'csv' | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  async function save(format: 'json' | 'csv') {
    setBusy(format); setMessage(null);
    try { setMessage({ ok: true, text: `Saved ${await downloadExport(format)}.` }); }
    catch (e) { setMessage({ ok: false, text: e instanceof Error ? e.message : 'Export failed' }); }
    finally { setBusy(null); }
  }
  return <section className="sync-section"><div className="section-title"><div><h2>Export library</h2><p>Download this profile's games, statuses, ratings, notes and store progress as a portable copy (not a full backup). Connections and credentials are never included.</p></div></div>
    <div className="export-actions">
      <button className="button button-secondary" onClick={() => void save('json')} disabled={busy !== null}>{busy === 'json' ? <LoaderCircle className="spin" size={16} /> : <Download size={16} />} Export JSON</button>
      <button className="button button-secondary" onClick={() => void save('csv')} disabled={busy !== null}>{busy === 'csv' ? <LoaderCircle className="spin" size={16} /> : <Download size={16} />} Export CSV</button>
    </div>
    {message && <div className={`notice ${message.ok ? 'notice-success' : 'notice-error'}`} role="status">{message.text}</div>}
  </section>;
}

function SyncPanel({ store, count, busy, ready, onSync, wishlist }: { store: Store; count: number; busy: boolean; ready: boolean; onSync: () => void; wishlist?: { on: boolean; onChange: (on: boolean) => void } }) {
  const name = STORE_NAME[store];
  return <section className="sync-action-panel"><div><h2>{name} library</h2><p>{count ? `${count} ${count === 1 ? 'title' : 'titles'} imported.` : `Not synced yet.`} {store === 'gog' ? 'Syncing refreshes your owned games and matches new ones to IGDB.' : 'Syncing refreshes playtime and matches new games to IGDB.'}</p>{wishlist && <label className="wishlist-toggle switch-row"><input type="checkbox" checked={wishlist.on} onChange={e => wishlist.onChange(e.target.checked)} /> Import Steam wishlist</label>}</div><button className="button button-primary" onClick={onSync} disabled={busy || !ready}>{busy ? <><LoaderCircle className="spin" size={16} /> Syncing {name}…</> : <><RefreshCw size={16} /> Sync {name} now</>}</button></section>;
}

function IntegrationCard({ title, description, connected, needsReconnect, hint, warning, onConfigure }: { title: string; description: string; connected: boolean; needsReconnect?: boolean; hint?: string; warning?: string; onConfigure: () => void }) {
  return <article className="integration-card"><div className={`integration-logo ${title === 'PlayStation' ? 'psn' : title.toLowerCase()}`}>{title === 'Steam' ? 'S' : title === 'PlayStation' ? 'PS' : title === 'GOG' ? 'GOG' : 'IG'}</div><div className="integration-body"><div className="integration-heading"><h2>{title}</h2><span className={`connection-state ${connected && !needsReconnect ? 'is-connected' : ''}`}><i />{needsReconnect ? 'Sign-in expired — reconnect' : connected ? 'Connected' : 'Not connected'}</span></div><p>{description}</p>{hint && <small>{hint}</small>}{warning && <small className="inline-error">{warning}</small>}</div><button className="button button-secondary" onClick={onConfigure}><Settings2 size={15} /> {needsReconnect ? 'Reconnect' : 'Configure'}</button></article>;
}

function PSNModal({ onClose, onSaved }: { onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  const [npsso, setNpsso] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [configured, setConfigured] = useState(false);
  useEffect(() => { api.integrations().then(s => setConfigured(!!s.psn?.configured)).catch(() => undefined); }, []);
  async function connect() {
    if (!npsso.trim()) { setError('Paste your NPSSO code first.'); return; }
    setBusy(true); setError(''); setMessage('');
    try {
      await api.savePSN(npsso.trim());
      const result = await api.testPSN();
      const successMessage = result.online_id ? `Connected to PlayStation as ${result.online_id}.` : 'Connected to PlayStation.';
      setMessage(successMessage);
      await onSaved(successMessage);
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not connect to PlayStation'); }
    finally { setBusy(false); }
  }
  async function disconnect() {
    setBusy(true); setError('');
    try { await api.disconnectPSN(); await onSaved('PlayStation disconnected.'); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not disconnect'); }
    finally { setBusy(false); }
  }
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}><section className="modal credentials-modal">
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">INTEGRATION SETUP</div><h2>Connect PlayStation</h2>
    <p className="modal-intro">PlayStation has no public sign-in for apps, so you hand Gamestack a one-time code from your own browser session.</p>
    <ol className="help-text">
      <li>Sign in at <a href="https://www.playstation.com" target="_blank" rel="noreferrer">playstation.com</a> in this browser.</li>
      <li>Then open <a href="https://ca.account.sony.com/api/v1/ssocookie" target="_blank" rel="noreferrer">ca.account.sony.com/api/v1/ssocookie</a>.</li>
      <li>Copy the <code>npsso</code> value (pasting the whole page text is fine) and paste it below.</li>
    </ol>
    <label className="field-label">NPSSO code<input type="password" autoComplete="new-password" value={npsso} onChange={e => setNpsso(e.target.value)} placeholder={configured ? 'Connected; paste a new code to reconnect' : 'Paste NPSSO'} /></label>
    <p className="help-text">Gamestack swaps the code for an expiring sign-in and does not keep the NPSSO itself, so you will need to reconnect from time to time. This uses an unofficial PlayStation API that may stop working.</p>
    {error && <div className="notice notice-error">{error}</div>}{message && <div className="notice notice-success">{message}</div>}
    <div className="modal-actions">{configured && <button className="button button-secondary" disabled={busy} onClick={() => void disconnect()}>Disconnect</button>}<button className="button button-secondary" onClick={onClose}>Cancel</button><button className="button button-primary" disabled={busy} onClick={() => void connect()}>{busy ? 'Connecting…' : 'Connect & test'}</button></div>
  </section></div>;
}

function GOGModal({ onClose, onSaved }: { onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [configured, setConfigured] = useState(false);
  const [loginUrl, setLoginUrl] = useState<string | null>(null);
  useEffect(() => { api.integrations().then(s => { setConfigured(!!s.gog?.configured); setLoginUrl(s.gog?.login_url ?? null); }).catch(() => undefined); }, []);
  async function connect() {
    if (!code.trim()) { setError('Paste the code or the redirect URL first.'); return; }
    setBusy(true); setError(''); setMessage('');
    try {
      await api.saveGOG(code.trim());
      const result = await api.testGOG();
      const successMessage = result.username ? `Connected to GOG as ${result.username}.` : 'Connected to GOG.';
      setMessage(successMessage);
      await onSaved(successMessage);
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not connect to GOG'); }
    finally { setBusy(false); }
  }
  async function disconnect() {
    setBusy(true); setError('');
    try { await api.disconnectGOG(); await onSaved('GOG disconnected.'); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not disconnect'); }
    finally { setBusy(false); }
  }
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}><section className="modal credentials-modal">
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">INTEGRATION SETUP</div><h2>Connect GOG</h2>
    <p className="modal-intro">GOG has no public API for apps, so you sign in on GOG's own page and hand Gamestack the one-time code it ends with.</p>
    <ol className="help-text">
      <li>Open {loginUrl ? <a href={loginUrl} target="_blank" rel="noreferrer">the GOG sign-in page</a> : 'the GOG sign-in page'} and log in.</li>
      <li>You land on a mostly blank page. Copy its address (or just the value after <code>code=</code>).</li>
      <li>Paste it below.</li>
    </ol>
    <label className="field-label">Code or redirect URL<input type="password" autoComplete="new-password" value={code} onChange={e => setCode(e.target.value)} placeholder={configured ? 'Connected; paste a new code to reconnect' : 'Paste code or URL'} /></label>
    <p className="help-text">Gamestack swaps the code for a sign-in and does not keep the code itself. Only your owned games and their titles are synced. This uses GOG's unofficial Galaxy sign-in, which may stop working.</p>
    {error && <div className="notice notice-error">{error}</div>}{message && <div className="notice notice-success">{message}</div>}
    <div className="modal-actions">{configured && <button className="button button-secondary" disabled={busy} onClick={() => void disconnect()}>Disconnect</button>}<button className="button button-secondary" onClick={onClose}>Cancel</button><button className="button button-primary" disabled={busy} onClick={() => void connect()}>{busy ? 'Connecting…' : 'Connect & test'}</button></div>
  </section></div>;
}

function IntegrationModal({ name, onClose, onSaved }: { name: IntegrationName; onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  if (name === 'psn') return <PSNModal onClose={onClose} onSaved={onSaved} />;
  if (name === 'gog') return <GOGModal onClose={onClose} onSaved={onSaved} />;
  return <CredentialsModal name={name} onClose={onClose} onSaved={onSaved} />;
}

function CredentialsModal({ name, onClose, onSaved }: { name: 'steam' | 'igdb'; onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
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

function UnmatchedRow({ item, onMatched }: { item: UnmatchedItem; onMatched: () => Promise<void> }) {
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
    try { await ({ steam: api.matchSteam, psn: api.matchPSN, gog: api.matchGOG })[item.store](item.id, game.igdb_id); await onMatched(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not save match'); }
    finally { setBusy(false); }
  }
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
  async function markOther() {
    setBusy(true); setError('');
    try { await ({ steam: api.classifySteam, psn: api.classifyPSN, gog: api.classifyGOG })[item.store](item.id, 'other'); await onMatched(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not classify item'); }
    finally { setBusy(false); }
  }
  const sourceNames: Record<string, string> = { purchased: 'Owned', played: 'Played', trophies: 'Trophies' };
  return <article ref={rowRef} className="unmatched-item"><div className="unmatched-title">{item.image && <img className="unmatched-thumb" src={item.image} alt="" loading="lazy" />}<div><strong>{item.title}</strong><small>{item.store === 'steam' ? `Steam App ${item.id}` : item.store === 'gog' ? `GOG product ${item.id}` : item.platforms.join(' · ') || 'PlayStation'}{item.playtime ? ` · ${(item.playtime / 60).toFixed(1)}h` : ''}</small></div><span className="unmatched-pills"><span className="pill">{STORE_NAME[item.store]}</span>{item.app_type !== 'game' && <span className="pill">{item.app_type === 'dlc' ? 'DLC' : item.app_type}</span>}{(item.sources ?? []).map(source => <span key={source} className="pill">{sourceNames[source] ?? source}</span>)}{item.psPlus && <span className="pill">PS Plus</span>}{item.trophy != null && <span className="pill pill-trophy"><Trophy size={11} aria-hidden="true" />{item.trophy}%</span>}</span></div><form className="unmatched-search" onSubmit={e => { e.preventDefault(); void search(); }}><input value={query} onChange={e => setQuery(e.target.value)} aria-label={`Search IGDB for ${item.title}`} /><button className="button button-secondary" disabled={busy || !query.trim()}><Search size={15} /> Find match</button><button type="button" className="button button-secondary" disabled={busy} onClick={() => void markOther()}>Not a game / hide</button></form>{error && <p className="inline-error">{error}</p>}{item.store === 'psn' && candidates != null && (candidates.length > 0
    ? <div className="suggestions"><small>Suggestions</small><div className="match-results">{candidates.map(game => <button key={game.igdb_id} className="match-result" aria-label={`Match ${game.name}`} disabled={busy} onClick={() => void choose(game)}><Cover game={game} small /><span>{game.name}<small>{game.release_date?.slice(0, 4) ?? `IGDB #${game.igdb_id}`}</small></span><Check size={15} /></button>)}</div></div>
    : <p className="suggestions-empty">No suggestions</p>)}{results.length > 0 && <div className="match-results">{results.map(game => <button key={game.igdb_id} className="match-result" disabled={busy} onClick={() => void choose(game)}><Cover game={game} small /><span>{game.name}<small>IGDB #{game.igdb_id}</small></span><Check size={15} /></button>)}</div>}</article>;
}

const SOURCE_LABEL: Record<string, string> = { purchased: 'Purchased list', played: 'Played list', trophies: 'Trophy list', achievements: 'Achievements', wishlist: 'Wishlist' };

function SyncRunRow({ run }: { run: SyncRun }) {
  const { skipped_sources: skippedSources, ...rest } = run.summary ?? {};
  const summary = rest as Record<string, number>;
  return <div className="run-row"><div className={`run-status status-${run.status}`}><span />{run.status}</div><div className="run-description"><strong>{STORE_NAME[run.platform as Store] ?? 'Steam'} sync #{run.id}</strong><small>{new Date(run.started_at).toLocaleString()}</small>{run.error_message && <small className="inline-error">{run.error_message}</small>}{run.status === 'completed' && (run.platform === 'gog' ? <small>{summary.gog_items ?? 0} entries · {summary.already_matched ?? 0} already linked · {summary.matched_by_gog_id ?? 0} ID matches · {summary.matched_by_title ?? 0} title matches · {summary.unmatched ?? 0} unmatched · {summary.removed ?? 0} removed{summary.other_items ? ` · ${summary.other_items} non-games ignored` : ''}</small> : run.platform === 'psn' ? <small>{summary.psn_items ?? 0} entries · {summary.already_matched ?? 0} already linked{summary.matched_by_store_id ? ` · ${summary.matched_by_store_id} ID matches` : ''}{summary.matched_by_platform_search ? ` · ${summary.matched_by_platform_search} platform matches` : ''} · {summary.matched_by_title ?? 0} title matches · {summary.unmatched ?? 0} unmatched · {summary.removed ?? 0} removed{summary.trophy_titles ? ` · ${summary.trophy_titles} trophy titles` : ''}{summary.linked_trophies ? ` · ${summary.linked_trophies} linked` : ''}{summary.ps_plus_unplayed ? ` · ${summary.ps_plus_unplayed} unplayed PS Plus games skipped` : ''}{summary.other_items ? ` · ${summary.other_items} apps and demos ignored` : ''}</small> : <small>{summary.steam_items ?? 0} entries · {summary.already_matched ?? 0} already linked · {summary.matched_by_app_id ?? 0} ID matches · {summary.matched_by_title ?? 0} title matches · {summary.unmatched ?? 0} unmatched · {summary.removed ?? 0} removed{summary.achievements_checked ? ` · ${summary.achievements_checked} games checked for achievements` : ''}</small>)}{run.status === 'completed' && run.platform === 'steam' && summary.wishlist_items !== undefined && <small>{summary.wishlist_items} wishlisted on Steam, {summary.wishlist_added ?? 0} added{summary.wishlist_unmatched ? ` · ${summary.wishlist_unmatched} not matched to IGDB` : ''}</small>}{(skippedSources ?? []).map(skipped => <small key={skipped.source} className="inline-warning">{SOURCE_LABEL[skipped.source] ?? skipped.source} unavailable: {skipped.error}</small>)}</div></div>;
}

function Navigation() {
  const location = useLocation().pathname;
  const { profile, switchProfile } = useProfile();
  return <header className="app-header">
    <Link to="/" className="brand"><span className="brand-mark"><Gamepad2 size={20} /></span><span className="brand-name">gamestack</span></Link>
    <nav aria-label="Main navigation">
      <Link className={location === '/' ? 'active' : ''} aria-current={location === '/' ? 'page' : undefined} to="/"><Library size={18} /><span className="nav-label">Library</span></Link>
      <Link className={location.startsWith('/upcoming') ? 'active' : ''} aria-current={location.startsWith('/upcoming') ? 'page' : undefined} to="/upcoming"><CalendarClock size={18} /><span className="nav-label">Upcoming</span></Link>
      <Link className={location.startsWith('/stats') ? 'active' : ''} aria-current={location.startsWith('/stats') ? 'page' : undefined} to="/stats"><BarChart3 size={18} /><span className="nav-label">Stats</span></Link>
      <Link className={location.startsWith('/achievements') ? 'active' : ''} aria-current={location.startsWith('/achievements') ? 'page' : undefined} to="/achievements"><Award size={18} /><span className="nav-label">Achievements</span></Link>
      <Link className={location.startsWith('/sync') ? 'active' : ''} aria-current={location.startsWith('/sync') ? 'page' : undefined} to="/sync"><Cable size={18} /><span className="nav-label">Sync</span></Link>
    </nav>
    <button className="profile-switch" onClick={switchProfile} title="Switch profile" aria-label={`Playing as ${profile.name}. Switch profile`}><span className="profile-dot" aria-hidden="true">{profile.name.slice(0, 1).toUpperCase()}</span><b className="badge-name">{profile.name}</b><Repeat2 size={14} aria-hidden="true" /></button>
  </header>;
}

function NotFound() { return <main className="page"><div className="library-empty"><Gamepad2 size={34} aria-hidden="true" /><h2>Page not found</h2><p>This page doesn't exist. Your games are all still in the library.</p><Link className="button button-primary" to="/">Back to library</Link></div></main>; }

export default function App() {
  return <ProfileGate><Workspace /></ProfileGate>;
}

function Workspace() {
  return <BrowserRouter><Navigation /><Routes><Route path="/" element={<LibraryPage />} /><Route path="/upcoming" element={<UpcomingPage />} /><Route path="/stats" element={<StatsPage />} /><Route path="/stats/review" element={<ReviewPage />} /><Route path="/stats/review/:year" element={<ReviewPage />} /><Route path="/achievements" element={<AchievementsPage />} /><Route path="/sync" element={<SyncPage />} /><Route path="/games/:id" element={<DetailRoute />} /><Route path="*" element={<NotFound />} /></Routes></BrowserRouter>;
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
