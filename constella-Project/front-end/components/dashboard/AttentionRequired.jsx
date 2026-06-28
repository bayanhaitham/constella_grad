import AttentionItem from "./AttentionItem";
import DashboardEmptyState from "./DashboardEmptyState";
import { buildProjectHref, pluralize, safeNumber } from "./dashboard-utils";

function normalizeAlert(alert) {
  const type = String(alert?.type || alert?.alert_type || "").toLowerCase();
  const severity = String(alert?.severity || "warning").toLowerCase();
  const isCriticalPath = type.includes("critical_path");
  const isBurnoutWarning = type.includes("burnout");
  const isOverdue = type.includes("overdue") || severity === "critical";
  const taskName = alert?.task_name || "";
  const projectName = alert?.project_name || "";
  const title = isCriticalPath
    ? "Critical path delay"
    : isBurnoutWarning
      ? "Burnout warning"
    : isOverdue
      ? "Overdue task"
      : type.includes("blocked")
        ? "Blocked task"
        : "Delivery alert";

  return {
    key: `alert-${alert?.alert_id || alert?.id || `${projectName}-${taskName}`}`,
    severity,
    severityLabel:
      isCriticalPath || severity === "critical"
        ? "Critical"
        : severity === "high"
          ? "High"
          : "Warning",
    title,
    description:
      alert?.description ||
      (taskName
        ? `${taskName} may affect downstream delivery.`
        : "A delivery alert needs review."),
    projectName,
    taskName,
    cta: "Review Alert",
    href: alert?.alert_id
      ? `/notifications?openAlert=${alert.alert_id}`
      : type.includes("blocked") && alert?.task_id
        ? `/notifications?resolveTask=${alert.task_id}`
        : buildProjectHref(alert?.project_id, alert?.task_id),
  };
}

export default function AttentionRequired({ data }) {
  const alerts = Array.isArray(data?.alerts) ? data.alerts : [];
  const teamCapacity = Array.isArray(data?.team_capacity) ? data.team_capacity : [];
  const skillGaps = Array.isArray(data?.skill_gaps) ? data.skill_gaps : [];
  const unassignedTasks = safeNumber(data?.kpis?.unassigned_tasks);

  const items = alerts.slice(0, 3).map(normalizeAlert);

  if (items.length < 3 && unassignedTasks > 0) {
    items.push({
      key: "unassigned-tasks",
      severity: "warning",
      severityLabel: "Warning",
      title: "Unassigned tasks",
      description: `${pluralize(unassignedTasks, "task")} need an owner before delivery can move cleanly.`,
      cta: "Open Team Builder",
      href: "/projects?action=build-team",
    });
  }

  const overloaded = teamCapacity.find(
    (member) => member?.workload_status === "Overloaded"
  );
  if (items.length < 3 && overloaded) {
    items.push({
      key: `capacity-${overloaded.employee_id || overloaded.name}`,
      severity: "warning",
      severityLabel: "Warning",
      title: "Capacity signal",
      description: `${overloaded.name || "A team member"} needs ${safeNumber(overloaded.workload_hours).toFixed(2)} hours/day to meet current deadlines and may need reassignment.`,
      cta: "Review Team",
      href: "/projects?action=build-team",
    });
  }

  if (items.length < 3 && skillGaps.length > 0) {
    items.push({
      key: "skill-gaps",
      severity: "info",
      severityLabel: "Info",
      title: "Skill coverage gap",
      description: `${pluralize(skillGaps.length, "skill gap")} detected across active plans.`,
      cta: "Review Skills",
      href: "/notifications",
    });
  }

  return (
    <section className="co-panel co-attention-panel" aria-labelledby="attention-title">
      <div className="co-section-heading">
        <h2 id="attention-title">Attention Required</h2>
        <p>The most important issues that may affect delivery.</p>
      </div>
      <div className="co-attention-list">
        {items.length ? (
          items.slice(0, 3).map((item) => <AttentionItem key={item.key} item={item} />)
        ) : (
          <DashboardEmptyState title="No critical issues.">
            Your active projects are currently on track.
          </DashboardEmptyState>
        )}
      </div>
    </section>
  );
}
