import { FormEvent, ReactNode, useState } from 'react';
import { Link } from 'react-router-dom';
import { Check, Crown, Flag, Flame, Gamepad2, Gem, Layers, Library, Pencil, Sparkles, Target, Trophy } from 'lucide-react';
import { api, localDate, Badge, Badges, CompletionReport, Goals, GoalProgress, GoalsUpdate } from './api';
import { dateText, rarityText } from './achievements';
import { NO_ACHIEVEMENTS_LABEL } from './cards';
import { coverUrl, STORE_NAME } from './format';
import { useAction, useLoad } from './hooks';
import { badgeProgress, badgeTier, burndownVerdict, coldText, goalLabel, goalPercent, hoursText, milestoneTierLabel, paceText, TARGET_LABEL, tierLabel } from './completion';
import './progress.css';
import { Loading, Notice } from './ui';

function Cover({ url }: { url: string | null }) {
  return url ? <img src={coverUrl(url)} alt="" loading="lazy" /> : <span className="progress-art" aria-hidden="true"><Gamepad2 size={20} /></span>;
}

const ROWS_SHOWN = 5;

// A list of rows that shows the first few and expands in place with "Show all (N)".
function Rows<T>({ items, rowKey, children }: { items: T[]; rowKey: (item: T) => string; children: (item: T) => ReactNode }) {
  const [all, setAll] = useState(false);
  const shown = all ? items : items.slice(0, ROWS_SHOWN);
  return <>
    <ul className="progress-rows">{shown.map(item => <li key={rowKey(item)}>{children(item)}</li>)}</ul>
    {items.length > ROWS_SHOWN && !all && <button type="button" className="button button-secondary progress-more" onClick={() => setAll(true)}>Show all ({items.length})</button>}
  </>;
}

const GOAL_FIELDS = {
  finished: { title: 'Finished games', noun: 'game', field: 'goal_finished_per_year' },
  platinums: { title: 'Platinums', noun: 'platinum', field: 'goal_platinums_per_year' },
} as const;
type GoalKind = keyof typeof GOAL_FIELDS;

function GoalBar({ kind, goal, onSave }: { kind: GoalKind; goal: GoalProgress; onSave: (value: number | null) => Promise<void> }) {
  const { title, noun } = GOAL_FIELDS[kind];
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState('');
  const { busy, error, setError, run } = useAction();
  const open = () => { setValue(goal.goal == null ? '' : String(goal.goal)); setError(''); setEditing(true); };
  const save = (next: number | null) => run(async () => { await onSave(next); setEditing(false); }, 'Could not save the goal');
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const number = Number(value);
    if (!Number.isInteger(number) || number < 1 || number > 1000) { setError('Enter a whole number from 1 to 1000.'); return; }
    void save(number);
  };
  const label = goalLabel(goal);
  return <div className="goal">
    <div className="goal-head"><h3>{title}</h3>
      {goal.goal != null && !editing && <span className="goal-count">{goal.done} / {goal.goal}</span>}
      {goal.goal != null && !editing && <span className={`goal-state ${goal.on_track ? 'is-on' : 'is-behind'}`}>{label}</span>}
      {!editing && <button type="button" className="goal-edit" onClick={open} aria-label={`${goal.goal == null ? 'Set' : 'Edit'} ${title.toLowerCase()} goal`}>
        <Pencil size={13} aria-hidden="true" />{goal.goal == null ? 'Set goal' : 'Edit goal'}</button>}</div>
    {goal.goal != null && <div className="goal-bar" role="progressbar" aria-label={`${title} this year`} aria-valuemin={0} aria-valuemax={goal.goal} aria-valuenow={Math.min(goal.done, goal.goal)}>
      <span className="goal-fill" style={{ width: `${goalPercent(goal.done, goal.goal)}%` }} />
      {goal.expected_by_now != null && <span className="goal-marker" style={{ left: `${Math.min(100, (goal.expected_by_now / goal.goal) * 100)}%` }} title={`Expected by now: ${goal.expected_by_now}`} />}</div>}
    {goal.goal == null && !editing && <p className="progress-empty">No {noun} goal yet. {goal.done > 0 ? `You have ${goal.done} so far this year.` : 'Pick a number to aim for this year.'}</p>}
    {editing && <form className="goal-form" onSubmit={submit} noValidate>
      <label>Goal for the year<input type="number" min={1} max={1000} inputMode="numeric" autoFocus value={value} onChange={e => setValue(e.target.value)} /></label>
      <button className="button button-primary" disabled={busy}>Save</button>
      {goal.goal != null && <button type="button" className="button button-secondary" disabled={busy} onClick={() => void save(null)}>Clear goal</button>}
      <button type="button" className="button button-secondary" onClick={() => setEditing(false)}>Cancel</button></form>}
    {error && <Notice kind="error">{error}</Notice>}
  </div>;
}

function GoalsSection() {
  const { data, error } = useLoad(() => api.goals(), [], 'Could not load goals');
  const [saved, setSaved] = useState<Goals | null>(null);
  const goals = saved ?? data;
  if (error && !goals) return <section className="stats-panel"><h2>Goals</h2><Notice kind="error">{error}</Notice></section>;
  if (!goals) return <section className="stats-panel goals-loading"><h2>Goals</h2><Loading /></section>;
  // PUT replaces both goals, so the other one is sent as it is.
  const save = (kind: GoalKind) => async (value: number | null) => {
    const update: GoalsUpdate = { goal_finished_per_year: goals.finished.goal, goal_platinums_per_year: goals.platinums.goal };
    update[GOAL_FIELDS[kind].field] = value;
    setSaved(await api.setGoals(update));
  };
  return <section className="stats-panel" aria-label="Goals"><h2>Goals for {goals.year}</h2>
    <div className="goal-grid">{(Object.keys(GOAL_FIELDS) as GoalKind[]).map(kind => <GoalBar key={kind} kind={kind} goal={goals[kind]} onSave={save(kind)} />)}</div>
  </section>;
}

function AlmostThere({ games }: { games: CompletionReport['almost_there'] }) {
  return <section className="stats-panel" aria-label="Almost there"><h2>Almost there</h2>
    {games.length === 0 ? <p className="progress-empty">Sync Steam or PlayStation to see achievements. Games you have 50% or more of will show up here, so you can finish them off.</p>
      : <Rows items={games} rowKey={game => `${game.igdb_id}:${game.store}:${game.game_key}`}>{game =>
        <Link className="progress-row" to={`/games/${game.igdb_id}`}>
          <Cover url={game.cover_url} />
          <div className="progress-main">
            <div className="progress-line"><strong>{game.game_name}</strong><small>{STORE_NAME[game.store]} · {game.earned} / {game.total}</small></div>
            <div className="goal-bar is-slim" role="progressbar" aria-label={`${game.game_name} achievements`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={game.percent}>
              <span className="goal-fill" style={{ width: `${game.percent}%` }} /></div>
            {game.next.length > 0 && <ul className="next-chips" aria-label="Next achievements">{game.next.map(a => <li key={a.id}>{a.name}{a.rarity != null && <small>{rarityText(a.rarity)}</small>}</li>)}</ul>}
          </div>
          <span className="progress-side"><b>{game.percent}%</b><small>{game.remaining} to go</small></span>
        </Link>}</Rows>}
  </section>;
}

function QuickWins({ games }: { games: CompletionReport['quick_wins'] }) {
  return <section className="stats-panel" aria-label="Quick wins"><h2>Quick wins</h2>
    {games.length === 0 ? <p className="progress-empty">Games with a known time to beat that you have not finished will show up here, shortest first. Time to beat comes from IGDB.</p>
      : <Rows items={games} rowKey={game => String(game.igdb_id)}>{game =>
        <Link className="progress-row" to={`/games/${game.igdb_id}`}>
          <Cover url={game.cover_url} />
          <div className="progress-main"><div className="progress-line"><strong>{game.game_name}</strong>
            <small>Main story {hoursText(game.main_hours)}{game.played_hours > 0 ? ` · ${hoursText(game.played_hours)} played` : ''}</small></div></div>
          <span className="progress-side"><b>{game.remaining_hours > 0 ? `about ${hoursText(game.remaining_hours)}` : 'Nearly done'}</b>{game.remaining_hours > 0 && <small>left</small>}</span>
        </Link>}</Rows>}
  </section>;
}

function MaybeFinished({ games, onDone }: { games: CompletionReport['maybe_finished']; onDone: () => void }) {
  const { busy, error, run } = useAction();
  const finish = (cardId: number) => run(async () => {
    await api.updateCard(cardId, { finish_date: localDate() });
    onDone();
  }, 'Could not mark it finished');
  if (games.length === 0) return null;
  return <section className="stats-panel" aria-label="Did you finish these?"><h2>Did you finish these?</h2>
    <Rows items={games} rowKey={game => String(game.igdb_id)}>{game => <div className="progress-row-action">
      <Link className="progress-row" to={`/games/${game.igdb_id}`}>
        <Cover url={game.cover_url} />
        <div className="progress-main"><div className="progress-line"><strong>{game.game_name}</strong>
          <small>Main story {hoursText(game.main_hours)} · {hoursText(game.played_hours)} played</small></div></div>
      </Link>
      <button type="button" className="button button-secondary" disabled={busy} aria-label={`Mark ${game.game_name} finished`} onClick={() => void finish(game.card_id)}>Mark finished</button>
    </div>}</Rows>
    {error && <Notice kind="error">{error}</Notice>}
  </section>;
}

function Targets({ rows }: { rows: CompletionReport['targets'] }) {
  return <section className="stats-panel" aria-label="Your targets"><h2>Your targets</h2>
    {rows.length === 0 ? <p className="progress-empty">You have not set a target yet. Open a game and choose Beat it or 100% it, and it will be tracked here.</p>
      : <ul className="progress-rows">{rows.map(row => <li key={row.igdb_id}>
        <Link className="progress-row" to={`/games/${row.igdb_id}`}>
          <Cover url={row.cover_url} />
          <div className="progress-main">
            <div className="progress-line"><strong>{row.game_name}</strong><small>{TARGET_LABEL[row.target]}</small></div>
            <div className="goal-bar is-slim" role="progressbar" aria-label={`${row.game_name} target progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={row.met ? 100 : row.progress ?? 0}>
              <span className="goal-fill" style={{ width: `${row.met ? 100 : row.progress ?? 0}%` }} /></div>
          </div>
          <span className="progress-side">{row.met ? <b className="target-met"><Check size={15} aria-hidden="true" /><span className="sr-only">Target met</span></b>
            : <b>{row.progress != null ? `${row.progress}%` : '—'}</b>}</span>
        </Link></li>)}</ul>}
  </section>;
}

function GoneCold({ games }: { games: CompletionReport['gone_cold'] }) {
  return <section className="stats-panel" aria-label="Gone cold"><h2>Gone cold</h2>
    {games.length === 0 ? <p className="progress-empty">Games you started and have not touched for a month or more will show up here, so you can pick them back up.</p>
      : <Rows items={games} rowKey={game => String(game.igdb_id)}>{game =>
        <Link className="progress-row" to={`/games/${game.igdb_id}`}>
          <Cover url={game.cover_url} />
          <div className="progress-main"><div className="progress-line"><strong>{game.game_name}</strong><small>{coldText(game.days_ago, game.played_hours)}</small></div></div>
        </Link>}</Rows>}
  </section>;
}

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

// Backlog as a line over the months, with added and finished as small bars along the same x axis. Drawn in SVG, no library.
function Burndown({ rows }: { rows: CompletionReport['burndown'] }) {
  if (rows.length === 0) return null;
  const W = 400, H = 180, LEFT = 30, RIGHT = 8, TOP = 12, BASE = 152, BAR_MAX = 30;
  const top = Math.max(0, ...rows.map(r => r.backlog));
  const barMax = Math.max(1, ...rows.map(r => Math.max(r.added, r.finished)));
  const step = (W - LEFT - RIGHT) / rows.length;
  const x = (i: number) => LEFT + step * i + step / 2;
  const y = (value: number) => top === 0 ? BASE : BASE - (value / top) * (BASE - TOP);
  const points = rows.map((r, i) => `${x(i)},${y(r.backlog)}`).join(' ');
  const barH = (value: number) => Math.max(1.5, (value / barMax) * BAR_MAX);
  const barW = Math.min(10, step * 0.38);
  const last = rows.length - 1;
  const labelAt = [...new Set([0, Math.floor(last / 2), last])];
  const monthLabel = (m: string) => MONTH_NAMES[Number(m.slice(5)) - 1] ?? m;
  const verdict = burndownVerdict(rows);
  const summary = `${verdict}. Backlog by month: ${rows.map(r => `${MONTH_NAMES[Number(r.month.slice(5)) - 1]} ${r.backlog}`).join(', ')}.`;
  return <section className="stats-panel" aria-label="Backlog burndown"><h2>Backlog burndown</h2>
    <p className="progress-pace">{verdict}</p>
    <svg className="burndown" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={summary}>
      {top > 0 && <>
        <line className="burndown-grid" x1={LEFT} x2={W - RIGHT} y1={y(top)} y2={y(top)} />
        {top > 1 && <line className="burndown-grid" x1={LEFT} x2={W - RIGHT} y1={y(top / 2)} y2={y(top / 2)} />}
        <text className="burndown-label" x={LEFT - 6} y={y(top) + 4} textAnchor="end">{top}</text>
      </>}
      <line className="burndown-axis" x1={LEFT} x2={W - RIGHT} y1={BASE} y2={BASE} />
      <text className="burndown-label" x={LEFT - 6} y={BASE + 4} textAnchor="end">0</text>
      {rows.map((r, i) => <g key={r.month}>
        {r.added > 0 && <rect className="burndown-added" x={x(i) - barW - 1} y={BASE - barH(r.added)} width={barW} height={barH(r.added)} />}
        {r.finished > 0 && <rect className="burndown-finished" x={x(i) + 1} y={BASE - barH(r.finished)} width={barW} height={barH(r.finished)} />}
        <title>{`${r.month}: backlog ${r.backlog}, added ${r.added}, finished ${r.finished}`}</title>
      </g>)}
      {rows.length > 1 && <polyline className="burndown-line" points={points} fill="none" />}
      <circle className="burndown-dot" cx={x(last)} cy={y(rows[last].backlog)} r={3.5} />
      {labelAt.map(i => <text key={i} className="burndown-label" x={i === 0 && last > 0 ? x(i) - barW : i === last && last > 0 ? x(i) + barW : x(i)} y={BASE + 18} textAnchor={last === 0 ? 'middle' : i === 0 ? 'start' : i === last ? 'end' : 'middle'}>{monthLabel(rows[i].month)}</text>)}
    </svg>
    <p className="stats-note"><span className="burndown-key is-line" />Backlog <span className="burndown-key is-added" />Added <span className="burndown-key is-finished" />Finished · {rows[0].month} to {rows[last].month}</p>
  </section>;
}

function TrophyCase({ report }: { report: CompletionReport }) {
  const { trophy_case: cases, totals } = report;
  return <section className="stats-panel" aria-label="Trophy case"><h2>Trophy case</h2>
    {cases.length === 0 ? <p className="progress-empty">Earn a platinum, or every achievement in a game, and it will be displayed here.</p>
      : <>
        <p className="trophy-totals"><span><b>{totals.platinum}</b> platinum{totals.platinum === 1 ? '' : 's'}</span><span><b>{totals.mastered}</b> mastered</span>
          {totals.by_year.map(y => <span key={y.year} className="trophy-year"><b>{y.count}</b> in {y.year}</span>)}</p>
        <ul className="trophy-grid">{cases.map(entry => <li key={`${entry.igdb_id}:${entry.store}:${entry.game_key}`}>
          <Link to={`/games/${entry.igdb_id}`} title={entry.game_name}>
            <span className="trophy-art"><Cover url={entry.cover_url} />
              <span className={`trophy-kind is-${entry.kind}`} title={entry.no_achievements ? NO_ACHIEVEMENTS_LABEL : undefined}>{entry.kind === 'platinum' ? <Trophy size={11} aria-hidden="true" /> : <Crown size={11} aria-hidden="true" />}
                {entry.kind === 'platinum' ? 'Platinum' : '100%'}</span></span>
            <strong>{entry.game_name}</strong>
            <small>{entry.no_achievements ? 'No achievements' : [dateText(entry.earned_at), entry.rarest_rarity != null ? `rarest ${rarityText(entry.rarest_rarity)}` : ''].filter(Boolean).join(' · ') || STORE_NAME[entry.store]}</small>
          </Link></li>)}</ul></>}
  </section>;
}

const BADGE_ICON: Record<string, typeof Trophy> = { finisher: Flag, platinum: Trophy, hunter: Target, rare: Gem, ultra_rare: Sparkles, streak: Flame, two_stores: Layers, collector: Library };

function BadgeCard({ badge }: { badge: Badge }) {
  const Icon = BADGE_ICON[badge.id] ?? Trophy;
  const tier = badgeTier(badge);
  return <li className={`badge-card ${tier ? `is-${tier}` : 'is-locked'}`}>
    <span className="badge-medal"><Icon size={22} aria-hidden="true" /></span>
    <div className="badge-text"><strong>{badge.name}</strong>
      <small>{badge.description}</small>
      <span className="badge-tier">{tier ? tierLabel(badge.tier, badge.tiers.length) : 'Locked'}</span></div>
    <div className="badge-progress">
      {badge.next != null
        ? <><div className="goal-bar is-slim" role="progressbar" aria-label={`${badge.name} progress`} aria-valuemin={0} aria-valuemax={badge.next} aria-valuenow={badge.value}>
          <span className="goal-fill" style={{ width: `${badgeProgress(badge)}%` }} /></div><small>{badge.value} / {badge.next}</small></>
        : <small>{badge.value} · all tiers earned</small>}</div>
  </li>;
}

function BadgesSection({ badges }: { badges: Badges }) {
  return <section className="stats-panel" aria-label="Badges"><h2>Badges</h2>
    <ul className="badge-grid">{badges.badges.map(badge => <BadgeCard key={badge.id} badge={badge} />)}</ul>
    <h2 className="stats-subhead">Recent milestones</h2>
    {badges.milestones.length === 0 ? <p className="progress-empty">Finish a game or unlock an achievement to earn your first badge.</p>
      : <ol className="milestones" aria-label="Recent milestones">{badges.milestones.map(m => <li key={`${m.badge_id}:${m.tier}`}>
        <span><b>{m.name}</b> — {milestoneTierLabel(m, badges.badges)} <small>({m.threshold})</small></span>
        <small>{dateText(m.earned_at, 'UTC')}</small></li>)}</ol>}
  </section>;
}

export default function ProgressPage() {
  const [version, setVersion] = useState(0);
  const { data, error } = useLoad(() => Promise.all([api.completion(), api.badges()]), [version], 'Could not load your progress');
  // A failed reload keeps the page that is already showing; the error is for the first load only.
  if (!data) return error ? <main className="page"><Notice kind="error">{error}</Notice></main> : <Loading />;
  const [completion, badges] = data;
  return <main className="page stats-page progress-page">
    <div className="page-title-row"><div><div className="eyebrow">YOUR LIBRARY</div><h1>Progress</h1>
      <p className="subheading">Finish what you have started: goals, games close to done, and the badges you have earned.</p></div></div>
    <GoalsSection key={version} />
    <Targets rows={completion.targets} />
    <AlmostThere games={completion.almost_there} />
    <QuickWins games={completion.quick_wins} />
    <MaybeFinished games={completion.maybe_finished} onDone={() => setVersion(v => v + 1)} />
    <GoneCold games={completion.gone_cold} />
    <section className="stats-panel" aria-label="Pace"><h2>Pace</h2><p className="progress-pace">{paceText(completion.pace)}</p></section>
    <Burndown rows={completion.burndown} />
    <TrophyCase report={completion} />
    <BadgesSection badges={badges} />
  </main>;
}
