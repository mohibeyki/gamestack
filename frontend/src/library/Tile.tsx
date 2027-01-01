import { CSSProperties, MouseEvent } from 'react';
import { useDraggable } from '@dnd-kit/core';
import { Bookmark, Check, Eye, EyeOff, Gamepad2, Layers, MoveRight, Pin, Star, Target, Trophy } from 'lucide-react';
import { Column } from '../api';
import { coverOf, Entry, NO_ACHIEVEMENTS_LABEL, hoursPlayed, distinctStores, hueOf, isWishlist, lastPlayed, playtimeUnknown, psnStores, storeLabel } from '../cards';
import { discountLabel, timeAgo, livePrice } from '../format';
import { TARGET_LABEL } from '../completion';
import { ProviderIcon } from '../providerIcons';

const RING = 'M50 132.083H8A6.75 6.75 0 0 1 1.25 125.333V8A6.75 6.75 0 0 1 8 1.25H92A6.75 6.75 0 0 1 98.75 8V125.333A6.75 6.75 0 0 1 92 132.083H50';

export function Tile({ entry, compact, showLastPlayed, pinned, menuOpen, columns, selecting, selected, onOpen, onToggleMenu, onMove, onHide, onUnhide }: {
  entry: Entry; compact: boolean; showLastPlayed?: boolean; pinned?: boolean; menuOpen: boolean; columns: Column[]; selecting: boolean; selected: boolean;
  onOpen: (event: MouseEvent) => void; onToggleMenu: () => void; onMove: (column: Column) => void;
  onHide?: () => void;
  onUnhide?: () => void;
}) {
  const { card, column } = entry;
  const { listeners, setNodeRef, isDragging } = useDraggable({ id: `card-${card.id}`, disabled: selecting });
  const hours = hoursPlayed(card);
  const unknown = playtimeUnknown(card);
  const cover = coverOf(card);
  const platinum = card.platinum === true;
  const price = card.price && livePrice(card.price);
  const discount = price?.on_sale ? price.discount_pct : 0;
  const platinumLabel = card.no_achievements ? NO_ACHIEVEMENTS_LABEL : 'Platinum or 100% complete';
  const wishlist = isWishlist(column.name);
  const percent = card.achievement_percent;
  const psPlus = psnStores(card).some(store => store.ps_plus);
  const stores = distinctStores(card);
  const manyStores = stores.length > 1;
  const ownedOn = `on ${stores.join(', ')}`;
  const hue = hueOf(card.game.name);
  const year = card.game.release_date?.slice(0, 4);
  return <article ref={setNodeRef} {...listeners} className={`tile ${isDragging ? 'is-dragging' : ''} ${menuOpen ? 'menu-open' : ''} ${selected ? 'is-selected' : ''} ${platinum ? 'is-platinum' : ''} ${card.target === 'endless' ? 'is-endless' : ''} ${selecting ? 'is-selecting' : ''}`}>
    <div className="tile-art" style={{ '--hue': hue } as CSSProperties}>
      <button className="tile-open" onClick={onOpen} aria-label={manyStores ? `${card.game.name}, ${ownedOn}` : card.game.name} aria-describedby={`tile-info-${card.id}`} aria-pressed={selecting ? selected : undefined} title={card.game.name}>
        {cover ? <img src={cover} alt="" loading="lazy" draggable={false} /> : <span className="tile-fallback"><Gamepad2 size={22} aria-hidden="true" /><span>{card.game.name}</span></span>}
      </button>
      {percent != null && <svg className="tile-ring" viewBox="0 0 100 133.333" preserveAspectRatio="none" role="progressbar" aria-label="Achievements earned" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <path className="ring-track" d={RING} pathLength={100} />
        <path className="ring-fill" d={RING} pathLength={100} strokeDasharray={`${percent} 100`} />
      </svg>}
      {(discount > 0 || manyStores || platinum || psPlus || card.target) && <span className="tile-badges">
        {discount > 0 && <span className="tile-badge is-sale" title="On sale on Steam">{discountLabel(discount)}</span>}
        {manyStores && <span className="tile-badge tile-stores" title={ownedOn}>{stores.map(store => <ProviderIcon key={store} provider={store.toLowerCase()} size={12} mono />)}</span>}
        {platinum && <span className="tile-badge is-platinum" role="img" title={platinumLabel} aria-label={platinumLabel}><Trophy size={11} aria-hidden="true" /></span>}
        {psPlus && <span className="tile-badge" title="PS Plus monthly game">PS Plus</span>}
        {card.target && <span className="tile-badge is-target" role="img" title={`Target: ${TARGET_LABEL[card.target]}`} aria-label={`Target: ${TARGET_LABEL[card.target]}`}>{card.target === 'endless' ? <span aria-hidden="true">∞</span> : <Target size={11} aria-hidden="true" />}</span>}
      </span>}
      {wishlist && <span className="tile-wishlist" role="img" title="Wishlist" aria-label="Wishlist"><span className="tile-fold"><Bookmark size={12} fill="currentColor" aria-hidden="true" /></span></span>}
      {card.user_rating != null && <span className="tile-rating" aria-label={`Your rating: ${card.user_rating} out of 5`}>
        <Star size={11} fill="currentColor" aria-hidden="true" />{card.user_rating}/5</span>}
      {selecting && <span className={`tile-check ${selected ? 'is-on' : ''}`} aria-hidden="true">{selected && <Check size={14} />}</span>}
      {!selecting && <button className="tile-move" aria-label={`Move ${card.game.name}`} aria-expanded={menuOpen} onClick={onToggleMenu}><MoveRight size={13} aria-hidden="true" /><span className="tile-move-text">Move</span></button>}
      {!selecting && onUnhide && <button className="tile-unhide" aria-label={`Unhide ${card.game.name}`} onClick={onUnhide}><Eye size={13} aria-hidden="true" /><span className="tile-move-text">Unhide</span></button>}
      {menuOpen && !selecting && <div className="tile-menu" role="menu" aria-label={`Move ${card.game.name} to`}>
        {columns.map(target => <button key={target.id} role="menuitemradio" aria-checked={target.id === column.id} disabled={target.id === column.id} onClick={() => onMove(target)}>
          {target.name}{target.id === column.id && <Check size={14} aria-hidden="true" />}</button>)}
        {onHide && <><div className="tile-menu-sep" role="separator" /><button role="menuitem" onClick={onHide}>Hide<EyeOff size={14} aria-hidden="true" /></button></>}
      </div>}
    </div>
    <div className="tile-body">
      <span id={`tile-info-${card.id}`} className="sr-only">{column.name}</span>
      <div className="tile-name" title={card.game.name}>{card.game.name}</div>
      {!compact && <div className="tile-meta">
        <span>{percent != null ? <><Trophy size={11} aria-label="Achievement progress" />{percent}%</> : <>{storeLabel(card)}{year ? ` · ${year}` : ''}</>}</span>
        {hours === 0 && !unknown && <span className="is-unplayed">Unplayed</span>}
      </div>}
      {!compact && showLastPlayed && <div className="tile-last"><span>{lastPlayed(card) > 0 ? `Played ${timeAgo(lastPlayed(card))}` : hours || unknown ? '' : 'Not played yet'}</span>
        {pinned && <span className="tile-pin" title="In your Playing status"><Pin size={11} aria-hidden="true" />Pinned</span>}</div>}
      {!compact && card.dlc.length > 0 && <details className="tile-dlc"><summary><Layers size={11} aria-hidden="true" />{card.dlc.length} DLC / expansions</summary><ul>
        {card.dlc.map(item => <li key={item.igdb_id}>{item.name}</li>)}</ul></details>}
    </div>
  </article>;
}
