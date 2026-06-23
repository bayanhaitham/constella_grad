import { Bell, CheckCircle2, FolderKanban, Workflow } from "lucide-react";
import { formatRelativeTime } from "./dashboard-utils";

const ICONS = {
  project: FolderKanban,
  alert_resolved: CheckCircle2,
  task_status_updated: Workflow,
};

export default function ActivityRow({ item }) {
  const Icon = ICONS[item?.type] || Bell;

  return (
    <article className="co-activity-row">
      <span className="co-activity-icon" aria-hidden="true">
        <Icon size={15} />
      </span>
      <div>
        <h3>{item?.title || "Workspace update"}</h3>
        <p>
          {formatRelativeTime(item?.created_at)}
          {item?.project_name ? ` · ${item.project_name}` : ""}
        </p>
      </div>
    </article>
  );
}
