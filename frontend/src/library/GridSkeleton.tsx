export function GridSkeleton() {
  return <div className="tile-grid" aria-hidden="true">{Array.from({ length: 12 }, (_, index) => <div className="tile" key={index}><div className="tile-art skeleton" />
    <div className="skeleton skeleton-line" /></div>)}</div>;
}
