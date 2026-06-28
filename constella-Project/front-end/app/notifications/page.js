"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Sidebar } from "@/components/ui/modern-side-bar";
import { apiClient } from "@/lib/apiClient";
import { useSessionUser } from "@/lib/auth-client";
import { isProjectManager } from "@/lib/permissions";
import GeneratedTasksModal from "@/components/projects/generated-tasks/GeneratedTasksModal";
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  ClipboardCheck,
  RefreshCw,
  UserRound,
  Workflow,
  X,
} from "lucide-react";

function formatNotificationDate(value) {
  if (!value) return "Just now";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Just now";
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

const ALERT_TYPE_LABELS = {
  task_due_soon: "Due Soon",
  task_overdue: "Overdue",
  task_blocked: "Blocked",
  task_needs_review: "Needs Review",
  task_ready_to_start: "Ready",
  task_critical_path_delay: "Critical Path",
  burnout_warning: "Burnout Warning",
};

const ALERT_SEVERITY_LABELS = {
  medium: "Medium",
  high: "High",
  critical: "Critical",
  info: "Info",
};

const NOTIFICATION_TYPE_LABELS = {
  learning_path_sent: "Learning Path",
  task_assigned: "Assignment",
  task_unassigned: "Assignment",
  task_status_updated: "Task Status",
  task_timeline_updated: "Timeline",
  alert_resolved: "Alert Resolved",
  project_completed: "Project Completed",
};

function isResolutionNotification(item) {
  return item?.type === "alert_resolved";
}

const ALERT_ACTION_CONFIG = {
  task_due_soon: {
    mainLabel: "View Task Timeline",
    secondary: ["change_status", "mark_resolved"],
  },
  task_overdue: {
    mainLabel: "View Task Timeline",
    secondary: ["change_status", "reassign_task", "mark_resolved"],
  },
  task_blocked: {
    mainLabel: "View Task Timeline",
    secondary: ["change_status", "mark_resolved"],
  },
  task_needs_review: {
    mainLabel: "Review Completion",
    secondary: ["mark_resolved"],
  },
  task_critical_path_delay: {
    mainLabel: "View Task Timeline",
    secondary: ["change_status", "reassign_task", "mark_resolved"],
  },
  task_ready_to_start: {
    mainLabel: "View Task Timeline",
    secondary: [],
    informational: true,
  },
  burnout_warning: {
    mainLabel: "Adjust Task Timeline",
    secondary: ["reassign_task", "extend_deadline", "mark_resolved"],
  },
};

const SECONDARY_ACTION_LABELS = {
  extend_deadline: "Extend Deadline",
  change_status: "Change Task Status",
  reassign_task: "Reassign Task",
  view_blocking_tasks: "View Blocking Tasks",
  view_downstream_tasks: "View Downstream Tasks",
  mark_resolved: "Mark as Resolved",
};

const TASK_STATUS_OPTIONS = [
  "Blocked",
  "In Progress",
  "Done",
  "Delayed",
];

const BLOCKED_RESOLUTION_STATUS_OPTIONS = [
  "In Progress",
  "Review",
  "Not Started",
  "Delayed",
  "Done",
];

const HOURS_PER_DAY = Number.parseInt(
  process.env.NEXT_PUBLIC_TASK_HOURS_PER_DAY || "8",
  10
);

function toNumber(value, fallback) {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function mapDbTaskToAnalysis(task) {
  const startOffset = Math.max(0, toNumber(task.start_days_from_kickoff, 0));
  let duration = toNumber(task.duration_days, null);
  if (!Number.isFinite(duration)) {
    const estimatedHours = toNumber(task.estimated_hours, null);
    if (Number.isFinite(estimatedHours)) {
      duration = Math.max(1, Math.ceil(estimatedHours / HOURS_PER_DAY));
    } else {
      duration = 1;
    }
  }
  return {
    id: task.task_id ?? task.id,
    task_id: task.task_id ?? task.id,
    name: task.name?.trim() || "Untitled task",
    description: task.description || "",
    status: task.status || "todo",
    category: task.category || "",
    tag: task.tag || "",
    progress: task.progress ?? 0,
    assignedTo: task.assignedTo ?? task.assigned_to ?? null,
    assigned_to: task.assigned_to ?? task.assignedTo ?? null,
    assigneeIds: Array.isArray(task.assigneeIds) ? task.assigneeIds : [],
    memberIds: Array.isArray(task.memberIds) ? task.memberIds : [],
    assignees: Array.isArray(task.assignees) ? task.assignees : [],
    members: Array.isArray(task.members) ? task.members : [],
    depends_on: Array.isArray(task.depends_on)
      ? task.depends_on.filter(Boolean)
      : [],
    skills: Array.isArray(task.skills) ? task.skills.filter(Boolean) : [],
    start_days_from_kickoff: startOffset,
    duration_days: Math.max(1, duration),
  };
}

function getAlertConfig(alert) {
  return (
    ALERT_ACTION_CONFIG[alert?.alert_type] || {
      mainLabel: "View Task Timeline",
      secondary: ["mark_resolved"],
    }
  );
}

function isInformationalAlert(alert) {
  return getAlertConfig(alert).informational === true;
}

function isAlertPending(alert) {
  return Boolean(alert && !alert.is_resolved && !isInformationalAlert(alert));
}

function canResolveAlert(alert, isManager) {
  return Boolean(isManager && isAlertPending(alert));
}

function buildTaskBackedAlert(task) {
  if (!task) return null;
  const assignees = Array.isArray(task.assignees) ? task.assignees : [];
  const assigned = assignees[0] || {};
  const status = String(task.status || "").trim();
  const isBlocked = status.toLowerCase() === "blocked";
  return {
    alert_id: null,
    alert_type: isBlocked ? "task_blocked" : "task_status_updated",
    severity: isBlocked ? "high" : "medium",
    is_resolved: false,
    status: "open",
    task_id: task.task_id,
    project_id: task.project_id,
    task_name: task.task_name || task.name || "Untitled task",
    project_name: task.project_name || "",
    employee_id: assigned.id || assigned.employee_id || task.owner_employee_id || "",
    employee_name: assigned.name || assigned.full_name || assigned.email || "Not assigned",
    message: isBlocked
      ? "Task is blocked and needs project manager review."
      : "Review this task before resolving.",
    synthetic: true,
  };
}

function buildInboxItems(notifications, alerts) {
  const mappedNotifications = notifications
    .filter((item) => item?.type !== "task_blocked")
    .map((item) => ({
      id: `notification-${item.id}`,
      source: "notification",
      createdAt: item.created_at,
      isPending: !item.is_read && !isResolutionNotification(item),
      isResolution: isResolutionNotification(item),
      pillTone: "notification",
      typeLabel:
        NOTIFICATION_TYPE_LABELS[item.type] ||
        String(item.type || "Notification").replace(/_/g, " "),
      title: item.title || "Notification",
      raw: item,
    }));

  const mappedAlerts = alerts.map((item) => ({
    id: `alert-${item.alert_id}`,
    source: "alert",
    createdAt: item.alert_date,
    isPending: isAlertPending(item),
    pillTone: String(item.severity || "medium").toLowerCase(),
    typeLabel: ALERT_TYPE_LABELS[item.alert_type] || "Alert",
    title: item.message || "Alert",
    raw: item,
  }));

  return [...mappedAlerts, ...mappedNotifications].sort((a, b) => {
    const left = new Date(a.createdAt || 0).getTime();
    const right = new Date(b.createdAt || 0).getTime();
    return right - left;
  });
}

function getItemProject(item) {
  if (item?.source === "alert") {
    const projectId = item.raw?.project_id || item.raw?.related_project?.id || "unknown";
    const projectName =
      item.raw?.project_name ||
      item.raw?.related_project?.name ||
      (projectId !== "unknown" ? `Project ${projectId}` : "General");
    return {
      id: projectId !== "unknown" ? `project-${projectId}` : "general",
      name: projectName,
      isGeneral: projectId === "unknown",
    };
  }

  return {
    id: "general",
    name: "General",
    isGeneral: true,
  };
}

function groupInboxItemsByProject(items = []) {
  const groupMap = new Map();

  items.forEach((item) => {
    const project = getItemProject(item);
    const group = groupMap.get(project.id) || {
      id: project.id,
      name: project.name,
      isGeneral: project.isGeneral,
      items: [],
      pendingCount: 0,
      alertCount: 0,
      latestAt: 0,
    };
    const timestamp = new Date(item.createdAt || 0).getTime() || 0;
    group.items.push(item);
    group.pendingCount += item.isPending ? 1 : 0;
    group.alertCount += item.source === "alert" && item.isPending ? 1 : 0;
    group.latestAt = Math.max(group.latestAt, timestamp);
    groupMap.set(project.id, group);
  });

  return Array.from(groupMap.values())
    .map((group) => ({
      ...group,
      items: group.items.sort((left, right) => {
        if (left.isPending !== right.isPending) return left.isPending ? -1 : 1;
        return (
          (new Date(right.createdAt || 0).getTime() || 0) -
          (new Date(left.createdAt || 0).getTime() || 0)
        );
      }),
    }))
    .sort((left, right) => {
      if (left.isGeneral !== right.isGeneral) return left.isGeneral ? 1 : -1;
      if (left.pendingCount !== right.pendingCount) return right.pendingCount - left.pendingCount;
      return right.latestAt - left.latestAt;
    });
}

function NotificationsContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user } = useSessionUser({ requireAuth: true });
  const isManager = isProjectManager(user);

  const queryOpenAlert = searchParams?.get("openAlert");
  const queryResolveTask = searchParams?.get("resolveTask");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notifications, setNotifications] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [activeTab, setActiveTab] = useState("all");
  const [selectedInboxGroupId, setSelectedInboxGroupId] = useState("");
  const [markingId, setMarkingId] = useState(null);
  const [selectedAlert, setSelectedAlert] = useState(null);
  const [resolutionNote, setResolutionNote] = useState("");
  const [isResolving, setIsResolving] = useState(false);
  const [statusDraft, setStatusDraft] = useState("");
  const [isStatusSaving, setIsStatusSaving] = useState(false);
  const [modalMessage, setModalMessage] = useState("");
  const [workloadCandidates, setWorkloadCandidates] = useState([]);
  const [replacementEmployeeId, setReplacementEmployeeId] = useState("");
  const [extendedDeadline, setExtendedDeadline] = useState("");
  const [isWorkloadSaving, setIsWorkloadSaving] = useState(false);
  const [workloadActionApplied, setWorkloadActionApplied] = useState(false);

  // Timeline overlay state
  const [timelineAlert, setTimelineAlert] = useState(null);
  const [timelineAnalysis, setTimelineAnalysis] = useState(null);
  const [timelineLoading, setTimelineLoading] = useState(false);
  const [timelineSaving, setTimelineSaving] = useState(false);
  const [timelineUpdated, setTimelineUpdated] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function loadInbox({ showLoading = false } = {}) {
      if (showLoading) {
        setLoading(true);
      }
      if (!cancelled) {
        setError("");
      }
      try {
        const [notificationsResult, alertsResult] = await Promise.allSettled([
          apiClient("/projects/notifications/me", { method: "GET" }),
          apiClient("/projects/alerts/me", { method: "GET" }),
        ]);
        if (cancelled) return;
        const nextNotifications =
          notificationsResult.status === "fulfilled" &&
          Array.isArray(notificationsResult.value?.notifications)
            ? notificationsResult.value.notifications
            : [];
        const nextAlerts =
          alertsResult.status === "fulfilled" &&
          Array.isArray(alertsResult.value?.alerts)
            ? alertsResult.value.alerts
            : [];

        setNotifications(nextNotifications);
        setAlerts(nextAlerts);

        const errors = [];
        if (notificationsResult.status === "rejected") {
          errors.push("messages");
        }
        if (alertsResult.status === "rejected") {
          errors.push("alerts");
        }
        if (errors.length) {
          setError(`Some inbox sections could not be loaded: ${errors.join(" and ")}.`);
        }
      } catch {
        if (cancelled) return;
        setError("Failed to load inbox.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    loadInbox({ showLoading: true });
    const timer = window.setInterval(() => {
      loadInbox();
    }, 30000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  const unreadNotificationCount = useMemo(
    () => notifications.filter((item) => !item?.is_read).length,
    [notifications]
  );

  const activeAlertCount = useMemo(
    () => alerts.filter((item) => isAlertPending(item)).length,
    [alerts]
  );

  const inboxItems = useMemo(
    () => buildInboxItems(notifications, alerts),
    [notifications, alerts]
  );

  const visibleItems = useMemo(() => {
    if (activeTab === "notifications") {
      return inboxItems.filter((item) => item.source === "notification");
    }
    if (activeTab === "alerts") {
      return inboxItems.filter((item) => item.source === "alert");
    }
    return inboxItems;
  }, [activeTab, inboxItems]);

  const visibleGroups = useMemo(
    () => groupInboxItemsByProject(visibleItems),
    [visibleItems]
  );

  useEffect(() => {
    if (!visibleGroups.length) {
      setSelectedInboxGroupId("");
      return;
    }
    if (!visibleGroups.some((group) => group.id === selectedInboxGroupId)) {
      setSelectedInboxGroupId(visibleGroups[0].id);
    }
  }, [selectedInboxGroupId, visibleGroups]);

  const selectedInboxGroup =
    visibleGroups.find((group) => group.id === selectedInboxGroupId) ||
    visibleGroups[0] ||
    null;

  // Auto-open alert panel from URL param
  useEffect(() => {
    if (queryOpenAlert && inboxItems.length > 0 && !selectedAlert) {
      const alert = inboxItems.find(
        (item) =>
          item.source === "alert" &&
          String(item.raw?.alert_id) === String(queryOpenAlert) &&
          canResolveAlert(item.raw, isManager)
      );
      if (alert) {
        openResolveAlert(alert.raw);
      } else {
        router.replace("/notifications");
      }
    }
  }, [queryOpenAlert, inboxItems, selectedAlert, isManager, router]);

  useEffect(() => {
    if (!queryResolveTask || selectedAlert || !isManager) return;
    let cancelled = false;

    async function openTaskResolver() {
      const existing = inboxItems.find(
        (item) =>
          item.source === "alert" &&
          String(item.raw?.task_id) === String(queryResolveTask) &&
          canResolveAlert(item.raw, isManager)
      );
      if (existing) {
        openResolveAlert(existing.raw);
        return;
      }

      try {
        const data = await apiClient(`/tasks/${queryResolveTask}`, { method: "GET" });
        if (cancelled) return;
        const alert = buildTaskBackedAlert(data?.task);
        if (alert) {
          openResolveAlert(alert);
        } else {
          router.replace("/notifications");
        }
      } catch (err) {
        if (!cancelled) {
          setError(err?.message || "Unable to load task resolver.");
          router.replace("/notifications");
        }
      }
    }

    openTaskResolver();
    return () => {
      cancelled = true;
    };
  }, [queryResolveTask, inboxItems, selectedAlert, isManager, router]);

  async function handleMarkRead(notificationId) {
    setMarkingId(notificationId);
    try {
      const data = await apiClient("/projects/notifications/read", {
        method: "PATCH",
        body: JSON.stringify({ notification_id: notificationId }),
      });
      const updated = data?.notification;
      setNotifications((prev) =>
        prev.map((item) => (item.id === notificationId && updated ? updated : item))
      );
    } catch (err) {
      setError(err?.message || "Failed to update notification.");
    } finally {
      setMarkingId(null);
    }
  }

  function openResolveAlert(alert) {
    setSelectedAlert(alert);
    setResolutionNote(alert?.resolution_note || "");
    setStatusDraft(alert?.alert_type === "task_needs_review" ? "Done" : "In Progress");
    setModalMessage("");
    setTimelineUpdated(false);
    setWorkloadCandidates([]);
    setReplacementEmployeeId("");
    setExtendedDeadline("");
    setWorkloadActionApplied(false);
    if (alert?.alert_type === "burnout_warning") {
      loadWorkloadCandidates(alert);
    }
  }

  async function loadWorkloadCandidates(alert) {
    try {
      const data = await apiClient(
        `/tasks/${alert.task_id}/recommended-assignees`,
        { method: "GET" }
      );
      const candidates = (Array.isArray(data?.candidates) ? data.candidates : [])
        .filter(
          (employee) =>
            String(employee.employee_id || employee.id) !== String(alert?.employee_id)
        )
        .filter((employee) => toNumber(employee.projected_workload_hours, 0) <= 8.5);
      setWorkloadCandidates(candidates);
      setReplacementEmployeeId(
        String(candidates[0]?.employee_id || candidates[0]?.id || "")
      );
    } catch (err) {
      setModalMessage(err?.message || "Failed to load available employees.");
    }
  }

  function closeResolveAlert() {
    if (isResolving || isStatusSaving || isWorkloadSaving) return;
    setSelectedAlert(null);
    setResolutionNote("");
    setModalMessage("");
    setTimelineUpdated(false);
    setWorkloadCandidates([]);
    setReplacementEmployeeId("");
    setExtendedDeadline("");
    setWorkloadActionApplied(false);
    if (queryOpenAlert || queryResolveTask) {
      router.replace("/notifications");
    }
  }

  // ─── Timeline overlay handlers ───────────────────────────────────────────

  async function handleOpenTimeline(alert) {
    if (!alert?.project_id) {
      setModalMessage("This alert is not linked to a project.");
      return;
    }
    setTimelineLoading(true);
    setTimelineAlert(alert);
    setTimelineAnalysis(null);
    try {
      const data = await apiClient(`/projects/${alert.project_id}`, {
        method: "GET",
      });
      const rawTasks = Array.isArray(data?.tasks) ? data.tasks : [];
      const mappedTasks = rawTasks.map(mapDbTaskToAnalysis);
      const analysis = {
        project_name: data?.name || "Project",
        project_id: alert.project_id,
        analysis: {
          tasks: mappedTasks,
          original_tasks: mappedTasks,
        },
      };
      setTimelineAnalysis(analysis);
    } catch (err) {
      setModalMessage(err?.message || "Failed to load project timeline.");
      setTimelineAlert(null);
    } finally {
      setTimelineLoading(false);
    }
  }

  async function handleSaveTimeline(updated) {
    const projectId = timelineAlert?.project_id;
    const projectName = timelineAnalysis?.project_name || "Project";
    if (!projectId) throw new Error("No project linked to this alert.");

    setTimelineSaving(true);
    try {
      await apiClient("/projects/save", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          name: projectName,
          tasks: updated?.analysis?.tasks || [],
        }),
      });
      // Mark timeline as updated, close overlay — resolve panel stays open
      setTimelineUpdated(true);
      setTimelineAlert(null);
      setTimelineAnalysis(null);
    } catch (err) {
      throw err;
    } finally {
      setTimelineSaving(false);
    }
  }

  function handleCloseTimeline() {
    setTimelineAlert(null);
    setTimelineAnalysis(null);
  }

  async function handleWorkloadReassign(employeeIdOverride = "") {
    const targetEmployeeId = String(employeeIdOverride || replacementEmployeeId || "");
    if (!selectedAlert?.task_id || !targetEmployeeId) {
      setModalMessage("Select an employee before reassigning the task.");
      return;
    }
    const employee = workloadCandidates.find(
      (candidate) =>
        String(candidate.employee_id || candidate.id) === targetEmployeeId
    );
    setIsWorkloadSaving(true);
    setModalMessage("");
    try {
      await apiClient(`/tasks/${selectedAlert.task_id}`, {
        method: "PATCH",
        body: JSON.stringify({ assignee_ids: [targetEmployeeId] }),
      });
      const note = `Task reassigned from ${selectedAlert.employee_name || "the overloaded employee"} to ${employee?.name || employee?.email || "another employee"}.`;
      setResolutionNote(note);
      setWorkloadActionApplied(true);
      setModalMessage("Task reassigned. Confirm resolution after reviewing the updated workload.");
    } catch (err) {
      setModalMessage(err?.message || "Failed to reassign the task.");
    } finally {
      setIsWorkloadSaving(false);
    }
  }

  async function handleWorkloadDeadlineExtension() {
    if (!selectedAlert?.task_id || !extendedDeadline) {
      setModalMessage("Choose a new deadline first.");
      return;
    }
    setIsWorkloadSaving(true);
    setModalMessage("");
    try {
      await apiClient(`/tasks/${selectedAlert.task_id}`, {
        method: "PATCH",
        body: JSON.stringify({ deadline: extendedDeadline }),
      });
      setResolutionNote(`Task deadline extended to ${extendedDeadline} to reduce required daily workload.`);
      setWorkloadActionApplied(true);
      setModalMessage("Deadline updated. Confirm resolution after reviewing the updated workload.");
    } catch (err) {
      setModalMessage(err?.message || "Failed to extend the task deadline.");
    } finally {
      setIsWorkloadSaving(false);
    }
  }

  function handleReassignNavigate(alert) {
    const params = new URLSearchParams();
    if (alert?.project_id) params.set("projectId", String(alert.project_id));
    if (alert?.task_id) params.set("taskId", String(alert.task_id));
    params.set("panel", "team");
    params.set("action", "reassign_task");
    router.push(`/projects?${params.toString()}`);
  }

  // ─────────────────────────────────────────────────────────────────────────

  async function handleChangeTaskStatus() {
    if (!selectedAlert?.task_id) {
      setModalMessage("This alert is not linked to a task.");
      return;
    }
    setIsStatusSaving(true);
    setModalMessage("");
    try {
      await apiClient(`/projects/tasks/${selectedAlert.task_id}/status`, {
        method: "PATCH",
        body: JSON.stringify({ status: statusDraft }),
      });
      setModalMessage(
        "Task status updated. The alert will remain active until you mark it as resolved."
      );
    } catch (err) {
      setModalMessage(err?.message || "Failed to update task status.");
    } finally {
      setIsStatusSaving(false);
    }
  }

  async function handleConfirmResolve(alertId) {
    setIsResolving(true);
    setMarkingId(alertId ? `alert-${alertId}` : `task-${selectedAlert?.task_id}`);
    try {
      if (alertId) {
        const data = await apiClient(`/projects/alerts/${alertId}/resolve`, {
          method: "PATCH",
          body: JSON.stringify({
            resolution_note: resolutionNote,
            ...(["task_blocked", "task_needs_review"].includes(selectedAlert?.alert_type)
              ? { next_status: statusDraft || "In Progress" }
              : {}),
          }),
        });
        const updated = data?.alert;
        setAlerts((prev) =>
          prev.map((item) =>
            String(item.alert_id) === String(alertId) && updated ? updated : item
          )
        );
      } else if (selectedAlert?.task_id) {
        await apiClient(`/projects/tasks/${selectedAlert.task_id}/status`, {
          method: "PATCH",
          body: JSON.stringify({ status: statusDraft || "In Progress" }),
        });
      } else {
        throw new Error("No alert or task linked to this resolution.");
      }
      setSelectedAlert(null);
      setResolutionNote("");
      setModalMessage("");
      setTimelineUpdated(false);
      if (queryOpenAlert || queryResolveTask) {
        router.replace("/notifications");
      }
    } catch (err) {
      const msg = err?.message || "Failed to resolve alert.";
      if (msg.includes("NOT_FOUND") || msg.includes("404") || msg.includes("not found")) {
        // Alert no longer exists — remove from local list and close panel
        setAlerts((prev) =>
          prev.filter((item) => String(item.alert_id) !== String(alertId))
        );
        setSelectedAlert(null);
        setResolutionNote("");
        setModalMessage("");
        setTimelineUpdated(false);
        if (queryOpenAlert) {
          router.replace("/notifications");
        }
        setError("This alert no longer exists and has been removed from your inbox.");
      } else {
        setModalMessage(msg);
      }
    } finally {
      setIsResolving(false);
      setMarkingId(null);
    }
  }

  const selectedAlertConfig = selectedAlert ? getAlertConfig(selectedAlert) : null;
  const selectedAlertStatus = selectedAlert?.is_resolved
    ? "Resolved"
    : isInformationalAlert(selectedAlert)
      ? "Informational"
      : "Unresolved";
  const selectedAlertTypeLabel =
    ALERT_TYPE_LABELS[selectedAlert?.alert_type] || "Alert";
  const selectedAlertSeverityLabel =
    ALERT_SEVERITY_LABELS[
      String(selectedAlert?.severity || "medium").toLowerCase()
    ] || "Alert";
  const isReviewAlert = selectedAlert?.alert_type === "task_needs_review";
  const isBurnoutAlert = selectedAlert?.alert_type === "burnout_warning";
  const recommendedWorkloadCandidate = isBurnoutAlert
    ? workloadCandidates[0] || null
    : null;

  return (
    <div className="modern-dashboard">
      <Sidebar>
        <div className="ws-shell c-notifications-shell">
          <section className="ws-panel c-notifications-panel">
            <div className="c-notifications-head">
              <div>
                <p className="c-notifications-eyebrow">Inbox</p>
                <h1 className="c-notifications-title">Notifications</h1>
                <p className="c-notifications-subtitle">
                  Track informational messages and deadline alerts from across your work.
                </p>
              </div>
              <div className="c-notifications-summary-grid">
                <div className="c-notifications-summary">
                  <span className="c-notifications-summary-value">
                    {unreadNotificationCount}
                  </span>
                  <span className="c-notifications-summary-label">New Messages</span>
                </div>
                <div className="c-notifications-summary c-notifications-summary--alert">
                  <span className="c-notifications-summary-value">
                    {activeAlertCount}
                  </span>
                  <span className="c-notifications-summary-label">Active Alerts</span>
                </div>
              </div>
            </div>

            <div className="c-inbox-tabs" role="tablist" aria-label="Inbox filters">
              {[
                { id: "all", label: "All" },
                { id: "notifications", label: "Notifications" },
                { id: "alerts", label: "Alerts" },
              ].map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === tab.id}
                  className={`c-inbox-tab${activeTab === tab.id ? " is-active" : ""}`}
                  onClick={() => setActiveTab(tab.id)}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            {loading ? <div className="ws-empty">Loading inbox...</div> : null}
            {!loading && error ? <div className="ws-empty">{error}</div> : null}
            {!loading && !error && visibleItems.length === 0 ? (
              <div className="ws-empty">No inbox items yet.</div>
            ) : null}

            {!loading && !error && visibleItems.length > 0 ? (
              <div className="c-inbox-workspace">
                <aside className="c-inbox-project-list" aria-label="Inbox projects">
                  <div className="c-inbox-project-list-head">
                    <span>Projects</span>
                    <strong>{visibleGroups.length}</strong>
                  </div>
                  <div className="c-inbox-project-buttons">
                    {visibleGroups.map((group) => (
                      <button
                        type="button"
                        key={group.id}
                        className={`c-inbox-project-btn${
                          selectedInboxGroup?.id === group.id ? " is-active" : ""
                        }${group.pendingCount ? " has-pending" : ""}`}
                        onClick={() => setSelectedInboxGroupId(group.id)}
                      >
                        <span className="c-inbox-project-name">
                          {group.name}
                        </span>
                        <span className="c-inbox-project-meta">
                          {group.alertCount ? `${group.alertCount} alerts` : `${group.items.length} items`}
                          {group.pendingCount ? ` · ${group.pendingCount} pending` : ""}
                        </span>
                      </button>
                    ))}
                  </div>
                </aside>

                {selectedInboxGroup ? (
                  <section
                    className={`c-notification-group${selectedInboxGroup.pendingCount ? " has-pending" : ""}`}
                  >
                    <div className="c-notification-group-head">
                      <div className="c-notification-group-title">
                        <span className="c-notification-project-dot" aria-hidden="true" />
                        <div>
                          <span className="c-notification-group-kicker">
                            {selectedInboxGroup.isGeneral ? "General" : "Project"}
                          </span>
                          <h2>{selectedInboxGroup.name}</h2>
                        </div>
                      </div>
                      <div className="c-notification-group-counts">
                        {selectedInboxGroup.alertCount ? <span className="is-alert">{selectedInboxGroup.alertCount} active alerts</span> : null}
                        {selectedInboxGroup.pendingCount ? <span className="is-pending">{selectedInboxGroup.pendingCount} pending</span> : null}
                        <span>{selectedInboxGroup.items.length} total</span>
                      </div>
                    </div>

                    <div className="c-notification-group-items">
                      {selectedInboxGroup.items.map((item) => (
                        <article
                          key={item.id}
                          className={`c-notification-card${item.isPending ? " is-unread" : ""}${
                            item.source === "alert" ? " is-alert" : ""
                          }`}
                        >
                          <div className="c-notification-card-main">
                            <div className="c-notification-card-top">
                              <span
                                className={`c-notification-type c-notification-type--${item.pillTone}`}
                              >
                                {item.typeLabel}
                              </span>
                              <time className="c-notification-time">
                                {formatNotificationDate(item.createdAt)}
                              </time>
                              {item.source === "alert" ? (
                                <span className="c-notification-meta">
                                  {ALERT_SEVERITY_LABELS[
                                    String(item.raw?.severity || "medium").toLowerCase()
                                  ] || "Alert"}
                                </span>
                              ) : null}
                            </div>
                            <h2 className="c-notification-title">{item.title}</h2>
                            {item.source === "alert" ? (
                              <p className="c-notification-context">
                                {item.raw?.task_name || item.raw?.related_task?.name
                                  ? `Task: ${
                                      item.raw.task_name || item.raw.related_task.name
                                    }`
                                  : "Task: Not linked"}
                                {item.raw?.employee_name
                                  ? ` · Assigned to: ${item.raw.employee_name}`
                                  : ""}
                              </p>
                            ) : null}
                            {item.source === "alert" && !item.isPending && item.raw?.resolution_note ? (
                              <div className="c-notification-note">
                                <strong>Manager Note</strong>
                                <span>{item.raw.resolution_note}</span>
                              </div>
                            ) : null}
                            {item.source === "alert" && !item.isPending ? (
                              <p className="c-notification-context">
                                Resolved
                                {item.raw?.resolved_by_name
                                  ? ` by ${item.raw.resolved_by_name}`
                                  : ""}
                                {item.raw?.resolved_at
                                  ? ` · ${formatNotificationDate(item.raw.resolved_at)}`
                                  : ""}
                              </p>
                            ) : null}
                          </div>
                          <div className="c-notification-actions">
                            {item.source === "notification" && item.isPending && !item.isResolution ? (
                              <button
                                type="button"
                                className="ws-btn ghost c-notification-action"
                                onClick={() => handleMarkRead(item.raw.id)}
                                disabled={markingId === item.raw.id}
                              >
                                {markingId === item.raw.id ? "Updating..." : "Mark as read"}
                              </button>
                            ) : null}
                            {item.source === "alert" && canResolveAlert(item.raw, isManager) ? (
                              <button
                                type="button"
                                className="ws-btn c-notification-action c-notification-resolve-btn"
                                onClick={() => openResolveAlert(item.raw)}
                                disabled={markingId === `alert-${item.raw.alert_id}`}
                              >
                                {markingId === `alert-${item.raw.alert_id}`
                                  ? "Updating..."
                                  : "Resolve"}
                              </button>
                            ) : null}
                            <span
                              className={`c-notification-state${
                                item.isPending && !item.isResolution ? " is-pending" : ""
                              }${item.source === "alert" ? " is-alert" : ""}`}
                            >
                              {!item.isPending
                                ? item.source === "alert"
                                  ? isInformationalAlert(item.raw)
                                    ? "Info"
                                    : "Resolved"
                                  : "Seen"
                                : item.isResolution
                                  ? "Resolved"
                                : item.source === "alert"
                                  ? "Active"
                                  : "New"}
                            </span>
                          </div>
                        </article>
                      ))}
                    </div>
                  </section>
                ) : null}
              </div>
            ) : null}
          </section>
        </div>

        {/* ─── Resolve Alert Panel ──────────────────────────────────────────── */}
        {selectedAlert ? (
          <div className="c-resolve-modal-backdrop" role="presentation">
            <section
              className="c-resolve-modal"
              role="dialog"
              aria-modal="true"
              aria-labelledby="resolve-alert-title"
            >
              <div className="c-resolve-modal-head">
                <div className="c-resolve-title-block">
                  <span className="c-resolve-kicker">Project manager workflow</span>
                  <h2 id="resolve-alert-title">Resolve alert</h2>
                  <p>
                    Review the task context, make the needed adjustment, then notify the employee.
                  </p>
                </div>
                <div className="c-resolve-head-actions">
                  <span
                    className={`c-resolve-severity c-resolve-severity--${String(
                      selectedAlert?.severity || "medium"
                    ).toLowerCase()}`}
                  >
                    {selectedAlertSeverityLabel}
                  </span>
                  <button
                    type="button"
                    className="c-resolve-icon-btn"
                    onClick={closeResolveAlert}
                    aria-label="Close resolve alert"
                    disabled={isResolving || isStatusSaving || isWorkloadSaving}
                  >
                    <X size={18} />
                  </button>
                </div>
              </div>

              <div className="c-resolve-alert-card">
                <div className="c-resolve-alert-icon">
                  <AlertTriangle size={20} />
                </div>
                <div>
                  <div className="c-resolve-alert-meta">
                    <span>{selectedAlertTypeLabel}</span>
                    <span>{selectedAlertStatus}</span>
                  </div>
                  <p className="c-resolve-alert-text">
                    {selectedAlert.message || "No alert message available."}
                  </p>
                </div>
              </div>

              <div className="c-resolve-context-grid">
                {[
                  {
                    icon: Workflow,
                    label: "Project",
                    value: selectedAlert.project_name || selectedAlert.related_project?.name || "Not linked",
                  },
                  {
                    icon: ClipboardCheck,
                    label: "Task",
                    value: selectedAlert.task_name || selectedAlert.related_task?.name || "Not linked",
                  },
                  {
                    icon: UserRound,
                    label: "Assigned to",
                    value: selectedAlert.employee_name || "Not assigned",
                  },
                ].map(({ icon: Icon, label, value }) => (
                  <div className="c-resolve-context-item" key={label}>
                    <Icon size={17} />
                    <div>
                      <span>{label}</span>
                      <strong>{value}</strong>
                    </div>
                  </div>
                ))}
              </div>

              {isReviewAlert ? (
                <>
                  <div className="c-resolve-section-head">
                    <span>Review decision</span>
                    <p>Choose the task status to apply, then send a note to the employee.</p>
                  </div>
                  <label className="c-resolve-note c-resolve-review-card" htmlFor="review-next-status">
                    <span>Task status <small>Applied when resolving</small></span>
                    <select
                      id="review-next-status"
                      className="c-resolve-select"
                      value={statusDraft || "Done"}
                      onChange={(event) => setStatusDraft(event.target.value)}
                      disabled={isResolving}
                    >
                      {TASK_STATUS_OPTIONS.map((option) => (
                        <option key={option} value={option}>
                          {option}
                        </option>
                      ))}
                    </select>
                  </label>
                </>
              ) : (
                <>
                  <div className="c-resolve-section-head">
                    <span>Actions</span>
                    <p>Use the controls that match the work you did before resolving the alert.</p>
                  </div>

                  <div className="c-resolve-workflow">
                    {isBurnoutAlert && recommendedWorkloadCandidate ? (
                      <button
                        type="button"
                        className="c-resolve-action-tile c-resolve-recommendation"
                        onClick={() =>
                          handleWorkloadReassign(
                            recommendedWorkloadCandidate.employee_id ||
                              recommendedWorkloadCandidate.id
                          )
                        }
                        disabled={isWorkloadSaving}
                      >
                        <span className="c-resolve-action-icon">
                          <UserRound size={21} />
                        </span>
                        <span>
                          <strong>
                            Recommended: {recommendedWorkloadCandidate.name} · {recommendedWorkloadCandidate.recommendation_score}/100
                          </strong>
                          <small>
                            {recommendedWorkloadCandidate.skill_match_score == null
                              ? "No task skills configured"
                              : `${recommendedWorkloadCandidate.skill_match_score}% skill match`}
                            {" · "}
                            {toNumber(
                              recommendedWorkloadCandidate.projected_workload_hours,
                              0
                            ).toFixed(2)} h/day after assignment
                          </small>
                          <small>
                            {recommendedWorkloadCandidate.matched_skills?.length
                              ? `Matched: ${recommendedWorkloadCandidate.matched_skills.join(", ")}`
                              : "Click to accept this recommendation and reassign."}
                          </small>
                        </span>
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className={`c-resolve-action-tile${timelineUpdated ? " is-complete" : ""}`}
                      onClick={() => handleOpenTimeline(selectedAlert)}
                      disabled={timelineLoading && timelineAlert?.alert_id === selectedAlert.alert_id}
                    >
                      <span className="c-resolve-action-icon">
                        {timelineUpdated ? <CheckCircle2 size={21} /> : <CalendarClock size={21} />}
                      </span>
                      <span>
                        <strong>
                          {timelineLoading && timelineAlert?.alert_id === selectedAlert.alert_id
                            ? "Loading timeline"
                            : timelineUpdated
                              ? "Timeline updated"
                              : selectedAlertConfig?.mainLabel || "View task timeline"}
                        </strong>
                        <small>
                          {timelineUpdated
                            ? "Saved. You can reopen it to review changes."
                            : "Adjust dates, dependencies, and sequencing."}
                        </small>
                      </span>
                    </button>

                    {(selectedAlertConfig?.secondary || []).map((action) => {
                      if (action === "change_status") {
                        return (
                          <div className="c-resolve-status-control" key={action}>
                            <label htmlFor="alert-task-status">Task status</label>
                            <div>
                              <select
                                id="alert-task-status"
                                value={statusDraft}
                                onChange={(event) => setStatusDraft(event.target.value)}
                                disabled={!selectedAlert.task_id || isStatusSaving}
                              >
                                {TASK_STATUS_OPTIONS.map((option) => (
                                  <option key={option} value={option}>{option}</option>
                                ))}
                              </select>
                              <button
                                type="button"
                                className="ws-btn ws-btn-ghost"
                                onClick={handleChangeTaskStatus}
                                disabled={!selectedAlert.task_id || isStatusSaving}
                              >
                                {isStatusSaving ? (
                                  <>
                                    <RefreshCw size={16} />
                                    Updating
                                  </>
                                ) : (
                                  "Update status"
                                )}
                              </button>
                            </div>
                          </div>
                        );
                      }

                      if (action === "reassign_task") {
                        if (isBurnoutAlert) {
                          return (
                            <div className="c-resolve-status-control" key={action}>
                              <label htmlFor="workload-replacement-employee">
                                Reassign task to
                              </label>
                              <div>
                                <select
                                  id="workload-replacement-employee"
                                  value={replacementEmployeeId}
                                  onChange={(event) =>
                                    setReplacementEmployeeId(event.target.value)
                                  }
                                  disabled={isWorkloadSaving || !workloadCandidates.length}
                                >
                                  {!workloadCandidates.length ? (
                                    <option value="">No employees available</option>
                                  ) : null}
                                  {workloadCandidates.map((employee) => (
                                    <option
                                      key={employee.employee_id || employee.id}
                                      value={employee.employee_id || employee.id}
                                    >
                                      {employee.name || employee.email} — {employee.skill_match_score == null ? "No skill data" : `${employee.skill_match_score}% match`} — {toNumber(employee.projected_workload_hours, 0).toFixed(2)} h/day projected
                                    </option>
                                  ))}
                                </select>
                                <button
                                  type="button"
                                  className="ws-btn ws-btn-ghost"
                                  onClick={() => handleWorkloadReassign()}
                                  disabled={isWorkloadSaving || !replacementEmployeeId}
                                >
                                  {isWorkloadSaving ? "Reassigning" : "Reassign task"}
                                </button>
                              </div>
                            </div>
                          );
                        }
                        return (
                          <button
                            type="button"
                            key={action}
                            className="c-resolve-secondary-tile"
                            onClick={() => handleReassignNavigate(selectedAlert)}
                          >
                            <UserRound size={18} />
                            <span>
                              <strong>{SECONDARY_ACTION_LABELS[action] || action}</strong>
                              <small>Open team assignment for this project.</small>
                            </span>
                          </button>
                        );
                      }

                      if (action === "extend_deadline") {
                        return (
                          <div className="c-resolve-status-control" key={action}>
                            <label htmlFor="workload-extended-deadline">
                              Extend task deadline
                            </label>
                            <div>
                              <input
                                id="workload-extended-deadline"
                                type="date"
                                value={extendedDeadline}
                                min={new Date().toISOString().slice(0, 10)}
                                onChange={(event) => setExtendedDeadline(event.target.value)}
                                disabled={isWorkloadSaving}
                              />
                              <button
                                type="button"
                                className="ws-btn ws-btn-ghost"
                                onClick={handleWorkloadDeadlineExtension}
                                disabled={isWorkloadSaving || !extendedDeadline}
                              >
                                {isWorkloadSaving ? "Updating" : "Extend deadline"}
                              </button>
                            </div>
                          </div>
                        );
                      }

                      if (action === "mark_resolved") {
                        return null; // rendered below as the primary confirm action
                      }

                      return null;
                    })}
                  </div>
                </>
              )}

              <label className="c-resolve-note" htmlFor="resolution-note">
                <span>Resolution note <small>Sent to the employee</small></span>
                <textarea
                  id="resolution-note"
                  value={resolutionNote}
                  onChange={(event) => setResolutionNote(event.target.value)}
                  rows={3}
                  placeholder="Describe what action was taken, e.g. deadline extended by 3 days."
                  disabled={isResolving}
                />
              </label>

              {selectedAlert?.alert_type === "task_blocked" ? (
                <label className="c-resolve-note" htmlFor="blocked-next-status">
                  <span>Next task status <small>Applied when resolving</small></span>
                  <select
                    id="blocked-next-status"
                    className="c-resolve-select"
                    value={statusDraft || "In Progress"}
                    onChange={(event) => setStatusDraft(event.target.value)}
                    disabled={isResolving}
                  >
                    {BLOCKED_RESOLUTION_STATUS_OPTIONS.map((option) => (
                      <option key={option} value={option}>
                        {option}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}

              {(selectedAlertConfig?.secondary || []).includes("mark_resolved") && (
                <button
                  type="button"
                  className="c-resolve-confirm"
                  onClick={() => handleConfirmResolve(selectedAlert.alert_id)}
                  disabled={
                    isResolving ||
                    isWorkloadSaving ||
                    (isBurnoutAlert && !workloadActionApplied)
                  }
                >
                  <CheckCircle2 size={18} />
                  {isResolving
                    ? "Resolving"
                    : isBurnoutAlert && !workloadActionApplied
                      ? "Take a workload action before resolving"
                    : isReviewAlert
                      ? "Resolve and Notify Employee"
                      : timelineUpdated
                      ? "Confirm resolution and notify employee"
                      : "Mark as Resolved & Notify Employee"}
                </button>
              )}

              {modalMessage ? (
                <p className="c-resolve-feedback" role="status" style={{ margin: 0 }}>
                  {modalMessage}
                </p>
              ) : null}
            </section>
          </div>
        ) : null}

        {/* ─── Timeline Overlay (opens on top of resolve panel, no navigation) ── */}
        <GeneratedTasksModal
          open={Boolean(timelineAlert && timelineAnalysis)}
          onClose={handleCloseTimeline}
          onSave={handleSaveTimeline}
          analysis={timelineAnalysis}
          isSaved={true}
          readOnly={!isManager}
          forceShowSave={isManager}
        />
      </Sidebar>
    </div>
  );
}

export default function NotificationsPage() {
  return (
    <Suspense fallback={<div className="ws-empty">Loading notifications...</div>}>
      <NotificationsContent />
    </Suspense>
  );
}
