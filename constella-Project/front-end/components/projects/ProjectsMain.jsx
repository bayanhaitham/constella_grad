"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { CheckCircle2, ChevronRight, FileUp, Plus, RotateCcw, Trash2, Users } from "lucide-react";
import dynamic from "next/dynamic";
import { useRouter, useSearchParams } from "next/navigation";
import {
  ProjectAnalysisModal,
  ProjectAnalyzerModal,
} from "./ProjectAnalyzerModal";
import { useSessionUser } from "../../lib/auth-client";
import {
  canManageProjects,
  filterProjectsByAccess,
} from "../../lib/permissions";
import { getSkillName } from "../../lib/planning";

const TeamBuilderModal = dynamic(() => import("./TeamBuilderModal"), {
  ssr: false,
});
import { apiClient } from "../../lib/apiClient";

const INITIAL_PROJECTS = [];

const buildEmptyAnalysis = (name) => ({
  project_name: name,
  analysis: {
    tasks: [],
    original_tasks: [],
  },
});

const formatDateLabel = (value) => {
  if (!value) return "New";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toISOString().split("T")[0];
};

const HOURS_PER_DAY = Number.parseInt(
  process.env.NEXT_PUBLIC_TASK_HOURS_PER_DAY || "8",
  10
);

const toNumber = (value, fallback) => {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : fallback;
};

const mapDbTaskToAnalysis = (task) => {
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
};

const hasBuiltTeam = (teamPayload) => {
  if (!teamPayload) return false;
  if (Array.isArray(teamPayload?.team) && teamPayload.team.length > 0) {
    return true;
  }
  return false;
};

const mapDbProjectToCard = (project) => {
  const deadline = project?.deadline || project?.end_date;
  const analysisTasks = Array.isArray(project?.tasks)
    ? project.tasks.map(mapDbTaskToAnalysis)
    : [];
  const derivedHasTasks =
    typeof project?.has_tasks === "boolean"
      ? project.has_tasks
      : analysisTasks.length > 0;
  const derivedHasTeam =
    typeof project?.has_team === "boolean"
      ? project.has_team
      : hasBuiltTeam(project?.team);
  const totalTasks = toNumber(project?.total_tasks, analysisTasks.length);
  const completedTasks = toNumber(
    project?.completed_tasks,
    analysisTasks.filter((task) =>
      ["done", "completed", "complete", "closed"].includes(
        String(task.status || "").toLowerCase()
      )
    ).length
  );
  const progress =
    typeof project?.progress === "number"
      ? Math.max(0, Math.min(100, project.progress))
      : totalTasks
        ? Math.round((completedTasks / totalTasks) * 100)
        : 0;
  const rawStatus = String(project?.status || "").toLowerCase();
  const isFinished = ["completed", "complete", "done", "closed"].includes(rawStatus);
  return {
    id: project.project_id,
    dbId: project.project_id,
    name: project.name,
    description: project.description || "",
    status: isFinished
      ? rawStatus === "closed"
        ? "Closed"
        : "Completed"
      : project.start_date
        ? "In Progress"
        : "Not Started",
    rawStatus: project?.status || "active",
    progress,
    accent: "purple",
    due: formatDateLabel(deadline),
    startDate: project.start_date,
    endDate: project.end_date,
    deadline: project.deadline,
    completedAt: project.completed_at,
    closedAt: project.closed_at,
    closeSummary: project.close_summary || "",
    totalTasks,
    completedTasks,
    teamSize: toNumber(project?.team_size, 0),
    lateTasks: toNumber(project?.late_tasks, 0),
    onTimeTasks: toNumber(project?.on_time_tasks, Math.max(0, totalTasks - toNumber(project?.late_tasks, 0))),
    durationDays: project?.days_from_start_to_completion ?? null,
    isFinished,
    hasTasks: derivedHasTasks,
    hasTeam: derivedHasTeam,
    team: project?.team || null,
    analysis: {
      project_name: project.name,
      analysis: {
        tasks: analysisTasks,
        original_tasks: analysisTasks,
      },
    },
  };
};

export default function ProjectsMain() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, isLoading: isUserLoading } = useSessionUser({ requireAuth: true });
  const [projects, setProjects] = useState(INITIAL_PROJECTS);
  const [isLoading, setIsLoading] = useState(true);
  const [loadingProgress, setLoadingProgress] = useState(0);
  const [startingProjectId, setStartingProjectId] = useState(null);
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [activeProjectId, setActiveProjectId] = useState(null);
  const [isPlannerOpen, setIsPlannerOpen] = useState(false);
  const [isTeamOpen, setIsTeamOpen] = useState(false);
  const [activeTeamProjectId, setActiveTeamProjectId] = useState(null);
  const [focusedTaskId, setFocusedTaskId] = useState(null);
  const [actionError, setActionError] = useState("");
  const [closeProjectId, setCloseProjectId] = useState(null);
  const [closeSummary, setCloseSummary] = useState("");
  const [isClosingProject, setIsClosingProject] = useState(false);
  const [deleteProjectId, setDeleteProjectId] = useState(null);
  const [isDeletingProject, setIsDeletingProject] = useState(false);
  const [reopeningProjectId, setReopeningProjectId] = useState(null);
  const [showCompletedProjects, setShowCompletedProjects] = useState(true);

  const progressDots = useMemo(() => Array.from({ length: 10 }), []);
  const loadingIntervalRef = useRef(null);
  const loadingTimeoutRef = useRef(null);
  const handledQueryRef = useRef("");
  const isManager = canManageProjects(user);

  const blockManagerAction = (message) => {
    setActionError(message || "Only project managers can perform this action.");
  };

  const applyProjectDetails = (projectId, details) => {
    if (!details) return;
    setProjects((prev) =>
      prev.map((project) =>
        project.id === projectId
          ? { ...mapDbProjectToCard(details), id: project.id }
          : project
      )
    );
  };

  useEffect(() => {
    if (!user) return undefined;

    let isMounted = true;
    setIsLoading(true);
    setLoadingProgress(0);
    if (loadingIntervalRef.current) {
      clearInterval(loadingIntervalRef.current);
    }
    if (loadingTimeoutRef.current) {
      clearTimeout(loadingTimeoutRef.current);
    }
    loadingIntervalRef.current = setInterval(() => {
      setLoadingProgress((prev) => {
        if (prev >= 90) return prev;
        const bump = Math.floor(6 + Math.random() * 10);
        return Math.min(90, prev + bump);
      });
    }, 280);

    const loadProjects = async () => {
      try {
        const data = await apiClient("/projects", { method: "GET" });
        const items = Array.isArray(data?.projects) ? data.projects : [];
        if (!isMounted) return;
        setProjects(filterProjectsByAccess(user, items).map(mapDbProjectToCard));
      } catch (err) {
        if (!isMounted) return;
        setActionError(err?.message || "Unable to load projects.");
      } finally {
        if (!isMounted) return;
        if (loadingIntervalRef.current) {
          clearInterval(loadingIntervalRef.current);
          loadingIntervalRef.current = null;
        }
        setLoadingProgress(100);
        loadingTimeoutRef.current = setTimeout(() => {
          if (isMounted) {
            setIsLoading(false);
          }
        }, 200);
      }
    };

    loadProjects();
    return () => {
      isMounted = false;
      if (loadingIntervalRef.current) {
        clearInterval(loadingIntervalRef.current);
        loadingIntervalRef.current = null;
      }
      if (loadingTimeoutRef.current) {
        clearTimeout(loadingTimeoutRef.current);
        loadingTimeoutRef.current = null;
      }
    };
  }, [user]);

  const handleAnalysisComplete = (payload) => {
    if (!isManager) {
      blockManagerAction();
      return;
    }
    const projectName = payload?.project_name?.trim() || "New project";
    const projectDescription = payload?.description?.trim() || "";
    const projectId = Date.now();
    const analysisPayload = payload
      ? { ...payload, project_name: projectName }
      : buildEmptyAnalysis(projectName);

    setProjects((prev) => [
      {
        id: projectId,
        name: projectName,
        description: projectDescription,
        status: "In Review",
        progress: 12,
        accent: "purple",
        due: "New",
        analysis: analysisPayload,
      },
      ...prev,
    ]);
    setActiveProjectId(projectId);
    setIsPlannerOpen(true);
  };

  const activeProject = projects.find((project) => project.id === activeProjectId);
  const activeTeamProject = projects.find(
    (project) => project.id === activeTeamProjectId
  );
  const closeProject = projects.find((project) => project.id === closeProjectId);
  const deleteProject = projects.find((project) => project.id === deleteProjectId);
  const activeProjects = projects.filter((project) => !project.isFinished);
  const completedProjects = projects.filter((project) => project.isFinished);
  const queryProjectId = searchParams?.get("projectId") || "";
  const queryTaskId = searchParams?.get("taskId") || "";
  const queryPanel = searchParams?.get("panel") || "";
  const queryCloseProject = searchParams?.get("closeProject") || "";

  const refreshProjectById = async (projectId) => {
    const target = projects.find((project) => project.id === projectId);
    if (!target?.dbId) return;
    try {
      const data = await apiClient(`/projects/${target.dbId}`, {
        method: "GET",
      });
      if (!data?.project_id) return;
      applyProjectDetails(projectId, data);
    } catch (err) {
      setActionError(err?.message || "Unable to load project details.");
    }
  };

  const refreshProjectTeam = async (projectId) => {
    const target = projects.find((project) => project.id === projectId);
    if (!target?.dbId) return;
    try {
      const data = await apiClient(`/projects/${target.dbId}/team`, {
        method: "GET",
      });
      const nextTeam = {
        team: data?.team || [],
        unassigned_tasks: data?.unassigned_tasks || [],
        num_employees: data?.num_employees ?? null,
        rationale: data?.rationale,
      };
      setProjects((prev) =>
        prev.map((project) =>
          project.id === projectId
            ? {
                ...project,
                team: nextTeam,
                hasTeam: hasBuiltTeam(nextTeam),
              }
            : project
        )
      );
    } catch (err) {
      setActionError(err?.message || "Unable to load team details.");
    }
  };

  useEffect(() => {
    if (isLoading || !queryProjectId || projects.length === 0) return;

    const target = projects.find(
      (project) =>
        String(project.dbId || project.id) === String(queryProjectId) ||
        String(project.id) === String(queryProjectId)
    );
    if (!target) return;

    const queryKey = `${queryProjectId}:${queryTaskId}:${queryPanel || "timeline"}`;
    if (handledQueryRef.current === queryKey) return;
    handledQueryRef.current = queryKey;

    if (queryPanel === "team") {
      setActiveTeamProjectId(target.id);
      setIsTeamOpen(true);
      refreshProjectTeam(target.id);
      return;
    }

    if (queryCloseProject) {
      setCloseProjectId(target.id);
      setCloseSummary("");
      return;
    }

    setFocusedTaskId(queryTaskId || null);
    setActiveProjectId(target.id);
    setIsPlannerOpen(true);
    refreshProjectById(target.id);
  }, [isLoading, projects, queryCloseProject, queryPanel, queryProjectId, queryTaskId]);

  const handleOpenPlanner = (projectId) => {
    setFocusedTaskId(null);
    setActiveProjectId(projectId);
    setIsPlannerOpen(true);
    refreshProjectById(projectId);
  };

  const handleOpenTeamBuilder = (projectId) => {
    const target = projects.find((project) => project.id === projectId);
    const hasTeam = Boolean(
      target?.team?.team?.length || target?.team?.unassigned_tasks?.length
    );
    if (!isManager && !hasTeam) {
      blockManagerAction("Only project managers can build or change teams.");
      return;
    }
    setActiveTeamProjectId(projectId);
    setIsTeamOpen(true);
    refreshProjectTeam(projectId);
  };

  const handleSaveTeam = async (updatedTeam) => {
    if (!isManager) {
      throw new Error("Only project managers can save teams.");
    }
    if (!activeTeamProjectId) return;
    const target = projects.find((project) => project.id === activeTeamProjectId);
    if (!target?.dbId) {
      const message = "Save the project before saving the team.";
      setActionError(message);
      throw new Error(message);
    }

    setActionError("");
    const payload = {
      project_id: target.dbId,
      team: updatedTeam?.team || [],
      unassigned_tasks: updatedTeam?.unassigned_tasks || [],
      num_employees: updatedTeam?.num_employees || null,
    };

    try {
      await apiClient("/projects/save-team", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      const learningTeam = (updatedTeam?.team || []).filter((member) =>
        (member?.assignments || []).some(
          (assignment) => (assignment?.missing_skills || []).length > 0
        )
      );
      if (learningTeam.length) {
        try {
          const delivery = await apiClient("/projects/send-learning-paths", {
            method: "POST",
            body: JSON.stringify({ team: learningTeam }),
          });
          const failedCount = (delivery?.failed || []).length;
          const skippedCount = (delivery?.skipped || []).length;
          if (failedCount || skippedCount) {
            setActionError(
              `Team saved, but ${failedCount + skippedCount} learning path email${
                failedCount + skippedCount === 1 ? "" : "s"
              } could not be delivered.`
            );
          }
        } catch (emailError) {
          setActionError(
            emailError?.message || "Team saved, but learning path emails could not be sent."
          );
        }
      }
      setProjects((prev) =>
        prev.map((project) =>
          project.id === activeTeamProjectId
            ? { ...project, team: updatedTeam, hasTeam: true }
            : project
        )
      );
    } catch (err) {
      const message = err?.message || "Unable to save team.";
      setActionError(message);
      throw err;
    }
  };
  const handleSaveProject = async (updated) => {
    if (!isManager) {
      throw new Error("Only project managers can edit projects.");
    }
    if (!activeProjectId) return;
    const target = projects.find((project) => project.id === activeProjectId);
    if (!target) return;

    setActionError("");
    const payload = {
      project_id: target.dbId,
      name: target.name,
      description: target.description || "",
      budget: target.budget ?? null,
      tasks: (updated?.analysis?.tasks || []).map((task) => ({
        ...task,
        // The operational task API stores skill names. Required-level objects
        // remain in the client analysis used by the team builder.
        skills: (task?.skills || []).map(getSkillName).filter(Boolean),
      })),
    };

    try {
      const saved = await apiClient("/projects/save", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      setProjects((prev) =>
        prev.map((project) =>
          project.id === activeProjectId
            ? {
                ...project,
                analysis: updated,
                dbId: saved?.project_id ?? project.dbId,
                startDate: saved?.start_date ?? project.startDate,
                endDate: saved?.end_date ?? project.endDate,
                deadline: saved?.deadline ?? project.deadline,
                due: saved?.deadline ? formatDateLabel(saved.deadline) : project.due,
              }
            : project
        )
      );
    } catch (err) {
      const message = err?.message || "Unable to save project.";
      setActionError(message);
    }
  };

  const handleStartProject = async (projectId) => {
    if (!isManager) {
      blockManagerAction();
      return;
    }
    const target = projects.find((project) => project.id === projectId);
    if (!target?.dbId) {
      setActionError("Save the project before starting it.");
      return;
    }
    const targetAssignments =
      target?.team?.team?.reduce(
        (count, member) => count + (member?.assignments?.length || 0),
        0
      ) || 0;
    const targetUnassigned = target?.team?.unassigned_tasks?.length || 0;
    const targetHasCompleteTeam =
      targetAssignments > 0 && targetUnassigned === 0;
    if (!targetHasCompleteTeam) {
      setActionError("Build and save a team with every task assigned before starting the project.");
      return;
    }

    setActionError("");
    setStartingProjectId(projectId);
    try {
      const updated = await apiClient("/projects/start", {
        method: "POST",
        body: JSON.stringify({
          project_id: target.dbId,
        }),
      });
      setProjects((prev) =>
        prev.map((project) =>
          project.id === projectId
            ? {
                ...project,
                status: "In Progress",
                startDate: updated?.start_date ?? project.startDate,
                endDate: updated?.end_date ?? project.endDate,
                deadline: updated?.deadline ?? project.deadline,
                due: updated?.deadline ? formatDateLabel(updated.deadline) : project.due,
              }
            : project
        )
      );
    } catch (err) {
      setActionError(err?.message || "Unable to start project.");
    } finally {
      setStartingProjectId(null);
    }
  };

  const openCloseProjectModal = (projectId) => {
    setCloseProjectId(projectId);
    setCloseSummary("");
  };

  const handleCloseProject = async () => {
    if (!isManager || !closeProject?.dbId) {
      blockManagerAction();
      return;
    }
    setIsClosingProject(true);
    setActionError("");
    try {
      const data = await apiClient(`/projects/${closeProject.dbId}/close`, {
        method: "POST",
        body: JSON.stringify({ summary: closeSummary }),
      });
      const nextProject = data?.project || data?.stats;
      setProjects((prev) =>
        prev.map((project) =>
          project.id === closeProject.id
            ? {
                ...project,
                rawStatus: nextProject?.status || "closed",
                status: "Closed",
                isFinished: true,
                completedAt: nextProject?.completed_at || project.completedAt,
                closedAt: nextProject?.closed_at || project.closedAt,
                closeSummary: nextProject?.close_summary || closeSummary,
                totalTasks: nextProject?.total_tasks ?? project.totalTasks,
                teamSize: nextProject?.team_size ?? nextProject?.total_team_members ?? project.teamSize,
                lateTasks: nextProject?.late_tasks ?? project.lateTasks,
                onTimeTasks: nextProject?.on_time_tasks ?? project.onTimeTasks,
                durationDays:
                  nextProject?.days_from_start_to_completion ?? project.durationDays,
              }
            : project
        )
      );
      setCloseProjectId(null);
      setCloseSummary("");
      setShowCompletedProjects(true);
    } catch (err) {
      setActionError(err?.message || "Unable to close project.");
    } finally {
      setIsClosingProject(false);
    }
  };

  const handleReopenProject = async (projectId) => {
    if (!isManager) {
      blockManagerAction();
      return;
    }
    const target = projects.find((project) => project.id === projectId);
    if (!target?.dbId) return;
    setReopeningProjectId(projectId);
    setActionError("");
    try {
      const data = await apiClient(`/projects/${target.dbId}/reopen`, {
        method: "POST",
      });
      const nextProject = data?.project || data?.stats;
      setProjects((prev) =>
        prev.map((project) =>
          project.id === projectId
            ? {
                ...project,
                rawStatus: nextProject?.status || "active",
                status: project.startDate ? "In Progress" : "Not Started",
                isFinished: false,
                completedAt: null,
                closedAt: null,
              }
            : project
        )
      );
    } catch (err) {
      setActionError(err?.message || "Unable to reopen project.");
    } finally {
      setReopeningProjectId(null);
    }
  };

  const handleDeleteProject = async () => {
    if (!isManager || !deleteProject?.dbId) {
      blockManagerAction();
      return;
    }
    setIsDeletingProject(true);
    setActionError("");
    try {
      await apiClient(`/projects/${deleteProject.dbId}`, { method: "DELETE" });
      setProjects((prev) => prev.filter((project) => project.id !== deleteProject.id));
      setDeleteProjectId(null);
    } catch (err) {
      setActionError(err?.message || "Unable to delete project.");
    } finally {
      setIsDeletingProject(false);
    }
  };

  return (
    <>
      <div className="ws-shell">
        <header className="ws-header">
          <div>
            <p className="ws-kicker">Projects</p>
            <h1 className="ws-title">
              Manage projects smarter with AI-powered planning.
            </h1>
            <p className="ws-subtitle">
              {isManager
                ? "Create new initiatives, upload briefs, and generate task plans in seconds."
                : "View the projects you are assigned to and follow their current delivery plan."}
            </p>
          </div>
          {isManager ? (
            <div className="ws-actions">
              <button className="ws-btn ws-btn-ghost">
                <FileUp size={16} />
                Import
              </button>
              <button
                className="ws-btn ws-btn-primary"
                onClick={() => setIsCreateOpen(true)}
              >
                <Plus size={16} />
                New project
              </button>
            </div>
          ) : null}
        </header>

        <section className="ws-panel">
          <div className="ws-panel-head">
            <div>
              <h2>Project Portfolio</h2>
              <p>Track delivery and velocity across active initiatives.</p>
            </div>
            <button className="ws-btn ws-btn-ghost">Filter</button>
          </div>
          {actionError && <p className="ws-error">{actionError}</p>}

          <div className="ws-card-grid">
            {isLoading || isUserLoading ? (
              <div className="ws-loading">
                <div className="ws-loading-card" role="status" aria-live="polite">
                  <div className="ws-loading-head">
                    <span className="ws-loading-title">Loading projects</span>
                    <span className="ws-loading-percent">{loadingProgress}%</span>
                  </div>
                  <div className="ws-loading-bar" aria-hidden="true">
                    <span
                      className="ws-loading-bar-fill"
                      style={{ width: `${loadingProgress}%` }}
                    />
                  </div>
                  <p className="ws-loading-subtitle">
                    Loading your latest project portfolio. Please wait…
                  </p>
                </div>
              </div>
            ) : projects.length === 0 ? (
              <div className="ws-empty">
                {isManager
                  ? "No projects yet. Create one to get started."
                  : "No assigned projects yet."}
              </div>
            ) : (
              activeProjects.map((project) => {
                const isStarted = Boolean(project.startDate);
                const isStarting = startingProjectId === project.id;
                const canBuildTeam =
                  typeof project?.hasTasks === "boolean"
                    ? project.hasTasks
                    : Boolean(project?.analysis?.analysis?.tasks?.length);
                const hasTeam =
                  typeof project?.hasTeam === "boolean"
                    ? project.hasTeam
                    : Boolean(
                        project?.team?.team?.length ||
                          project?.team?.unassigned_tasks?.length
                      );
                const assignmentCount =
                  project?.team?.team?.reduce(
                    (count, member) => count + (member?.assignments?.length || 0),
                    0
                  ) || 0;
                const unassignedCount = project?.team?.unassigned_tasks?.length || 0;
                const hasCompleteTeam = assignmentCount > 0 && unassignedCount === 0;
                return (
                <article
                  key={project.id}
                  className={`ws-project-card ws-accent-${project.accent}`}
                  role="button"
                  tabIndex={0}
                  aria-label={`Open timeline for ${project.name}`}
                  onClick={() => handleOpenPlanner(project.id)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      handleOpenPlanner(project.id);
                    }
                  }}
                >
                  <div className="ws-card-head">
                    <span className="ws-pill">{project.status}</span>
                    <span className="ws-date">{project.due}</span>
                  </div>
                  <h3>{project.name}</h3>
                  {isManager && project.progress >= 100 && project.totalTasks > 0 ? (
                    <div className="ws-completion-banner">
                      <CheckCircle2 size={16} />
                      <span>All tasks complete. Ready to close this project?</span>
                      <button
                        type="button"
                        className="ws-btn ws-btn-primary ws-project-action-btn"
                        onClick={(event) => {
                          event.stopPropagation();
                          openCloseProjectModal(project.id);
                        }}
                        onKeyDown={(event) => event.stopPropagation()}
                      >
                        Close Project
                      </button>
                    </div>
                  ) : null}
                  <div className="ws-progress">
                    <div className="ws-dots">
                      {progressDots.map((_, idx) => (
                        <span
                          key={`${project.id}-${idx}`}
                          className={
                            idx < Math.round(project.progress / 10)
                              ? "ws-dot is-active"
                              : "ws-dot"
                          }
                        />
                      ))}
                    </div>
                    <span>{project.progress}%</span>
                  </div>
                  <div className="ws-project-actions">
                    {isManager ? (
                      <>
                        <button
                          type="button"
                          className="ws-btn ws-project-action-btn is-start"
                          disabled={!project.dbId || !hasCompleteTeam || isStarted || isStarting}
                          onClick={(event) => {
                            event.stopPropagation();
                            handleStartProject(project.id);
                          }}
                          onKeyDown={(event) => event.stopPropagation()}
                          title={
                            !project.dbId
                              ? "Save the project first"
                              : !hasCompleteTeam
                                ? "Build and save a team with every task assigned first"
                              : isStarted
                                ? "Project already started"
                                : "Start project and calculate dates"
                          }
                        >
                          {isStarting ? "Starting..." : isStarted ? "Started" : "Start project"}
                        </button>
                        {hasTeam ? (
                          <>
                            <button
                              type="button"
                              className="ws-btn ws-project-action-btn is-success"
                              disabled
                              title="Team already built"
                            >
                              Team built
                            </button>
                            <button
                              type="button"
                              className="ws-btn ws-btn-ghost ws-project-action-btn"
                              onClick={(event) => {
                                event.stopPropagation();
                                handleOpenTeamBuilder(project.id);
                              }}
                              onKeyDown={(event) => event.stopPropagation()}
                              title="View team"
                            >
                              <Users size={16} />
                              View team
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="ws-btn ws-btn-ghost ws-project-action-btn"
                            disabled={!canBuildTeam}
                            onClick={(event) => {
                              event.stopPropagation();
                              handleOpenTeamBuilder(project.id);
                            }}
                            onKeyDown={(event) => event.stopPropagation()}
                            title={
                              canBuildTeam
                                ? "Build a team for this project"
                                : "Run project analysis first"
                            }
                          >
                            <Users size={16} />
                            Build team
                          </button>
                        )}
                      </>
                    ) : hasTeam ? (
                      <button
                        type="button"
                        className="ws-btn ws-btn-ghost ws-project-action-btn"
                        onClick={(event) => {
                          event.stopPropagation();
                          handleOpenTeamBuilder(project.id);
                        }}
                        onKeyDown={(event) => event.stopPropagation()}
                        title="View project team"
                      >
                        <Users size={16} />
                        View team
                      </button>
                    ) : null}
                    <div className="ws-project-cta">
                      <span>{isManager ? "Open timeline" : "View details"}</span>
                      <ChevronRight size={16} />
                    </div>
                    {isManager ? (
                      <button
                        type="button"
                        className="ws-btn ws-project-action-btn is-danger"
                        onClick={(event) => {
                          event.stopPropagation();
                          setDeleteProjectId(project.id);
                        }}
                        onKeyDown={(event) => event.stopPropagation()}
                        title="Permanently delete project"
                      >
                        <Trash2 size={16} />
                        Delete
                      </button>
                    ) : null}
                  </div>
                </article>
              );
              })
            )}
          </div>
        </section>

        {!isLoading && completedProjects.length ? (
          <section className="ws-panel ws-completed-projects">
            <div className="ws-panel-head">
              <div>
                <h2>Completed Projects</h2>
                <p>Closed and completed initiatives are kept here for review.</p>
              </div>
              <button
                type="button"
                className="ws-btn ws-btn-ghost"
                onClick={() => setShowCompletedProjects((value) => !value)}
              >
                {showCompletedProjects ? "Hide" : "Show"} completed
              </button>
            </div>
            {showCompletedProjects ? (
              <div className="ws-card-grid">
                {completedProjects.map((project) => (
                  <article
                    key={project.id}
                    className="ws-project-card ws-project-card-completed"
                  >
                    <div className="ws-card-head">
                      <span className="ws-pill ws-pill-completed">
                        <CheckCircle2 size={14} />
                        {project.status}
                      </span>
                      <span className="ws-date">
                        {formatDateLabel(project.closedAt || project.completedAt)}
                      </span>
                    </div>
                    <h3>{project.name}</h3>
                    <p className="ws-completed-meta">
                      {project.completedTasks || project.totalTasks} of {project.totalTasks} tasks completed
                    </p>
                    <div className="ws-progress">
                      <div className="ws-dots">
                        {progressDots.map((_, idx) => (
                          <span
                            key={`${project.id}-completed-${idx}`}
                            className="ws-dot is-active"
                          />
                        ))}
                      </div>
                      <span>100%</span>
                    </div>
                    <div className="ws-project-actions">
                      <button
                        type="button"
                        className="ws-btn ws-btn-ghost ws-project-action-btn"
                        onClick={() => handleReopenProject(project.id)}
                        disabled={reopeningProjectId === project.id}
                      >
                        <RotateCcw size={16} />
                        {reopeningProjectId === project.id ? "Reopening..." : "Reopen"}
                      </button>
                      {isManager ? (
                        <button
                          type="button"
                          className="ws-btn ws-project-action-btn is-danger"
                          onClick={() => setDeleteProjectId(project.id)}
                        >
                          <Trash2 size={16} />
                          Delete
                        </button>
                      ) : null}
                    </div>
                  </article>
                ))}
              </div>
            ) : null}
          </section>
        ) : null}
      </div>

      {isManager ? (
        <ProjectAnalyzerModal
          open={isCreateOpen}
          onClose={() => setIsCreateOpen(false)}
          onComplete={handleAnalysisComplete}
        />
      ) : null}
      {closeProject ? (
        <div className="ws-modal-backdrop is-open" role="presentation">
          <section
            className="ws-close-project-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="close-project-title"
          >
            <div className="ws-panel-head">
              <div>
                <p className="ws-kicker">Project Completion</p>
                <h2 id="close-project-title">Close {closeProject.name}</h2>
                <p>Review the final project stats before formally closing it.</p>
              </div>
            </div>
            <div className="ws-close-stats">
              <div>
                <span>Total tasks</span>
                <strong>{closeProject.totalTasks}</strong>
              </div>
              <div>
                <span>Team size</span>
                <strong>{closeProject.teamSize}</strong>
              </div>
              <div>
                <span>Duration</span>
                <strong>
                  {closeProject.durationDays == null
                    ? "N/A"
                    : `${closeProject.durationDays} days`}
                </strong>
              </div>
              <div>
                <span>On time</span>
                <strong>{closeProject.onTimeTasks}</strong>
              </div>
              <div>
                <span>Late</span>
                <strong>{closeProject.lateTasks}</strong>
              </div>
            </div>
            <label className="ws-close-note">
              <span>Project retrospective / notes</span>
              <textarea
                value={closeSummary}
                onChange={(event) => setCloseSummary(event.target.value)}
                rows={4}
                placeholder="What went well, risks resolved, or handoff notes."
                disabled={isClosingProject}
              />
            </label>
            <div className="ws-close-actions">
              <button
                type="button"
                className="ws-btn ws-btn-ghost"
                onClick={() => {
                  setCloseProjectId(null);
                  setCloseSummary("");
                }}
                disabled={isClosingProject}
              >
                Keep Active
              </button>
              <button
                type="button"
                className="ws-btn ws-btn-primary"
                onClick={handleCloseProject}
                disabled={isClosingProject}
              >
                {isClosingProject ? "Closing..." : "Close Project"}
              </button>
            </div>
          </section>
        </div>
      ) : null}
      {deleteProject ? (
        <div className="ws-modal-backdrop is-open" role="presentation">
          <section
            className="ws-close-project-modal ws-delete-project-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-project-title"
          >
            <div className="ws-panel-head">
              <div>
                <p className="ws-kicker">Permanent deletion</p>
                <h2 id="delete-project-title">Delete {deleteProject.name}?</h2>
                <p>
                  This permanently deletes the project, its tasks, assignments,
                  alerts, progress, and timeline data. This cannot be undone.
                </p>
              </div>
            </div>
            <div className="ws-close-actions">
              <button
                type="button"
                className="ws-btn ws-btn-ghost"
                onClick={() => setDeleteProjectId(null)}
                disabled={isDeletingProject}
              >
                Cancel
              </button>
              <button
                type="button"
                className="ws-btn ws-project-action-btn is-danger"
                onClick={handleDeleteProject}
                disabled={isDeletingProject}
              >
                <Trash2 size={16} />
                {isDeletingProject ? "Deleting..." : "Delete permanently"}
              </button>
            </div>
          </section>
        </div>
      ) : null}
      <ProjectAnalysisModal
        open={isPlannerOpen}
        onClose={() => {
          setIsPlannerOpen(false);
          setFocusedTaskId(null);
          const returnTo = searchParams?.get("returnToAlert");
          const params = new URLSearchParams(searchParams?.toString() || "");
          params.delete("openPlanner");
          params.delete("focusTask");
          params.delete("returnToAlert");

          if (returnTo) {
            window.location.href = `/notifications?openAlert=${returnTo}`;
          } else {
            router.replace(`${window.location.pathname}?${params.toString()}`);
            setActiveProjectId(null);
          }
        }}
        analysis={activeProject?.analysis}
        onSave={handleSaveProject}
        isSaved={Boolean(activeProject?.dbId)}
        readOnly={!isManager}
        focusTaskId={focusedTaskId}
        forceShowSave={Boolean(searchParams?.get("returnToAlert"))}
      />
      <TeamBuilderModal
        open={isTeamOpen}
        onClose={() => {
          setIsTeamOpen(false);
          const returnTo = searchParams?.get("returnToAlert");
          const params = new URLSearchParams(searchParams?.toString() || "");
          params.delete("panel");
          params.delete("returnToAlert");

          if (returnTo) {
            window.location.href = `/notifications?openAlert=${returnTo}`;
          } else {
            router.replace(`${window.location.pathname}?${params.toString()}`);
            setActiveTeamProjectId(null);
          }
        }}
        project={activeTeamProject}
        onSave={handleSaveTeam}
        readOnly={!isManager}
      />
    </>
  );
}
