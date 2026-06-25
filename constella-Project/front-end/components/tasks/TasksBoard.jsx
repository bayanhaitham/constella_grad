"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { AlertTriangle, ArrowUpDown, Filter, Pencil, Plus, Search, Trash2, X } from "lucide-react";
import { apiClient } from "@/lib/apiClient";
import { useSessionUser } from "@/lib/auth-client";
import { useToast } from "@/components/feedback/FeedbackProvider";
import {
  TASK_STATUS,
  TASK_STATUS_META,
  canManageTasks,
  clampProgress,
  normalizeTaskStatus,
  statusToDatabaseValue,
} from "@/lib/permissions";
import DeleteTaskModal from "./DeleteTaskModal";
import TaskEditorModal, { EMPTY_TASK_DRAFT } from "./TaskEditorModal";

const STATUS_PROGRESS = {
  [TASK_STATUS.TODO]: 10,
  [TASK_STATUS.IN_PROGRESS]: 55,
  [TASK_STATUS.REVIEW]: 80,
  [TASK_STATUS.BLOCKED]: 35,
  [TASK_STATUS.DELAYED]: 45,
  [TASK_STATUS.DONE]: 100,
};

const PRIORITIES = ["Low", "Medium", "High", "Critical"];

function formatDateForInput(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toISOString().slice(0, 10);
}

function getTaskInitials(name) {
  return String(name || "?")
    .split(" ")
    .map((part) => part[0] || "")
    .slice(0, 2)
    .join("")
    .toUpperCase();
}

function getAssigneeSummary(assignees = []) {
  if (!assignees.length) return "Unassigned";
  if (assignees.length === 1) return assignees[0]?.name || "Assigned";
  return `${assignees[0]?.name || "Assigned"} +${assignees.length - 1}`;
}

function isProjectManagerRole(role) {
  const key = String(role || "").trim().toLowerCase().replace(/[-_\s]+/g, "");
  return key === "pm" || key === "projectmanager";
}

function normalizeTask(task) {
  const status = normalizeTaskStatus(task?.status);
  const assignees = (Array.isArray(task?.assignees) ? task.assignees : []).filter(
    (member) => !isProjectManagerRole(member?.role || member?.employee_role)
  );
  return {
    id: String(task?.task_id),
    rawTaskId: task?.task_id,
    projectId: String(task?.project_id || ""),
    projectName: task?.project_name || "No Project",
    title: task?.task_name || task?.name || "Untitled task",
    description: task?.description || "",
    status,
    progress: clampProgress(task?.progress ?? task?.progress_percent, status),
    priority: task?.priority || "Medium",
    tag: task?.category || task?.tag || "General",
    deadline: task?.deadline || "",
    assignees,
    assigneeIds: assignees.map((item) => String(item.employee_id || item.id)),
    skills: Array.isArray(task?.skills) ? task.skills : [],
    dependencies: Array.isArray(task?.dependencies) ? task.dependencies : [],
    rawTask: task,
  };
}

function taskToDraft(task, selectedProjectId = "") {
  if (!task) {
    return {
      ...EMPTY_TASK_DRAFT,
      projectId: selectedProjectId && selectedProjectId !== "all" ? selectedProjectId : "",
    };
  }
  return {
    projectId: task.projectId,
    title: task.title,
    description: task.description,
    tag: task.tag,
    status: task.status,
    priority: task.priority,
    deadline: formatDateForInput(task.deadline),
    progress: task.progress,
    assigneeIds: task.assigneeIds,
    skillsText: task.skills.join(", "),
  };
}

function serializeDraft(draft) {
  return {
    project_id: Number(draft.projectId),
    title: draft.title.trim(),
    description: draft.description || "",
    category: draft.tag || "General",
    status: statusToDatabaseValue(draft.status),
    priority: draft.priority || "Medium",
    deadline: draft.deadline || null,
    progress: Number.parseInt(draft.progress, 10) || STATUS_PROGRESS[normalizeTaskStatus(draft.status)] || 0,
    assignee_ids: Array.isArray(draft.assigneeIds) ? draft.assigneeIds : [],
    skills: String(draft.skillsText || "")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean),
  };
}

function statusNeedsCompletedDependencies(status) {
  const normalized = normalizeTaskStatus(status);
  return [
    TASK_STATUS.IN_PROGRESS,
    TASK_STATUS.REVIEW,
    TASK_STATUS.DONE,
  ].includes(normalized);
}

function getVisibleIncompleteDependencies(task, allTasks = []) {
  const dependencyRows = Array.isArray(task?.dependencies) ? task.dependencies : [];
  if (!dependencyRows.length) return [];

  const tasksById = new Map(
    allTasks
      .filter((item) => item?.rawTaskId !== undefined && item?.rawTaskId !== null)
      .map((item) => [String(item.rawTaskId), item])
  );

  return dependencyRows
    .map((dependency) => {
      const dependencyId = dependency?.task_id ?? dependency?.id;
      const dependencyTask = tasksById.get(String(dependencyId));
      if (!dependencyTask || dependencyTask.status === TASK_STATUS.DONE) {
        return null;
      }
      return {
        id: dependencyId,
        title: dependencyTask.title || dependency?.task_name || "Dependency task",
        status: dependencyTask.status,
      };
    })
    .filter(Boolean);
}

export default function TasksBoard() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { user, isLoading: isUserLoading } = useSessionUser({ requireAuth: true });
  const { showToast } = useToast();

  const [projects, setProjects] = useState([]);
  const [tasks, setTasks] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [pageError, setPageError] = useState("");
  const [draggingTaskId, setDraggingTaskId] = useState(null);
  const [isEditorOpen, setIsEditorOpen] = useState(false);
  const [editorMode, setEditorMode] = useState("create");
  const [draft, setDraft] = useState(EMPTY_TASK_DRAFT);
  const [editingTaskId, setEditingTaskId] = useState(null);
  const [isSaving, setIsSaving] = useState(false);
  const [deleteTask, setDeleteTask] = useState(null);
  const [deleteError, setDeleteError] = useState("");
  const [blockerTask, setBlockerTask] = useState(null);
  const [blockerReason, setBlockerReason] = useState("");
  const [blockerError, setBlockerError] = useState("");
  const [isReportingBlocker, setIsReportingBlocker] = useState(false);
  const [organizationCandidates, setOrganizationCandidates] = useState([]);
  const [organizationLoading, setOrganizationLoading] = useState(false);
  const [projectMembersByProject, setProjectMembersByProject] = useState({});
  const organizationSearchTimer = useRef(null);
  const searchTimer = useRef(null);
  const [localSearch, setLocalSearch] = useState("");

  const isManager = canManageTasks(user);
  const projectFilter = searchParams?.get("project_id") || (isManager ? "all" : "my");
  const assigneeFilter = searchParams?.get("assignee_id") || "";
  const unassignedOnly = searchParams?.get("unassigned") === "true";
  const sortMode = searchParams?.get("sort") || "status";
  const searchQuery = searchParams?.get("search") || "";

  useEffect(() => {
    setLocalSearch(searchParams?.get("search") || "");
  }, [searchParams]);

  const selectedProject = useMemo(
    () => projects.find((project) => String(project.project_id) === String(draft.projectId)) || null,
    [draft.projectId, projects]
  );

  const selectedProjectMembers = useMemo(() => {
    const byId = new Map();
    (projectMembersByProject[draft.projectId] || []).forEach((member) => {
      const id = String(member.employee_id || member.id || "");
      if (!id || byId.has(id)) return;
      if (isProjectManagerRole(member.employee_role || member.role)) return;
      byId.set(id, {
        id,
        employee_id: id,
        name: member.employee_filename || member.name || "Employee",
        email: member.employee_email || member.email || "",
        role: member.employee_role || member.role || "",
        department: member.department || "",
      });
    });
    tasks
      .filter((task) => String(task.projectId) === String(draft.projectId))
      .flatMap((task) => task.assignees)
      .forEach((member) => {
        const id = String(member.employee_id || member.id || "");
        if (!id || byId.has(id)) return;
        if (isProjectManagerRole(member.role || member.employee_role)) return;
        byId.set(id, {
          id,
          employee_id: id,
          name: member.name || "Employee",
          email: member.email || "",
          role: member.role || "",
          department: member.department || "",
        });
      });
    return [...byId.values()];
  }, [draft.projectId, projectMembersByProject, tasks]);

  const loadProjects = useCallback(async () => {
    const payload = await apiClient("/projects/me", { method: "GET" });
    setProjects(Array.isArray(payload?.projects) ? payload.projects : []);
  }, []);

  const buildQueryString = useCallback(() => {
    const params = new URLSearchParams();
    params.set("project_id", projectFilter || "all");
    if (assigneeFilter) params.set("assignee_id", assigneeFilter);
    if (searchQuery) params.set("search", searchQuery);
    if (unassignedOnly) params.set("unassigned", "true");
    if (sortMode) params.set("sort", sortMode);
    return params.toString();
  }, [
    assigneeFilter,
    projectFilter,
    searchQuery,
    sortMode,
    unassignedOnly,
  ]);

  const loadTasks = useCallback(async () => {
    setIsLoading(true);
    setPageError("");
    try {
      const payload = await apiClient(`/tasks?${buildQueryString()}`, { method: "GET" });
      setTasks((Array.isArray(payload?.tasks) ? payload.tasks : []).map(normalizeTask));
    } catch (err) {
      setPageError(err?.message || "Unable to load tasks.");
      showToast({
        type: "error",
        title: "Tasks could not be loaded",
        message: "We could not load the task board. Please try again.",
      });
    } finally {
      setIsLoading(false);
    }
  }, [buildQueryString, showToast]);

  useEffect(() => {
    if (!user) return;
    loadProjects();
  }, [loadProjects, user]);

  useEffect(() => {
    if (!user) return;
    loadTasks();
  }, [loadTasks, user]);

  useEffect(() => {
    if (!isEditorOpen || !draft.projectId || projectMembersByProject[draft.projectId]) {
      return;
    }
    let cancelled = false;
    async function loadProjectTeam() {
      try {
        const payload = await apiClient(`/projects/${draft.projectId}/team`, { method: "GET" });
        if (cancelled) return;
        setProjectMembersByProject((current) => ({
          ...current,
          [draft.projectId]: Array.isArray(payload?.team) ? payload.team : [],
        }));
      } catch {
        if (!cancelled) {
          setProjectMembersByProject((current) => ({
            ...current,
            [draft.projectId]: [],
          }));
        }
      }
    }
    loadProjectTeam();
    return () => {
      cancelled = true;
    };
  }, [draft.projectId, isEditorOpen, projectMembersByProject]);

  function updateQuery(updates) {
    const params = new URLSearchParams(searchParams?.toString() || "");
    Object.entries(updates).forEach(([key, value]) => {
      if (value === "" || value === null || value === undefined || value === false) {
        params.delete(key);
      } else {
        params.set(key, String(value));
      }
    });
    if (!params.get("project_id")) params.set("project_id", "all");
    router.replace(`${pathname}?${params.toString()}`);
  }

  const columns = useMemo(
    () =>
      TASK_STATUS_META.map((column) => ({
        ...column,
        tasks: tasks.filter((task) => task.status === column.id),
      })),
    [tasks]
  );

  const activeTask = useMemo(
    () => tasks.find((task) => task.id === editingTaskId) || null,
    [editingTaskId, tasks]
  );

  const assigneeOptions = useMemo(() => {
    const map = new Map();
    tasks.flatMap((task) => task.assignees).forEach((member) => {
      const id = String(member.employee_id || member.id || "");
      if (isProjectManagerRole(member.role || member.employee_role)) return;
      if (id && !map.has(id)) map.set(id, member);
    });
    return [...map.values()];
  }, [tasks]);

  function openCreateModal() {
    if (!isManager) {
      showToast({ type: "error", title: "Access denied", message: "Only project managers can add tasks." });
      return;
    }
    setEditorMode("create");
    setEditingTaskId(null);
    setDraft(taskToDraft(null, projectFilter));
    setOrganizationCandidates([]);
    setIsEditorOpen(true);
  }

  function openEditModal(task) {
    if (!isManager) {
      showToast({ type: "error", title: "Access denied", message: "Only project managers can edit task details." });
      return;
    }
    setEditorMode("edit");
    setEditingTaskId(task.id);
    setDraft(taskToDraft(task));
    setOrganizationCandidates([]);
    setIsEditorOpen(true);
  }

  function closeEditor() {
    setIsEditorOpen(false);
    setEditingTaskId(null);
    setDraft(EMPTY_TASK_DRAFT);
    setOrganizationCandidates([]);
  }

  async function handleSaveDraft() {
    const payload = serializeDraft(draft);
    if (!payload.project_id) {
      return { ok: false, message: "Project is required.", fieldErrors: { projectId: "Project is required." } };
    }
    if (!payload.title) {
      return { ok: false, message: "Task title is required.", fieldErrors: { title: "Task title is required." } };
    }
    setIsSaving(true);
    try {
      if (editorMode === "edit" && activeTask?.rawTaskId) {
        const { project_id, title, ...updatePayload } = payload;
        await apiClient(`/tasks/${activeTask.rawTaskId}`, {
          method: "PATCH",
          body: JSON.stringify({ ...updatePayload, title }),
        });
      } else {
        await apiClient("/tasks", {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      await loadTasks();
      closeEditor();
      showToast({
        type: "success",
        title: editorMode === "edit" ? "Task updated" : "Task created",
        message: editorMode === "edit" ? "Your changes have been saved." : "The task was added to the board.",
      });
      return { ok: true };
    } catch (err) {
      return { ok: false, message: err?.message || "We could not save this task." };
    } finally {
      setIsSaving(false);
    }
  }

  async function handleDeleteTask() {
    if (!deleteTask?.rawTaskId) return;
    setIsSaving(true);
    setDeleteError("");
    try {
      await apiClient(`/tasks/${deleteTask.rawTaskId}`, { method: "DELETE" });
      setDeleteTask(null);
      await loadTasks();
      showToast({
        type: "success",
        title: "Task deleted",
        message: "The task was removed from the board.",
      });
    } catch (err) {
      setDeleteError(err?.message || "We could not delete this task.");
    } finally {
      setIsSaving(false);
    }
  }

  async function moveTaskToStatus(task, nextStatus) {
    if (!task.rawTaskId) return;
    const normalizedStatus = normalizeTaskStatus(nextStatus);
    let effectiveStatus = normalizedStatus;

    if (isManager && normalizedStatus === TASK_STATUS.BLOCKED && task.status !== TASK_STATUS.BLOCKED) {
      showToast({
        type: "warning",
        title: "Use blocker reports",
        message: "Blocked status starts from an employee blocker report.",
      });
      return;
    }

    if (!isManager) {
      if (task.status === TASK_STATUS.BLOCKED) {
        showToast({
          type: "warning",
          title: "Task is blocked",
          message: "A project manager must resolve the blocker before this task can move.",
        });
        return;
      }
      if (task.status === TASK_STATUS.DELAYED || normalizedStatus === TASK_STATUS.DELAYED) {
        showToast({
          type: "warning",
          title: "Delayed is PM-controlled",
          message: "Only a project manager can move tasks into or out of Delayed.",
        });
        return;
      }
      if (statusNeedsCompletedDependencies(normalizedStatus)) {
        const incompleteDependencies = getVisibleIncompleteDependencies(task, tasks);
        if (incompleteDependencies.length) {
          const dependencyNames = incompleteDependencies
            .slice(0, 3)
            .map((item) => item.title)
            .join(", ");
          showToast({
            type: "warning",
            title: "Dependencies not complete",
            message: `Finish the dependency ${incompleteDependencies.length === 1 ? "task" : "tasks"} first: ${dependencyNames}.`,
          });
          return;
        }
      }
      if (normalizedStatus === TASK_STATUS.BLOCKED) {
        setBlockerTask(task);
        setBlockerReason("");
        setBlockerError("");
        return;
      }
      if (normalizedStatus === TASK_STATUS.DONE) {
        effectiveStatus = TASK_STATUS.REVIEW;
        showToast({
          type: "info",
          title: "Sent for PM review",
          message: "The task moved to Review. The project manager will approve it as Done.",
        });
      }
    }
    if (task.status === effectiveStatus) return;

    const previousTasks = tasks;
    setTasks((current) =>
      current.map((item) =>
        item.id === task.id
          ? {
              ...item,
              status: effectiveStatus,
              progress: STATUS_PROGRESS[effectiveStatus] || item.progress,
            }
          : item
      )
    );
    try {
      const payload = await apiClient(`/tasks/${task.rawTaskId}`, {
        method: "PATCH",
        body: JSON.stringify({ status: statusToDatabaseValue(effectiveStatus) }),
      });
      if (payload?.task) {
        const updatedTask = normalizeTask(payload.task);
        setTasks((current) =>
          current.map((item) => (item.id === task.id ? updatedTask : item))
        );
      }
    } catch (err) {
      setTasks(previousTasks);
      showToast({
        type: "error",
        title: "Status update failed",
        message: err?.message || "We could not update this task status.",
      });
    }
  }

  function handleDragStart(event, task) {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", task.id);
    setDraggingTaskId(task.id);
  }

  async function handleColumnDrop(event, columnId) {
    event.preventDefault();
    const taskId = draggingTaskId || event.dataTransfer.getData("text/plain");
    setDraggingTaskId(null);
    const task = tasks.find((item) => item.id === taskId);
    if (task) await moveTaskToStatus(task, columnId);
  }

  async function reportBlocker() {
    if (!blockerTask?.rawTaskId || isReportingBlocker) return;
    const reason = blockerReason.trim();
    if (reason.length < 3) {
      setBlockerError("Add a short reason so the project manager knows what to resolve.");
      return;
    }

    const previousTasks = tasks;
    setIsReportingBlocker(true);
    setBlockerError("");
    setTasks((current) =>
      current.map((item) =>
        item.id === blockerTask.id
          ? {
              ...item,
              status: TASK_STATUS.BLOCKED,
              progress: item.progress >= 100 ? STATUS_PROGRESS[TASK_STATUS.BLOCKED] : item.progress,
            }
          : item
      )
    );
    try {
      const payload = await apiClient(`/tasks/${blockerTask.rawTaskId}/blocker`, {
        method: "POST",
        body: JSON.stringify({ reason }),
      });
      if (payload?.task) {
        const updatedTask = normalizeTask(payload.task);
        setTasks((current) =>
          current.map((item) => (item.id === blockerTask.id ? updatedTask : item))
        );
      }
      setBlockerTask(null);
      setBlockerReason("");
      showToast({
        type: "success",
        title: "Blocker reported",
        message: "The project manager was notified.",
      });
    } catch (err) {
      setTasks(previousTasks);
      setBlockerError(err?.message || "We could not report this blocker.");
    } finally {
      setIsReportingBlocker(false);
    }
  }

  function closeBlockerModal() {
    if (isReportingBlocker) return;
    setBlockerTask(null);
    setBlockerReason("");
    setBlockerError("");
  }

  function searchOrganization(query) {
    if (!draft.projectId) return;
    window.clearTimeout(organizationSearchTimer.current);
    organizationSearchTimer.current = window.setTimeout(async () => {
      setOrganizationLoading(true);
      try {
        const params = new URLSearchParams({
          project_id: String(draft.projectId),
          search: query || "",
          exclude_project_members: "false",
          limit: "20",
        });
        const payload = await apiClient(`/employees/search?${params.toString()}`, { method: "GET" });
        setOrganizationCandidates(
          (Array.isArray(payload?.employees) ? payload.employees : []).filter(
            (employee) => !isProjectManagerRole(employee?.role || employee?.employee_role)
          )
        );
      } catch {
        setOrganizationCandidates([]);
      } finally {
        setOrganizationLoading(false);
      }
    }, 250);
  }

  async function addOrganizationAssignee(candidate) {
    const employeeId = String(candidate.employee_id || candidate.id || "");
    if (!employeeId) return;
    if (editorMode === "edit" && activeTask?.rawTaskId) {
      setIsSaving(true);
      try {
        await apiClient(`/tasks/${activeTask.rawTaskId}/assignees`, {
          method: "POST",
          body: JSON.stringify({
            employee_id: employeeId,
            add_to_project_if_missing: true,
          }),
        });
        await loadTasks();
      } catch (err) {
        showToast({
          type: "error",
          title: "Assignment failed",
          message: err?.message || "We could not add and assign this employee.",
        });
        setIsSaving(false);
        return;
      } finally {
        setIsSaving(false);
      }
    }
    setDraft((current) => ({
      ...current,
      assigneeIds: current.assigneeIds.includes(employeeId)
        ? current.assigneeIds
        : [...current.assigneeIds, employeeId],
    }));
  }

  const headerTitle = isManager
    ? "Manage assignments, priorities, and delivery progress."
    : "View your assigned work and update progress.";

  return (
    <>
      <div className="ws-shell ws-shell-wide ws-shell-tasks">
        <header className="ws-header ws-header-panel ws-tasks-header">
          <div className="ws-header-copy">
            <p className="ws-kicker">{isManager ? "PROJECT MANAGER BOARD" : "MY TASKS"}</p>
            <h1 className="ws-title">Tasks</h1>
            <p className="ws-subtitle">{headerTitle}</p>
          </div>
          {isManager ? (
            <button className="ws-btn ws-btn-primary" type="button" onClick={openCreateModal}>
              <Plus size={16} />
              Add Task
            </button>
          ) : null}
        </header>

        {isManager ? (
          <section className="ws-panel ws-task-toolbar" aria-label="Task filters">
            <label className="ws-filter-field">
              <span>Project</span>
              <select value={projectFilter} onChange={(event) => updateQuery({ project_id: event.target.value })}>
                <option value="all">All Projects</option>
                {projects.map((project) => (
                  <option key={project.project_id} value={project.project_id}>
                    {project.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="ws-filter-field ws-filter-search">
              <span>Search</span>
              <div>
                <Search size={15} />
                <input
                  value={localSearch}
                  onChange={(event) => {
                    const value = event.target.value;
                    setLocalSearch(value);
                    clearTimeout(searchTimer.current);
                    searchTimer.current = setTimeout(() => {
                      updateQuery({ search: value });
                    }, 300);
                  }}
                  placeholder="Search tasks..."
                />
              </div>
            </label>
            <label className="ws-filter-field">
              <span>Assignee</span>
              <select value={assigneeFilter} onChange={(event) => updateQuery({ assignee_id: event.target.value })}>
                <option value="">Any assignee</option>
                {assigneeOptions.map((member) => {
                  const id = String(member.employee_id || member.id || "");
                  return (
                    <option key={id} value={id}>
                      {member.name || member.email || id}
                    </option>
                  );
                })}
              </select>
            </label>
            <button
              type="button"
              className={`ws-btn ws-btn-ghost ws-btn-soft${unassignedOnly ? " is-active" : ""}`}
              onClick={() => updateQuery({ unassigned: unassignedOnly ? "" : "true" })}
            >
              <Filter size={16} />
              Unassigned only
            </button>
            <button
              className="ws-btn ws-btn-ghost ws-btn-soft"
              type="button"
              onClick={() =>
                updateQuery({
                  sort: sortMode === "status" ? "alphabetical" : sortMode === "alphabetical" ? "deadline" : "status",
                })
              }
            >
              <ArrowUpDown size={16} />
              {sortMode === "alphabetical" ? "A-Z" : sortMode === "deadline" ? "Deadline" : "Board Sort"}
            </button>
          </section>
        ) : null}

        {pageError ? <p className="ws-error">{pageError}</p> : null}

        {isLoading || isUserLoading ? (
          <section className="ws-panel">
            <div className="ws-empty">Loading tasks...</div>
          </section>
        ) : (
          <div className="ws-board-shell">
            <section className="ws-board">
              {columns.map((column) => (
                <div key={column.id} className="ws-column">
                  <div className="ws-column-head">
                    <h2>{column.title}</h2>
                    <span className={`ws-pill ws-accent-${column.accent}`}>{column.tasks.length}</span>
                  </div>
                  <div
                    className="ws-column-body"
                    onDragOver={(event) => event.preventDefault()}
                    onDrop={(event) => handleColumnDrop(event, column.id)}
                  >
                    {column.tasks.length === 0 ? <div className="ws-task-empty">No tasks in this stage.</div> : null}
                    {column.tasks.map((task) => (
                      <article
                        key={task.id}
                        className={`ws-task-card${draggingTaskId === task.id ? " is-dragging" : ""}${!isManager ? " is-readonly" : ""}`}
                        draggable={isManager || ![TASK_STATUS.BLOCKED, TASK_STATUS.DELAYED].includes(task.status)}
                        onDragStart={(event) => handleDragStart(event, task)}
                        onDragEnd={() => setDraggingTaskId(null)}
                      >
                        <div className="ws-task-head">
                          <span className="ws-chip" title={task.projectName}>{task.projectName}</span>
                          <span className="ws-progress-badge">{task.progress}%</span>
                        </div>
                        <h3>{task.title}</h3>
                        <p>{task.description || "No description provided."}</p>
                        <div className="ws-task-card-tags">
                          <span>{task.tag}</span>
                          <span>{task.priority}</span>
                          {task.deadline ? <span>{formatDateForInput(task.deadline)}</span> : null}
                        </div>
                        {task.skills.length ? (
                          <div className="ws-task-skills">
                            {task.skills.slice(0, 3).map((skill) => <span key={skill}>{skill}</span>)}
                          </div>
                        ) : null}
                        <div className="ws-task-meta-row">
                          <div className="ws-task-assignee-group">
                            <div className="ws-task-assignees">
                              {task.assignees.length ? (
                                <div className="ws-avatar-stack">
                                  {task.assignees.slice(0, 3).map((member) => (
                                    <span key={`${task.id}-${member.employee_id || member.id}`} className="ws-avatar" title={member.name}>
                                      {getTaskInitials(member.name)}
                                    </span>
                                  ))}
                                </div>
                              ) : (
                                <span className="ws-task-unassigned">Unassigned</span>
                              )}
                            </div>
                            <span className={`ws-task-assignee-label${task.assignees.length ? "" : " is-muted"}`}>
                              {getAssigneeSummary(task.assignees)}
                            </span>
                          </div>
                        </div>
                        <div className="ws-progress-bar">
                          <span style={{ width: `${task.progress}%` }} />
                        </div>
                        {isManager ? (
                          <div className="ws-task-actions-row">
                            <button type="button" className="ws-btn ws-btn-ghost ws-task-action-btn" onClick={() => openEditModal(task)} disabled={isSaving}>
                              <Pencil size={14} />
                              Edit
                            </button>
                            <button type="button" className="ws-btn ws-btn-ghost ws-task-action-btn is-danger" onClick={() => setDeleteTask(task)} disabled={isSaving}>
                              <Trash2 size={14} />
                              Delete
                            </button>
                          </div>
                        ) : (
                          <div className="ws-task-actions-row">
                            {task.status !== TASK_STATUS.BLOCKED && task.status !== TASK_STATUS.DELAYED ? (
                              <button
                                type="button"
                                className="ws-btn ws-btn-ghost ws-task-action-btn is-warning"
                                onClick={() => {
                                  setBlockerTask(task);
                                  setBlockerReason("");
                                  setBlockerError("");
                                }}
                                disabled={isReportingBlocker}
                              >
                                <AlertTriangle size={14} />
                                Report Blocker
                              </button>
                            ) : (
                              <span className="ws-task-locked-note">
                                {task.status === TASK_STATUS.BLOCKED
                                  ? "Waiting for PM resolution"
                                  : "Delayed by PM"}
                              </span>
                            )}
                          </div>
                        )}
                      </article>
                    ))}
                  </div>
                </div>
              ))}
            </section>
          </div>
        )}
      </div>

      <TaskEditorModal
        open={isEditorOpen}
        mode={editorMode}
        draft={draft}
        onChange={setDraft}
        onClose={closeEditor}
        onSave={handleSaveDraft}
        projects={projects}
        members={selectedProjectMembers}
        isSaving={isSaving}
        disableProjectSelection={editorMode === "edit"}
        hasSelectedProject={Boolean(selectedProject)}
        organizationCandidates={organizationCandidates}
        organizationLoading={organizationLoading}
        onOrganizationSearch={searchOrganization}
        onAddOrganizationAssignee={addOrganizationAssignee}
      />
      <DeleteTaskModal
        open={Boolean(deleteTask)}
        task={deleteTask}
        isDeleting={isSaving}
        error={deleteError}
        onCancel={() => {
          if (isSaving) return;
          setDeleteTask(null);
          setDeleteError("");
        }}
        onConfirm={handleDeleteTask}
      />
      {blockerTask ? (
        <div className="task-editor-backdrop" onClick={closeBlockerModal}>
          <div
            className="task-blocker-modal ws-panel"
            onClick={(event) => event.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-labelledby="task-blocker-title"
          >
            <div className="task-editor-head">
              <div className="task-editor-head-copy">
                <p className="ws-kicker">Blocked Task</p>
                <h2 id="task-blocker-title">Report blocker</h2>
                <p className="ws-subtitle">{blockerTask.title}</p>
              </div>
              <button
                type="button"
                className="ws-modal-close task-editor-close"
                onClick={closeBlockerModal}
                aria-label="Close blocker report"
                disabled={isReportingBlocker}
              >
                <X size={16} />
              </button>
            </div>
            <div className="task-blocker-body">
              <label className="task-editor-field">
                <span className="task-editor-label">Reason</span>
                <textarea
                  className="task-editor-control task-editor-textarea"
                  rows={5}
                  value={blockerReason}
                  onChange={(event) => {
                    setBlockerReason(event.target.value);
                    setBlockerError("");
                  }}
                  placeholder="What is blocking this task?"
                  disabled={isReportingBlocker}
                />
              </label>
              {blockerError ? <p className="ws-error">{blockerError}</p> : null}
            </div>
            <div className="task-editor-actions">
              <button
                type="button"
                className="ws-btn ws-btn-ghost"
                onClick={closeBlockerModal}
                disabled={isReportingBlocker}
              >
                Cancel
              </button>
              <button
                type="button"
                className="ws-btn ws-btn-primary"
                onClick={reportBlocker}
                disabled={isReportingBlocker}
              >
                {isReportingBlocker ? "Reporting..." : "Report Blocker"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}
