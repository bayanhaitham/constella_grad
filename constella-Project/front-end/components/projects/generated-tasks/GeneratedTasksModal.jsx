"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, ShieldAlert, X } from "lucide-react";
import TaskList from "./TaskList";
import TimelinePreview from "./TimelinePreview";
import {
  computeSchedule,
  detectCycleDetails,
  getSkillName,
  normalizeTasks,
} from "../../../lib/planning";

const createLocalId = () => {
  if (typeof globalThis !== "undefined" && globalThis.crypto?.randomUUID) {
    return globalThis.crypto.randomUUID();
  }
  return `task-${Date.now()}-${Math.floor(Math.random() * 100000)}`;
};

const moveTask = (tasks, sourceId, targetId) => {
  if (!sourceId || !targetId || sourceId === targetId) return tasks;
  const sourceIndex = tasks.findIndex((task) => task.id === sourceId);
  const targetIndex = tasks.findIndex((task) => task.id === targetId);
  if (sourceIndex < 0 || targetIndex < 0) return tasks;
  const updated = [...tasks];
  const [moved] = updated.splice(sourceIndex, 1);
  updated.splice(targetIndex, 0, moved);
  return updated;
};

const ensureUniqueName = (tasks, desired, currentId) => {
  const base = desired.trim() || "Untitled task";
  let candidate = base;
  let counter = 1;
  while (tasks.some((task) => task.name === candidate && task.id !== currentId)) {
    candidate = `${base} ${counter}`;
    counter += 1;
  }
  return candidate;
};

const validateDependencyChange = (tasks, taskId, nextDepends) => {
  const target = tasks.find((task) => task.id === taskId);
  if (!target) {
    return { ok: false, message: "Task was not found." };
  }

  const validDependencyNames = new Set(
    tasks
      .filter((task) => task.id !== taskId)
      .map((task) => task.name)
      .filter(Boolean)
  );
  const requested = Array.isArray(nextDepends) ? nextDepends : [];
  const cleaned = [];
  const seen = new Set();

  for (const rawName of requested) {
    const name = String(rawName || "").trim();
    if (!name || seen.has(name)) continue;
    if (name === target.name) {
      return {
        ok: false,
        message: "A task cannot depend on itself.",
      };
    }
    if (!validDependencyNames.has(name)) {
      return {
        ok: false,
        message: `"${name}" is not a valid dependency for this task.`,
      };
    }
    seen.add(name);
    cleaned.push(name);
  }

  const nextTasks = tasks.map((task) =>
    task.id === taskId ? { ...task, depends_on: cleaned } : task
  );
  const cycle = detectCycleDetails(nextTasks);
  if (cycle.hasCycle) {
    return {
      ok: false,
      message:
        "This dependency creates a circular chain. Remove one dependency before saving.",
    };
  }

  return { ok: true, tasks: nextTasks };
};

const isBlockedStatus = (status) =>
  String(status || "").trim().toLowerCase().replace(/[_\s-]+/g, "") === "blocked";

const isDelayedStatus = (status) => {
  const key = String(status || "").trim().toLowerCase().replace(/[_\s-]+/g, "");
  return key === "delayed" || key === "delay";
};

const sanitizeTasksForSave = (tasks) =>
  tasks.map(
    ({
      id,
      task_id,
      name,
      description,
      status,
      category,
      tag,
      progress,
      assignedTo,
      assigned_to,
      assigneeIds,
      memberIds,
      assignees,
      members,
      depends_on,
      skills,
      required_skills,
      start_days_from_kickoff,
      duration_days,
      estimated_hours,
    }) => ({
      id,
      task_id,
      name,
      description,
      status,
      category,
      tag,
      progress,
      assignedTo,
      assigned_to,
      assigneeIds,
      memberIds,
      assignees,
      members,
      depends_on,
      skills: (skills || []).map((skill) => {
        const name = getSkillName(skill);
        return (
          (required_skills || []).find(
            (required) => getSkillName(required).toLowerCase() === name.toLowerCase()
          ) || name
        );
      }).filter((skill) => getSkillName(skill)),
      required_skills,
      start_days_from_kickoff,
      duration_days,
      estimated_hours,
    })
  );

function useLockBodyScroll(isOpen) {
  useEffect(() => {
    if (!isOpen || typeof document === "undefined") return;
    const { body } = document;
    const previous = body.style.overflow;
    body.classList.add("app-modal-open");
    body.style.overflow = "hidden";
    return () => {
      body.classList.remove("app-modal-open");
      body.style.overflow = previous;
    };
  }, [isOpen]);
}

export default function GeneratedTasksModal({
  open,
  onClose,
  onSave,
  analysis,
  isSaved = false,
  readOnly = false,
  focusTaskId = null,
  forceShowSave = false,
}) {
  const [tasks, setTasks] = useState([]);
  const [originalTasks, setOriginalTasks] = useState([]);
  const [hoveredDependency, setHoveredDependency] = useState(null);
  const [alert, setAlert] = useState(null);
  const alertTimeoutRef = useRef(null);
  const modalRef = useRef(null);
  const [isVisible, setIsVisible] = useState(open);
  const [isClosing, setIsClosing] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const closeTimerRef = useRef(null);

  useLockBodyScroll(isVisible);

  useEffect(() => {
    if (open) {
      setIsVisible(true);
      setIsClosing(false);
      return;
    }
    if (!isVisible) return;
    setIsClosing(true);
    closeTimerRef.current = setTimeout(() => {
      setIsClosing(false);
      setIsVisible(false);
    }, 220);
    return () => {
      if (closeTimerRef.current) {
        clearTimeout(closeTimerRef.current);
      }
    };
  }, [open, isVisible]);

  const scheduledTasks = useMemo(() => computeSchedule(tasks), [tasks]);
  const originalScheduled = useMemo(
    () => computeSchedule(originalTasks),
    [originalTasks]
  );
  const cycleDetails = useMemo(() => detectCycleDetails(tasks), [tasks]);
  const cycleWarning = cycleDetails.hasCycle
    ? "Schedule conflict: circular dependency detected."
    : "";
  const missingDependencyIds = useMemo(() => {
    const ids = new Set();
    scheduledTasks.forEach((task) => {
      if (Array.isArray(task.missing_dependencies) && task.missing_dependencies.length) {
        ids.add(task.id);
      }
    });
    return ids;
  }, [scheduledTasks]);
  const dependencyOrderIssueIds = useMemo(() => {
    const ids = new Set();
    const indexByName = new Map();
    tasks.forEach((task, index) => {
      if (task?.name) {
        indexByName.set(task.name, index);
      }
    });
    tasks.forEach((task, index) => {
      const dependencies = Array.isArray(task?.depends_on) ? task.depends_on : [];
      const hasLaterDependency = dependencies.some((dependencyName) => {
        const dependencyIndex = indexByName.get(dependencyName);
        return Number.isFinite(dependencyIndex) && dependencyIndex > index;
      });
      if (hasLaterDependency) {
        ids.add(task.id);
      }
    });
    return ids;
  }, [tasks]);
  const conflictIds = useMemo(() => {
    const ids = new Set([...missingDependencyIds, ...dependencyOrderIssueIds]);
    if (!cycleDetails.hasCycle) return ids;
    tasks.forEach((task) => {
      if (cycleDetails.cycleNodes.has(task.name)) {
        ids.add(task.id);
      }
    });
    return ids;
  }, [cycleDetails, dependencyOrderIssueIds, missingDependencyIds, tasks]);
  const dependencyOrderWarning = dependencyOrderIssueIds.size
    ? "Dependency order issue: one or more tasks appear before their prerequisite task."
    : "";

  const dependencyHighlightIds = useMemo(() => {
    if (!hoveredDependency) return new Set();
    const ids = new Set();
    scheduledTasks.forEach((task) => {
      if (task.name === hoveredDependency) {
        ids.add(task.id);
      }
    });
    return ids;
  }, [hoveredDependency, scheduledTasks]);

  const timelineHighlightIds = useMemo(() => {
    const ids = new Set(dependencyHighlightIds);
    const focusKey = String(focusTaskId || "").trim();
    if (!focusKey) return ids;
    scheduledTasks.forEach((task) => {
      if (
        String(task.id || "") === focusKey ||
        String(task.task_id || "") === focusKey
      ) {
        ids.add(task.id);
      }
    });
    return ids;
  }, [dependencyHighlightIds, focusTaskId, scheduledTasks]);

  const blockedTimelineIds = useMemo(() => {
    const ids = new Set();
    scheduledTasks.forEach((task) => {
      if (isBlockedStatus(task.status)) ids.add(task.id);
    });
    return ids;
  }, [scheduledTasks]);

  const blockedDependencyIds = useMemo(() => {
    const riskSourceNames = new Set(
      scheduledTasks
        .filter((task) => isBlockedStatus(task.status) || isDelayedStatus(task.status))
        .map((task) => task.name)
        .filter(Boolean)
    );
    const atRiskNames = new Set();
    let changed = true;
    while (changed) {
      changed = false;
      scheduledTasks.forEach((task) => {
        if (riskSourceNames.has(task.name) || atRiskNames.has(task.name)) return;
        const dependencies = Array.isArray(task.depends_on) ? task.depends_on : [];
        if (dependencies.some((name) => riskSourceNames.has(name) || atRiskNames.has(name))) {
          atRiskNames.add(task.name);
          changed = true;
        }
      });
    }
    const ids = new Set();
    scheduledTasks.forEach((task) => {
      if (atRiskNames.has(task.name)) ids.add(task.id);
    });
    return ids;
  }, [scheduledTasks]);

  const delayedTimelineIds = useMemo(() => {
    const ids = new Set();
    scheduledTasks.forEach((task) => {
      if (isDelayedStatus(task.status)) ids.add(task.id);
    });
    return ids;
  }, [scheduledTasks]);

  const currentSnapshot = useMemo(
    () => sanitizeTasksForSave(scheduledTasks),
    [scheduledTasks]
  );
  const originalSnapshot = useMemo(
    () => sanitizeTasksForSave(originalScheduled),
    [originalScheduled]
  );
  const hasChanges = useMemo(
    () => JSON.stringify(currentSnapshot) !== JSON.stringify(originalSnapshot),
    [currentSnapshot, originalSnapshot]
  );
  const showSaveButton = !isSaved || hasChanges || forceShowSave;

  useEffect(() => {
    if (!open) return;
    const sourceTasks = analysis?.analysis?.tasks || [];
    const originalSource =
      analysis?.analysis?.original_tasks || analysis?.analysis?.tasks || [];
    const normalizedOriginal = normalizeTasks(originalSource);
    const normalizedCurrent = normalizeTasks(
      sourceTasks.length ? sourceTasks : originalSource
    );
    setOriginalTasks(normalizedOriginal);
    setTasks(normalizedCurrent);
    setAlert(null);
    setHoveredDependency(null);
  }, [analysis, open]);

  useEffect(() => {
    if (!open || !focusTaskId) return;
    const timeout = window.setTimeout(() => {
      const target = document.querySelector(
        `[data-task-id="${String(focusTaskId)}"], [data-task-db-id="${String(
          focusTaskId
        )}"]`
      );
      target?.scrollIntoView({ block: "center", behavior: "smooth" });
    }, 150);
    return () => window.clearTimeout(timeout);
  }, [focusTaskId, open, scheduledTasks.length]);

  const handleCloseRequest = () => {
    if (readOnly) {
      onClose?.();
      return;
    }
    if (isSaving) return;
    if (!showSaveButton) {
      onClose?.();
      return;
    }
    showAlert({
      type: "confirm",
      tone: "warning",
      title: "Close without saving?",
      message: "If you close now, this project will not be saved.",
      confirmLabel: "Close anyway",
      onConfirm: () => {
        setAlert(null);
        onClose?.({ discard: true });
      },
    });
  };

  useEffect(() => {
    if (!open) return;
    const modal = modalRef.current;
    if (!modal) return;
    const focusable = modal.querySelectorAll(
      'button, [href], input, textarea, select, [tabindex]:not([tabindex="-1"])'
    );
    const first = focusable[0];
    const last = focusable[focusable.length - 1];

    const handleKeyDown = (event) => {
      if (event.key === "Escape") {
        handleCloseRequest();
      }
      if (event.key === "Tab" && focusable.length > 0) {
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    first?.focus();
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [open]);

  const handleRename = (taskId, nextName) => {
    setTasks((prev) => {
      const target = prev.find((task) => task.id === taskId);
      if (!target) return prev;
      const unique = ensureUniqueName(prev, nextName, taskId);
      return prev.map((task) => {
        if (task.id === taskId) {
          return { ...task, name: unique };
        }
        if (task.depends_on?.includes(target.name)) {
          return {
            ...task,
            depends_on: task.depends_on.map((dep) =>
              dep === target.name ? unique : dep
            ),
          };
        }
        return task;
      });
    });
  };

  const handleStartChange = (taskId, nextStart) => {
    const parsed = Number.parseInt(nextStart, 10);
    const safeStart = Number.isFinite(parsed) ? Math.max(0, parsed) : 0;
    setTasks((prev) =>
      prev.map((task) =>
        task.id === taskId
          ? { ...task, start_days_from_kickoff: safeStart }
          : task
      )
    );
  };

  const handleEndChange = (taskId, nextEnd, currentStart) => {
    const parsedEnd = Number.parseInt(nextEnd, 10);
    const parsedStart = Number.parseInt(currentStart, 10);
    const safeEnd = Number.isFinite(parsedEnd) ? Math.max(0, parsedEnd) : 0;
    const safeStart = Number.isFinite(parsedStart) ? Math.max(0, parsedStart) : 0;
    const nextDuration = Math.max(1, safeEnd - safeStart);
    setTasks((prev) =>
      prev.map((task) =>
        task.id === taskId ? { ...task, duration_days: nextDuration } : task
      )
    );
  };

  const handleDescriptionChange = (taskId, value) => {
    setTasks((prev) =>
      prev.map((task) =>
        task.id === taskId ? { ...task, description: value } : task
      )
    );
  };

  const handleEstimatedHoursChange = (taskId, value) => {
    const parsed = Number.parseFloat(value);
    const estimatedHours = Number.isFinite(parsed) ? Math.max(0.5, parsed) : 0.5;
    setTasks((prev) =>
      prev.map((task) =>
        task.id === taskId
          ? {
              ...task,
              estimated_hours: estimatedHours,
              duration_days: Math.max(
                task.duration_days || 1,
                Math.ceil(estimatedHours / 8)
              ),
            }
          : task
      )
    );
  };

  const handleDependenciesChange = (taskId, nextDepends) => {
    const validation = validateDependencyChange(tasks, taskId, nextDepends);
    if (!validation.ok) {
      showAlert({
        type: "error",
        tone: "danger",
        title: "Invalid dependency",
        message: validation.message,
      });
      return;
    }
    setTasks(validation.tasks);
  };

  const handleDependencyDrop = (sourceId, targetId) => {
    if (sourceId === targetId) return;
    const sourceTask = tasks.find((task) => task.id === sourceId);
    const targetTask = tasks.find((task) => task.id === targetId);
    if (!sourceTask || !targetTask) return;
    const nextDepends = new Set(sourceTask.depends_on || []);
    nextDepends.add(targetTask.name);
    const validation = validateDependencyChange(
      tasks,
      sourceId,
      Array.from(nextDepends)
    );
    if (!validation.ok) {
      showAlert({
        type: "error",
        tone: "danger",
        title: "Invalid dependency",
        message: validation.message,
      });
      return;
    }
    setTasks(validation.tasks);
  };

  const handleSkillsChange = (taskId, nextSkills) => {
    setTasks((prev) =>
      prev.map((task) =>
        task.id === taskId ? { ...task, skills: nextSkills } : task
      )
    );
  };


  const handleReorder = (sourceId, targetId) => {
    setTasks((prev) => moveTask(prev, sourceId, targetId));
  };

  const handleAddTask = () => {
    const newTask = {
      id: createLocalId(),
      name: ensureUniqueName(tasks, "New task"),
      description: "",
      depends_on: [],
      skills: [],
      start_days_from_kickoff: 0,
      duration_days: 1,
      estimated_hours: 4,
      meta: { source: "custom", originalIndex: tasks.length },
    };
    setTasks((prev) => [...prev, newTask]);
  };

  const handleDeleteTask = (taskId) => {
    setTasks((prev) => {
      const removed = prev.find((task) => task.id === taskId);
      const next = prev
        .filter((task) => task.id !== taskId)
        .map((task) => {
          if (!removed?.name) return task;
          if (task.depends_on?.includes(removed.name)) {
            return {
              ...task,
              depends_on: task.depends_on.filter((dep) => dep !== removed.name),
            };
          }
          return task;
        });
      return next;
    });
  };

  function showAlert(nextAlert) {
    if (alertTimeoutRef.current) {
      clearTimeout(alertTimeoutRef.current);
      alertTimeoutRef.current = null;
    }
    setAlert(nextAlert);
    if (nextAlert && nextAlert.type !== "confirm") {
      alertTimeoutRef.current = setTimeout(() => {
        setAlert(null);
        alertTimeoutRef.current = null;
      }, 2600);
    }
  }

  useEffect(() => {
    return () => {
      if (alertTimeoutRef.current) {
        clearTimeout(alertTimeoutRef.current);
      }
    };
  }, []);

  const handleDeleteRequest = (taskId) => {
    const target = tasks.find((task) => task.id === taskId);
    showAlert({
      type: "confirm",
      tone: "danger",
      title: "Delete task",
      message: `Delete "${target?.name || "this task"}"?`,
      confirmLabel: "Delete",
      onConfirm: () => {
        setAlert(null);
        handleDeleteTask(taskId);
        showAlert({
          type: "success",
          tone: "success",
          title: "Deleted",
          message: "Task deleted.",
        });
      },
    });
  };

  const handleSave = async () => {
    if (!analysis) {
      onClose?.();
      return;
    }
    const cleaned = sanitizeTasksForSave(scheduledTasks);
    const originalPayload =
      analysis?.analysis?.original_tasks || sanitizeTasksForSave(originalTasks);
    const updated = {
      ...analysis,
      analysis: {
        ...(analysis?.analysis || {}),
        tasks: cleaned,
        original_tasks: originalPayload,
      },
    };
    try {
      setIsSaving(true);
      await onSave?.(updated);
      onClose?.();
    } catch (err) {
      showAlert({
        type: "error",
        tone: "danger",
        title: "Save failed",
        message: err?.message || "Unable to save project right now.",
      });
    } finally {
      setIsSaving(false);
    }
  };

  const handleResetToAgent = () => {
    if (!originalTasks.length) return;
    showAlert({
      type: "confirm",
      tone: "warning",
      title: "Reset plan",
      message: "Reset to agent output?",
      confirmLabel: "Reset",
      onConfirm: () => {
        setAlert(null);
        setTasks(originalTasks);
        setHoveredDependency(null);
        showAlert({
          type: "success",
          tone: "success",
          title: "Reset",
          message: "Plan reset.",
        });
      },
    });
  };

  if (!isVisible) return null;

  return (
    <div className={`ws-modal-backdrop${isClosing ? " is-closing" : " is-open"}`}>
      <div
        className={`planner-modal${isClosing ? " is-closing" : " is-open"}`}
        ref={modalRef}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="planner-header">
          <div>
            <div className="planner-title-row">
              <h2 className="planner-title">
                {analysis?.project_name || "Generated tasks"}
              </h2>
              <span className="planner-count-badge">
                {scheduledTasks.length} Tasks
              </span>
            </div>
            <p className="planner-subtitle">
              {readOnly
                ? "Review project tasks and delivery flow."
                : "Review and edit tasks before saving to your project."}
            </p>
          </div>
          <div className="planner-actions">
            {!readOnly ? (
              <button
                className="ws-btn ws-btn-ghost"
                type="button"
                onClick={handleResetToAgent}
                disabled={!originalTasks.length}
              >
                Reset to agent
              </button>
            ) : null}
            {!readOnly && showSaveButton ? (
              <button
                className="ws-btn ws-btn-primary"
                type="button"
                onClick={handleSave}
                disabled={cycleDetails.hasCycle || isSaving}
              >
                {isSaving ? "Saving..." : "Save tasks"}
              </button>
            ) : null}
            <button
              className="ws-modal-close"
              type="button"
              onClick={handleCloseRequest}
              aria-label="Close"
            >
              <X size={16} />
            </button>
          </div>
        </header>

        {alert && (
          <div
            className="planner-alert-overlay"
            onClick={() => setAlert(null)}
          >
            <div
              className={`planner-alert-modal planner-alert-${alert.tone || alert.type}`}
              onClick={(event) => event.stopPropagation()}
            >
              <span className="planner-alert-icon">
                {alert.tone === "danger" && <ShieldAlert size={22} />}
                {alert.tone === "warning" && <AlertTriangle size={22} />}
                {alert.type === "success" && <CheckCircle2 size={22} />}
                {!alert.tone && alert.type === "confirm" && (
                  <AlertTriangle size={22} />
                )}
              </span>
              {alert.title && <h3 className="planner-alert-title">{alert.title}</h3>}
              <p className="planner-alert-message">{alert.message}</p>
              {alert.type === "confirm" ? (
                <div className="planner-alert-actions">
                  <button
                    type="button"
                    className={`ws-btn ${
                      alert.tone === "danger"
                        ? "ws-btn-danger"
                        : alert.tone === "warning"
                          ? "ws-btn-warning"
                          : "ws-btn-primary"
                    }`}
                    onClick={() => alert.onConfirm?.()}
                  >
                    {alert.confirmLabel || "Confirm"}
                  </button>
                  <button
                    type="button"
                    className="ws-btn ws-btn-ghost"
                    onClick={() => setAlert(null)}
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <div className="planner-alert-actions">
                  <button
                    type="button"
                    className={`ws-btn ${
                      alert.tone === "success"
                        ? "ws-btn-success"
                        : alert.tone === "warning"
                          ? "ws-btn-warning"
                          : "ws-btn-ghost"
                    }`}
                    onClick={() => setAlert(null)}
                  >
                    OK
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        <div className="planner-content">
          <section className="task-list-panel">
            <TaskList
              tasks={scheduledTasks}
              conflictIds={conflictIds}
              allTasks={scheduledTasks}
              focusTaskId={focusTaskId}
              readOnly={readOnly}
              onRename={handleRename}
              onStartChange={handleStartChange}
              onEndChange={handleEndChange}
              onDescriptionChange={handleDescriptionChange}
              onEstimatedHoursChange={handleEstimatedHoursChange}
              onDependenciesChange={handleDependenciesChange}
              onDependencyDrop={handleDependencyDrop}
              onSkillsChange={handleSkillsChange}
              onDelete={handleDeleteRequest}
              onDependencyHover={setHoveredDependency}
              onReorder={handleReorder}
            />
            {!readOnly ? (
              <button
                className="task-add-button"
                type="button"
                onClick={handleAddTask}
              >
                + Add task
              </button>
            ) : null}
          </section>

          <aside className="timeline-panel">
            {cycleWarning && (
              <div className="planner-inline-alert">
                <AlertTriangle size={16} />
                <span>{cycleWarning}</span>
              </div>
            )}
            {!cycleWarning && dependencyOrderWarning ? (
              <div className="planner-inline-alert">
                <AlertTriangle size={16} />
                <span>{dependencyOrderWarning}</span>
              </div>
            ) : null}
            <TimelinePreview
              tasks={scheduledTasks}
              conflictIds={conflictIds}
              missingDependencyIds={missingDependencyIds}
              highlightIds={timelineHighlightIds}
              blockedIds={blockedTimelineIds}
              delayedIds={delayedTimelineIds}
              blockedDependencyIds={blockedDependencyIds}
              onStartChange={handleStartChange}
            />
          </aside>
        </div>
      </div>
    </div>
  );
}
