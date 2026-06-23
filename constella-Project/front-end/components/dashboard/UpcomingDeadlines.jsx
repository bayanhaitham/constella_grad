import Link from "next/link";
import DashboardEmptyState from "./DashboardEmptyState";
import DeadlineRow from "./DeadlineRow";

export default function UpcomingDeadlines({ tasks }) {
  const visibleTasks = Array.isArray(tasks) ? tasks.slice(0, 4) : [];

  return (
    <section className="co-panel" aria-labelledby="deadlines-title">
      <div className="co-section-heading co-section-heading-row">
        <div>
          <h2 id="deadlines-title">Upcoming Deadlines</h2>
          <p>Tasks that need attention soon.</p>
        </div>
        <Link href="/tasks" className="co-link">
          View all tasks
        </Link>
      </div>
      <div className="co-list">
        {visibleTasks.length ? (
          visibleTasks.map((task) => (
            <DeadlineRow key={task.task_id || `${task.project_name}-${task.task_name}`} task={task} />
          ))
        ) : (
          <DashboardEmptyState title="No upcoming deadlines.">
            There are no urgent tasks in the next few days.
          </DashboardEmptyState>
        )}
      </div>
    </section>
  );
}
