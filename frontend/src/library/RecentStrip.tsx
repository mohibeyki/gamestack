import { Gamepad2, MoveRight } from 'lucide-react';
import { Card } from '../api';
import { coverOf, Entry, formatHours, hoursPlayed, lastPlayed } from '../cards';
import { timeAgo } from '../format';

// Compact strip of games played lately; with onMove each one gets a one-click button that moves it to `moveLabel`.
export function RecentStrip({ entries, title, onOpen, onMove, moveLabel, busy }: {
  entries: Entry[]; title: string; onOpen: (card: Card) => void; onMove?: (card: Card) => void; moveLabel?: string; busy?: boolean;
}) {
  if (entries.length === 0) return null;
  return <section className="recent-strip" aria-labelledby="recent-strip-title">
    <h2 id="recent-strip-title">{title}</h2>
    <ul className="recent-row">{entries.map(({ card }) => {
      const cover = coverOf(card);
      const hours = hoursPlayed(card);
      return <li key={card.id} className="recent-item">
        <button className="recent-open" onClick={() => onOpen(card)} title={card.game.name}>
          {cover ? <img src={cover} alt="" loading="lazy" /> : <span className="recent-fallback"><Gamepad2 size={16} aria-hidden="true" /></span>}
          <span><b>{card.game.name}</b><small>{`Played ${timeAgo(lastPlayed(card))}${hours ? ` · ${formatHours(hours)}` : ''}`}</small></span>
        </button>
        {onMove && <button className="recent-move" disabled={busy} aria-label={`${moveLabel ?? 'Move'}: ${card.game.name}`} onClick={() => onMove(card)}>
          <MoveRight size={13} aria-hidden="true" />{moveLabel ?? 'Move'}</button>}
      </li>;
    })}</ul>
  </section>;
}

export function GridSkeleton() {
  return <div className="tile-grid" aria-hidden="true">{Array.from({ length: 12 }, (_, index) => <div className="tile" key={index}><div className="tile-art skeleton" />
    <div className="skeleton skeleton-line" /></div>)}</div>;
}
