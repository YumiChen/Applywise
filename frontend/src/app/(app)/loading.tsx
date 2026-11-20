export default function Loading() {
  return (
    <div className="stack" aria-busy="true" aria-label="Loading">
      <div className="skeleton" style={{ height: 28, width: 220 }} />
      <div className="skeleton" style={{ height: 16, width: 360 }} />
      <div className="skeleton" style={{ height: 160 }} />
    </div>
  );
}
