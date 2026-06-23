export default function DashboardSkeleton() {
  return (
    <main className="co-dashboard" aria-label="Loading dashboard">
      <div className="co-skeleton co-skeleton-header" />
      <div className="co-top-grid">
        <div className="co-panel co-skeleton-panel">
          <span />
          <span />
          <span />
        </div>
        <div className="co-panel co-skeleton-panel is-summary">
          <span />
          <span />
          <span />
          <span />
        </div>
      </div>
      <div className="co-skeleton-grid">
        <div className="co-panel co-skeleton-card" />
        <div className="co-panel co-skeleton-card" />
        <div className="co-panel co-skeleton-card" />
      </div>
      <div className="co-bottom-grid">
        <div className="co-panel co-skeleton-panel" />
        <div className="co-panel co-skeleton-panel" />
      </div>
    </main>
  );
}
