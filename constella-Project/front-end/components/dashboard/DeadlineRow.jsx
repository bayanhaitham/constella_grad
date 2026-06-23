import Link from "next/link";
import { buildProjectHref, deadlineStatus, formatDate, toneForSeverity } from "./dashboard-utils";

export default function DeadlineRow({ task }) {
  const status = task?.status_label || deadlineStatus(task?.deadline);
  const tone = toneForSeverity(status);
  const assignee = task?.assignee || task?.assignee_name || task?.assigned_to || "";
  const projectName = task?.project_name || "Project";

  return (
    <article className="co-list-row">
      <div className="co-list-main">
        <h3>{task?.task_name || task?.name || "Untitled task"}</h3>
        <p>
          {projectName}
          {assignee ? ` · ${assignee}` : ""}
        </p>
      </div>
      <div className="co-list-side">
        <span className={`co-badge co-badge-${tone}`}>{status}</span>
        <span className="co-date">{formatDate(task?.deadline)}</span>
        <Link href={buildProjectHref(task?.project_id, task?.task_id)} className="co-row-link">
          View Task
        </Link>
      </div>
    </article>
  );
}
