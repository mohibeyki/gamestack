import { useCallback, useEffect, useMemo, useState } from 'react';
import { Dices, Gamepad2, X } from 'lucide-react';
import { Card } from '../api';
import { coverOf, formatHours, hoursPlayed, storeLabel } from '../cards';
import { Modal } from '../modal';
import { isShort, SHORT_HOURS, timeToBeatText } from '../timetobeat';

export function PickModal({ candidates, source, onClose, onOpen }: { candidates: Card[]; source: string; onClose: () => void; onOpen: (card: Card) => void }) {
  const [shortOnly, setShortOnly] = useState(false);
  const pool = useMemo(() => shortOnly ? candidates.filter(card => isShort(card.game)) : candidates, [candidates, shortOnly]);
  const draw = useCallback((avoid?: number) => {
    const others = pool.length > 1 ? pool.filter(card => card.id !== avoid) : pool;
    return others[Math.floor(Math.random() * others.length)] as Card | undefined;
  }, [pool]);
  const [card, setCard] = useState<Card | undefined>(() => draw());
  useEffect(() => { setCard(current => (current && pool.find(c => c.id === current.id)) ?? draw()); }, [pool, draw]);
  const hours = card ? hoursPlayed(card) : null;
  const cover = card ? coverOf(card) : undefined;
  return <Modal label="What should I play next?" className="pick-modal" onClose={onClose}>
    <button className="modal-close" onClick={onClose} aria-label="Close"><X /></button>
    <div className="eyebrow">FROM YOUR {source.toUpperCase()}</div><h2>How about…</h2>
    <label className="pick-short switch-row"><input type="checkbox" checked={shortOnly} onChange={event => setShortOnly(event.target.checked)} /> Short games only (under {SHORT_HOURS} h)</label>
    {card ? <div className="pick-card">
      {cover ? <img className="cover" src={cover} alt="" /> : <div className="cover cover-placeholder"><Gamepad2 /></div>}
      <div><strong>{card.game.name}</strong><span>{[card.game.release_date?.slice(0, 4), storeLabel(card), hours ? `${formatHours(hours)} played` : hours === 0 ? 'Unplayed' : ''].filter(Boolean).join(' · ')}{timeToBeatText(card.game) && <small className="pick-beat">Time to beat: {timeToBeatText(card.game)}</small>}</span></div>
    </div> : <p className="muted pick-empty">No short games here yet. Time to beat comes from IGDB and fills in over time.</p>}
    <div className="modal-actions">
      <button className="button button-secondary" onClick={() => card && setCard(draw(card.id))} disabled={pool.length < 2}><Dices size={15} /> Another</button>
      <button className="button button-primary" disabled={!card} onClick={() => card && onOpen(card)}>Open game</button>
    </div>
  </Modal>;
}
