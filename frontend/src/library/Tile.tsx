import { CSSProperties, MouseEvent } from 'react';
import { useDraggable } from '@dnd-kit/core';
import { Check, Clock3, Gamepad2, Layers, MoveRight, Star, Target, Trophy } from 'lucide-react';
import { Column } from '../api';
import { coverOf, Entry, formatHours, hoursPlayed, hueOf, isCompleted, psnStores, storeLabel, trophyProgress } from '../cards';
import { TARGET_LABEL } from '../completion';
import { timeToBeatText } from '../timetobeat';

export function Tile({ entry, showStatus, compact, menuOpen, columns, selecting, selected, onOpen, onToggleMenu, onMove }: {
  entry: Entry; showStatus: boolean; compact: boolean; menuOpen: boolean; columns: Column[]; selecting: boolean; selected: boolean;
  onOpen: (event: MouseEvent) => void; onToggleMenu: () => void; onMove: (column: Column) => void;
}) {
  const { card, column } = entry;
  const { listeners, setNodeRef, isDragging } = useDraggable({ id: `card-${card.id}`, disabled: selecting });
  const hours = hoursPlayed(card);
  const cover = coverOf(card);
  const platinum = psnStores(card).some(store => store.platinum);
  const perfect = !platinum && (card.platinum === true || isCompleted(card));
  const psPlus = psnStores(card).some(store => store.ps_plus);
  const trophies = trophyProgress(card);
  const hue = hueOf(card.game.name);
  const year = card.game.release_date?.slice(0, 4);
  const beat = timeToBeatText(card.game);
  return <article ref={setNodeRef} {...listeners} className={`tile ${isDragging ? 'is-dragging' : ''} ${menuOpen ? 'menu-open' : ''} ${selected ? 'is-selected' : ''}`}>
    <div className="tile-art" style={{ '--hue': hue } as CSSProperties}>
      <button className="tile-open" onClick={onOpen} aria-label={card.game.name} aria-pressed={selecting ? selected : undefined} title={card.game.name}>
        {cover ? <img src={cover} alt="" loading="lazy" draggable={false} /> : <span className="tile-fallback"><Gamepad2 size={22} aria-hidden="true" /><span>{card.game.name}</span></span>}
      </button>
      {(platinum || perfect || psPlus || card.target) && <span className="tile-badges">
        {platinum && <span className="tile-badge is-platinum" title="Platinum trophy earned"><Trophy size={11} aria-hidden="true" /><span className="tile-badge-text">Platinum</span></span>}
        {perfect && <span className="tile-badge is-platinum" title="Every trophy or achievement earned"><Trophy size={11} aria-hidden="true" /><span className="tile-badge-text">100%</span></span>}
        {psPlus && <span className="tile-badge" title="PS Plus monthly game">PS Plus</span>}
        {card.target && <span className="tile-badge is-target" role="img" title={`Target: ${TARGET_LABEL[card.target]}`} aria-label={`Target: ${TARGET_LABEL[card.target]}`}>{card.target === 'endless' ? <span aria-hidden="true">∞</span> : <Target size={11} aria-hidden="true" />}</span>}
      </span>}
      {showStatus && <span className="tile-status">{column.name}</span>}
      {card.user_rating != null && <span className="tile-rating" aria-label={`Your rating: ${card.user_rating} out of 5`}>
        <Star size={11} fill="currentColor" aria-hidden="true" />{card.user_rating}/5</span>}
      {card.achievement_percent != null && <span className="tile-ach" role="progressbar" aria-label="Achievements earned" aria-valuemin={0} aria-valuemax={100} aria-valuenow={card.achievement_percent}>
        <span style={{ width: `${card.achievement_percent}%` }} /></span>}
      {selecting && <span className={`tile-check ${selected ? 'is-on' : ''}`} aria-hidden="true">{selected && <Check size={14} />}</span>}
      {!selecting && <button className="tile-move" aria-label={`Move ${card.game.name}`} aria-expanded={menuOpen} onClick={onToggleMenu}><MoveRight size={13} aria-hidden="true" />Move</button>}
      {menuOpen && !selecting && <div className="tile-menu" role="menu" aria-label={`Move ${card.game.name} to`}>
        {columns.map(target => <button key={target.id} role="menuitemradio" aria-checked={target.id === column.id} disabled={target.id === column.id} onClick={() => onMove(target)}>
          {target.name}{target.id === column.id && <Check size={14} aria-hidden="true" />}</button>)}
      </div>}
    </div>
    <div className="tile-body">
      <div className="tile-name" title={card.game.name}>{card.game.name}</div>
      {!compact && <div className="tile-meta">
        <span>{trophies != null ? <><Trophy size={11} aria-label="Trophy progress" />{trophies}%</> : <>{storeLabel(card)}{year ? ` · ${year}` : ''}</>}</span>
        <span className={hours === 0 ? 'is-unplayed' : ''}><Clock3 size={11} aria-hidden="true" />{hours == null ? '—' : hours > 0 ? `${formatHours(hours)} played` : 'Unplayed'}</span>
      </div>}
      {!compact && beat && <div className="tile-beat" title="IGDB time to beat">{beat}</div>}
      {!compact && card.dlc.length > 0 && <details className="tile-dlc"><summary><Layers size={11} aria-hidden="true" />{card.dlc.length} DLC / expansions</summary><ul>
        {card.dlc.map(item => <li key={item.igdb_id}>{item.name}</li>)}</ul></details>}
    </div>
  </article>;
}
