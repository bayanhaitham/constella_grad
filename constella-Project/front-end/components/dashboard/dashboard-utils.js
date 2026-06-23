export const EMPTY_MANAGER_DATA = {
  kpis: {
    active_projects: 0,
    projects_at_risk: 0,
    open_alerts: 0,
    overdue_tasks: 0,
    unassigned_tasks: 0,
    average_team_utilization: 0,
    team_workload: 0,
  },
  ai_insights: [],
  active_projects: [],
  completed_projects: [],
  project_health: [],
  alerts: [],
  team_capacity: [],
  skill_gaps: [],
  skill_intelligence: { most_needed: [], most_available: [] },
  upcoming_deadlines: [],
  recent_activity: [],
};

export const EMPTY_EMPLOYEE_DATA = {
  kpis: {
    active_tasks: 0,
    due_this_week: 0,
    overdue_tasks: 0,
    completed_this_month: 0,
    learning_paths: 0,
    notifications: 0,
  },
  todays_focus: [],
  my_tasks: [],
  my_projects: [],
  learning: [],
  notifications: [],
  skill_profile: {},
};

export function safeNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : 0;
}

export function pluralize(count, singular, plural = `${singular}s`) {
  return `${count} ${count === 1 ? singular : plural}`;
}

export function clampPercent(value) {
  return Math.max(0, Math.min(100, safeNumber(value)));
}

export function formatDate(value) {
  if (!value) return "No date";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
  }).format(date);
}

export function formatRelativeTime(value) {
  if (!value) return "Just now";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Just now";
  const diffMs = date.getTime() - Date.now();
  const absMs = Math.abs(diffMs);
  const units = [
    ["day", 86400000],
    ["hour", 3600000],
    ["minute", 60000],
  ];
  for (const [unit, ms] of units) {
    if (absMs >= ms) {
      return new Intl.RelativeTimeFormat("en-US", { numeric: "auto" }).format(
        Math.round(diffMs / ms),
        unit
      );
    }
  }
  return "Just now";
}

export function greeting() {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

export function firstName(user) {
  return String(user?.name || "there").trim().split(/\s+/)[0] || "there";
}

export function toneForSeverity(value) {
  const key = String(value || "").toLowerCase();
  if (["critical", "high", "overdue", "delayed"].includes(key)) return "danger";
  if (["warning", "medium", "blocked", "at risk"].includes(key)) return "warning";
  if (["success", "on track", "complete", "completed"].includes(key)) return "success";
  return "info";
}

export function healthTone(value) {
  if (value === "Delayed") return "danger";
  if (value === "At Risk") return "warning";
  return "success";
}

export function deadlineStatus(deadlineValue) {
  const deadline = new Date(deadlineValue);
  if (!deadlineValue || Number.isNaN(deadline.getTime())) return "Due Soon";
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  deadline.setHours(0, 0, 0, 0);
  const diffDays = Math.round((deadline.getTime() - today.getTime()) / 86400000);
  if (diffDays < 0) return "Overdue";
  if (diffDays === 0) return "Due Today";
  if (diffDays === 1) return "Due Tomorrow";
  return "Due Soon";
}

export function buildProjectHref(projectId, taskId) {
  const params = new URLSearchParams();
  if (projectId) params.set("projectId", String(projectId));
  if (taskId) params.set("taskId", String(taskId));
  return params.toString() ? `/projects?${params.toString()}` : "/projects";
}
