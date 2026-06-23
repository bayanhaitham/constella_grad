import Link from "next/link";
import ActivityRow from "./ActivityRow";
import DashboardEmptyState from "./DashboardEmptyState";

export default function RecentActivity({ items }) {
  const visibleItems = Array.isArray(items) ? items.slice(0, 5) : [];

  return (
    <section className="co-panel" aria-labelledby="activity-title">
      <div className="co-section-heading co-section-heading-row">
        <div>
          <h2 id="activity-title">Recent Activity</h2>
          <p>Latest updates across your workspace.</p>
        </div>
        <Link href="/notifications" className="co-link">
          View notifications
        </Link>
      </div>
      <div className="co-feed">
        {visibleItems.length ? (
          visibleItems.map((item, index) => (
            <ActivityRow key={`${item.type || "activity"}-${item.created_at || index}`} item={item} />
          ))
        ) : (
          <DashboardEmptyState title="No recent activity.">
            Workspace updates will appear here.
          </DashboardEmptyState>
        )}
      </div>
    </section>
  );
}
