import { ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import { Check, Download, LoaderCircle, RefreshCw, Search, Settings2, ShieldCheck, Trophy, X } from 'lucide-react';
import { api, downloadExport, GameSummary, IntegrationStatuses, Store, SyncRun } from './api';
import { daysUntil, errorText, STORE_NAME } from './format';
import { useAuth } from './auth';
import { Cover } from './game';
import { useAction } from './hooks';
import { Modal } from './modal';
import { progressText, useSyncActivity } from './syncactivity';
import { Notice, StatTile } from './ui';

type IntegrationName = 'steam' | 'igdb' | 'psn' | 'gog';
type UnmatchedItem = { store: Store; id: string; title: string; app_type: string; platforms: string[]; playtime?: number | null; image?: string | null; sources?: string[]; psPlus?: boolean; trophy?: number | null };

function expiryHint(expiresAt?: string | null): string | null {
  const days = daysUntil(expiresAt);
  if (days == null || days > 14) return null;
  return days <= 0 ? 'Sign-in has expired' : `Sign-in expires in ${days} day${days === 1 ? '' : 's'}`;
}

// What to do first when nothing can sync yet, or null when at least one store is connected.
function setupHint(statuses: IntegrationStatuses): string | null {
  if (!statuses.igdb.configured) return 'Connect IGDB first: it is how synced games are matched to your library.';
  const { steam, psn, gog } = statuses;
  if (steam.configured || psn?.configured || gog?.configured) return null;
  if (psn?.needs_reconnect || gog?.needs_reconnect) return `Your ${psn?.needs_reconnect ? 'PlayStation' : 'GOG'} sign-in has expired. Reconnect it to sync again.`;
  return 'Connect Steam, PlayStation or GOG to start syncing.';
}

export default function SyncPage() {
  const { running: activeRuns, check: checkSyncs } = useSyncActivity();
  const [statuses, setStatuses] = useState<IntegrationStatuses | null>(null);
  const [runs, setRuns] = useState<SyncRun[]>([]);
  const [unmatched, setUnmatched] = useState<UnmatchedItem[]>([]);
  const [counts, setCounts] = useState<Record<Store, number>>({ steam: 0, psn: 0, gog: 0 });
  const [modal, setModal] = useState<IntegrationName | null>(null);
  // The sync run being watched for each store, and the store whose sync request is on its way.
  const [watching, setWatching] = useState<Record<Store, number | null>>({ steam: null, psn: null, gog: null });
  const [starting, setStarting] = useState<Store | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const reload = useCallback(async () => {
    try {
      const [status, history, steamQueue, steamItems, psnQueue, psnItems, gogQueue, gogItems] = await Promise.all([
        api.integrations(), api.syncRuns(),
        api.storeUnmatched('steam'), api.storeItems('steam'), api.storeUnmatched('psn'), api.storeItems('psn'), api.storeUnmatched('gog'), api.storeItems('gog'),
      ]);
      setStatuses(status); setRuns(history.runs); setCounts({ steam: steamItems.items.length, psn: psnItems.items.length, gog: gogItems.items.length });
      setUnmatched([
        ...steamQueue.items.map(item => ({ store: 'steam' as const, id: item.app_id, title: item.title, app_type: item.app_type, platforms: [], playtime: item.playtime_forever })),
        ...psnQueue.items.map(item => ({
          store: 'psn' as const, id: item.title_id, title: item.title, app_type: item.app_type, platforms: item.platforms ?? [], playtime: item.playtime_forever,
          image: item.image_url, sources: item.sources, psPlus: item.ps_plus, trophy: item.trophy_progress,
        })),
        ...gogQueue.items.map(item => ({ store: 'gog' as const, id: item.product_id, title: item.title, app_type: item.app_type, platforms: [], image: item.image_url })),
      ]);
      // Pick a sync that is still running (e.g. after a page reload) back up so its result is reported.
      for (const store of ['steam', 'psn', 'gog'] as const) {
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
    const running = (['steam', 'psn', 'gog'] as const).flatMap(store => watching[store] == null ? [] : [{ store, id: watching[store] }]);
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
  const igdbReady = !!statuses?.igdb.configured;
  const ready: Record<Store, boolean> = { steam: igdbReady && !!statuses?.steam.configured, psn: igdbReady && !!statuses?.psn?.configured, gog: igdbReady && !!statuses?.gog?.configured };
  const total = counts.steam + counts.psn + counts.gog;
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
    <div className="section-title"><div><h2>Your integrations</h2><p>A game catalog and your stores, connected.</p></div></div>
    <section className="integration-grid">
      <IntegrationCard kind="igdb" logo="IG" title="IGDB" description="Canonical game catalog, title search, and metadata." connected={!!statuses?.igdb.configured} 
        onConfigure={() => setModal('igdb')} />
      <IntegrationCard kind="steam" logo="S" title="Steam" description="Owned games, playtime, and last-played data." connected={!!statuses?.steam.configured} 
        hint={statuses?.steam.steam_id_hint ? `SteamID ${statuses.steam.steam_id_hint}` : undefined} onConfigure={() => setModal('steam')} />
      <IntegrationCard kind="psn" logo="PS" title="PlayStation" description="Owned and played games, playtime and trophies, PS3 to PS5 (unofficial API)." 
        connected={!!statuses?.psn?.configured} needsReconnect={!!statuses?.psn?.needs_reconnect} 
        hint={statuses?.psn?.online_id ? `Signed in as ${statuses.psn.online_id}` : undefined} 
        warning={statuses?.psn?.configured && !statuses.psn.needs_reconnect ? expiryHint(statuses.psn.expires_at) ?? undefined : undefined} onConfigure={() => setModal('psn')} />
      <IntegrationCard kind="gog" logo="GOG" title="GOG" description="Owned games and titles (unofficial API; no playtime)." connected={!!statuses?.gog?.configured} 
        needsReconnect={!!statuses?.gog?.needs_reconnect} hint={statuses?.gog?.username ? `Signed in as ${statuses.gog.username}` : undefined} 
        onConfigure={() => setModal('gog')} />
    </section>
    {(['steam', 'psn', 'gog'] as const).map(store => <SyncPanel key={store} store={store} count={counts[store]} busy={starting === store || watching[store] != null} stage={activeRuns.find(run => run.platform === store)} ready={ready[store]} onSync={() => void startSync(store)} wishlist={store === 'steam' && statuses?.steam.configured ? { on: statuses.steam.import_wishlist !== false, onChange: on => void setWishlist(on) } : undefined} />)}
    {hint && <Notice kind="info">{hint}</Notice>}
    <section className="sync-section"><div className="section-title"><div><h2>Unmatched titles</h2>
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

function SyncPanel({ store, count, busy, stage, ready, onSync, wishlist }: { store: Store; count: number; busy: boolean; stage?: SyncRun; ready: boolean; onSync: () => void; wishlist?: { on: boolean; onChange: (on: boolean) => void } }) {
  const name = STORE_NAME[store];
  return <section className="sync-action-panel"><div><h2>{name} library</h2><p>
    {count ? `${count} ${count === 1 ? 'title' : 'titles'} imported.` : `Not synced yet.`} {store === 'gog' ? 'Syncing refreshes your owned games and matches new ones to IGDB.' : 'Syncing refreshes playtime and matches new games to IGDB.'}
      </p>{stage && <p className="sync-stage" role="status">{progressText(stage).replace(`${name}: `, '')}</p>}{wishlist && <label className="wishlist-toggle switch-row">
      <input type="checkbox" checked={wishlist.on} onChange={e => wishlist.onChange(e.target.checked)} /> Import Steam wishlist</label>}</div><button 
      className="button button-primary" onClick={onSync} disabled={busy || !ready}>{busy ? <><LoaderCircle className="spin" size={16} /> Syncing {name}…</> : <>
      <RefreshCw size={16} /> Sync {name} now</>}</button></section>;
}

type IntegrationCardProps = {
  kind: IntegrationName; logo: string; title: string; description: string; connected: boolean;
  needsReconnect?: boolean; hint?: string; warning?: string; onConfigure: () => void;
};

function IntegrationCard({ kind, logo, title, description, connected, needsReconnect, hint, warning, onConfigure }: IntegrationCardProps) {
  return <article className="integration-card"><div className={`integration-logo ${kind}`}>{logo}</div><div className="integration-body">
    <div className="integration-heading"><h2>{title}</h2><span className={`connection-state ${connected && !needsReconnect ? 'is-connected' : ''}`}><i />
    {needsReconnect ? 'Sign-in expired — reconnect' : connected ? 'Connected' : 'Not connected'}</span></div><p>{description}</p>{hint && <small>{hint}
    </small>}{warning && <small className="inline-error">{warning}</small>}</div><button className="button button-secondary" onClick={onConfigure}>
    <Settings2 size={15} /> {needsReconnect ? 'Reconnect' : 'Configure'}</button></article>;
}

type TokenModalProps = {
  title: string; intro: string; steps: ReactNode; field: string; placeholder: string; empty: string; note: string; configured: boolean;
  save: (code: string) => Promise<unknown>; test: () => Promise<string | null>; disconnect: () => Promise<unknown>;
  onClose: () => void; onSaved: (msg: string) => Promise<void>;
};

// The sign-in dialog for stores that hand over a one-time code (PlayStation, GOG).
function TokenModal({ title, intro, steps, field, placeholder, empty, note, configured, save, test, disconnect, onClose, onSaved }: TokenModalProps) {
  const [code, setCode] = useState('');
  const [message, setMessage] = useState('');
  const { busy, error, setError, run } = useAction();
  function connect() {
    if (!code.trim()) { setError(empty); return; }
    setMessage('');
    void run(async () => {
      await save(code.trim());
      const account = await test();
      const successMessage = account ? `Connected to ${title} as ${account}.` : `Connected to ${title}.`;
      setMessage(successMessage);
      await onSaved(successMessage);
    }, `Could not connect to ${title}`);
  }
  const disconnectStore = () => run(async () => { await disconnect(); await onSaved(`${title} disconnected.`); }, 'Could not disconnect');
  return <Modal label={`Connect ${title}`} className="credentials-modal" onClose={onClose}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">INTEGRATION SETUP</div><h2>Connect {title}</h2>
    <p className="modal-intro">{intro}</p>
    <ol className="help-text">{steps}</ol>
    <label className="field-label">{field}
      <input type="password" autoComplete="new-password" value={code} onChange={e => setCode(e.target.value)} 
        placeholder={configured ? 'Connected; paste a new code to reconnect' : placeholder} /></label>
    <p className="help-text">{note}</p>
    {error && <Notice kind="error">{error}</Notice>}{message && <Notice kind="success">{message}</Notice>}
    <div className="modal-actions">{configured && <button className="button button-secondary" disabled={busy} onClick={() => void disconnectStore()}>Disconnect</button>}
      <button className="button button-secondary" onClick={onClose}>Cancel</button><button className="button button-primary" disabled={busy} onClick={connect}>
      {busy ? 'Connecting…' : 'Connect & test'}</button></div>
  </Modal>;
}

function IntegrationModal({ name, statuses, onClose, onSaved }: { name: IntegrationName; statuses: IntegrationStatuses | null; onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  if (name === 'psn') {
    return <TokenModal title="PlayStation" field="NPSSO code" placeholder="Paste NPSSO" empty="Paste your NPSSO code first." configured={!!statuses?.psn?.configured}
      intro="PlayStation has no public sign-in for apps, so you hand Gamestack a one-time code from your own browser session."
      steps={<>
        <li>Sign in at <a href="https://www.playstation.com" target="_blank" rel="noreferrer">playstation.com</a> in this browser.</li>
        <li>Then open <a href="https://ca.account.sony.com/api/v1/ssocookie" target="_blank" rel="noreferrer">ca.account.sony.com/api/v1/ssocookie</a>.</li>
        <li>Copy the <code>npsso</code> value (pasting the whole page text is fine) and paste it below.</li>
      </>}
      note="Gamestack swaps the code for an expiring sign-in and does not keep the NPSSO itself, so you will need to reconnect from time to time. This uses an unofficial PlayStation API that may stop working."
      save={api.savePSN} test={async () => (await api.testPSN()).online_id} disconnect={api.disconnectPSN} onClose={onClose} onSaved={onSaved} />;
  }
  if (name === 'gog') {
    const loginUrl = statuses?.gog?.login_url;
    return <TokenModal title="GOG" field="Code or redirect URL" placeholder="Paste code or URL" empty="Paste the code or the redirect URL first." configured={!!statuses?.gog?.configured}
      intro="GOG has no public API for apps, so you sign in on GOG's own page and hand Gamestack the one-time code it ends with."
      steps={<>
        <li>Open {loginUrl ? <a href={loginUrl} target="_blank" rel="noreferrer">the GOG sign-in page</a> : 'the GOG sign-in page'} and log in.</li>
        <li>You land on a mostly blank page. Copy its address (or just the value after <code>code=</code>).</li>
        <li>Paste it below.</li>
      </>}
      note="Gamestack swaps the code for a sign-in and does not keep the code itself. Only your owned games and their titles are synced. This uses GOG's unofficial Galaxy sign-in, which may stop working."
      save={api.saveGOG} test={async () => (await api.testGOG()).username} disconnect={api.disconnectGOG} onClose={onClose} onSaved={onSaved} />;
  }
  return <CredentialsModal name={name} statuses={statuses} onClose={onClose} onSaved={onSaved} />;
}

function CredentialsModal({ name, statuses, onClose, onSaved }: { name: 'steam' | 'igdb'; statuses: IntegrationStatuses | null; onClose: () => void; onSaved: (msg: string) => Promise<void> }) {
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [apiKey, setApiKey] = useState('');
  const linkedSteamId = useAuth().session?.user?.providers.steam?.id ?? '';
  const configured = !!statuses?.[name].configured;
  // A Steam account linked for sign-in is offered here, so only the Web API key is left to enter.
  const [steamId, setSteamId] = useState(name === 'steam' && !configured ? linkedSteamId : '');
  const [message, setMessage] = useState('');
  const { busy, error, run } = useAction();
  const sharedKey = !!statuses?.steam.shared_key;
  function saveAndTest() {
    setMessage('');
    void run(async () => {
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
    }, 'Could not save or test the connection');
  }
  return <Modal label={`Connect ${name === 'igdb' ? 'IGDB' : 'Steam'}`} className="credentials-modal" onClose={onClose}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button><div className="eyebrow">INTEGRATION SETUP</div><h2>Connect {name === 'igdb' ? 'IGDB' : 'Steam'}</h2>
    <p className="modal-intro">Credentials are encrypted in the server database and never sent back to the browser. They are used only by the backend.</p>
    {name === 'igdb' ? <><label className="field-label">Twitch Client ID<input autoComplete="off" value={clientId} onChange={e => setClientId(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : ''} />
      </label><label className="field-label">Twitch Client Secret<input type="password" autoComplete="new-password" value={clientSecret} onChange={e => setClientSecret(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : ''} />
      </label><p className="help-text">IGDB credentials are created in the Twitch developer console.</p></> : <>
      <label className="field-label">SteamID64<input autoComplete="off" inputMode="numeric" value={steamId} onChange={e => setSteamId(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : '17-digit SteamID64'} />
      </label><label className="field-label">Steam Web API key{sharedKey ? ' (optional)' : ''}
      <input type="password" autoComplete="new-password" value={apiKey} onChange={e => setApiKey(e.target.value)} placeholder={configured ? 'Saved; blank keeps current value' : sharedKey ? 'This server already provides one' : ''} />
      </label>{steamId && steamId === linkedSteamId && !configured && <p className="help-text">Filled in from the Steam account you sign in with.</p>}
      <p className="help-text">Your Steam game details must be visible to the Steam Web API.</p></>}
    {error && <Notice kind="error">{error}</Notice>}{message && <Notice kind="success">{message}</Notice>}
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
    {item.store === 'steam' ? `Steam App ${item.id}` : item.store === 'gog' ? `GOG product ${item.id}` : item.platforms.join(' · ') || 'PlayStation'}{item.playtime ? ` · ${(item.playtime / 60).toFixed(1)}h` : ''}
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

const SOURCE_LABEL: Record<string, string> = { purchased: 'Purchased list', played: 'Played list', trophies: 'Trophy list', achievements: 'Achievements', wishlist: 'Wishlist' };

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
};

function SyncRunRow({ run }: { run: SyncRun }) {
  const { skipped_sources: skippedSources, ...rest } = run.summary ?? {};
  const summary = rest as Record<string, number>;
  const store: Store = run.platform === 'gog' || run.platform === 'psn' ? run.platform : 'steam';
  const line = SUMMARY_ROWS[store].filter(([key, , always]) => always || summary[key]).map(([key, label]) => `${summary[key] ?? 0} ${label}`).join(' · ');
  return <div className="run-row"><div className={`run-status status-${run.status}`}><span />{run.status}</div><div className="run-description"><strong>
    {STORE_NAME[store]} sync #{run.id}</strong><small>{new Date(run.started_at).toLocaleString()}</small>
    {run.error_message && <small className="inline-error">{run.error_message}</small>}
    {run.status === 'completed' && <small>{line}</small>}
    {run.status === 'completed' && store === 'steam' && summary.wishlist_items !== undefined && <small>
      {summary.wishlist_items} wishlisted on Steam, {summary.wishlist_added ?? 0} added{summary.wishlist_unmatched ? ` · ${summary.wishlist_unmatched} not matched to IGDB` : ''}</small>}
    {(skippedSources ?? []).map(skipped => <small key={skipped.source} className="inline-warning">{SOURCE_LABEL[skipped.source] ?? skipped.source} unavailable: {skipped.error}</small>)}</div></div>;
}
