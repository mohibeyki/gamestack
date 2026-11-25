import { Gamepad2 } from 'lucide-react';
import { Card } from '../api';
import { coverOf, Entry, formatHours, hoursPlayed } from '../cards';

export function RecentStrip({ entries, onOpen }: { entries: Entry[]; onOpen: (card: Card) => void }) {
  if (entries.length === 0) return null;
  return <section className="recent-strip" aria-label="Continue playing">
    <h2>Continue playing</h2>
    <div className="recent-row">{entries.map(({ card }) => {
      const cover = coverOf(card);
      const hours = hoursPlayed(card);
      return <button key={card.id} className="recent-item" onClick={() => onOpen(card)} title={card.game.name}>
        {cover ? <img src={cover} alt="" loading="lazy" /> : <span className="recent-fallback"><Gamepad2 size={16} aria-hidden="true" /></span>}
        <span><b>{card.game.name}</b><small>{hours ? `${formatHours(hours)} played` : 'Recently played'}</small></span>
      </button>;
    })}</div>
  </section>;
}

export function GridSkeleton() {
  return <div className="tile-grid" aria-hidden="true">{Array.from({ length: 12 }, (_, index) => <div className="tile" key={index}><div className="tile-art skeleton" />
    <div className="skeleton skeleton-line" /></div>)}</div>;
}
