"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { AlertTriangle, Archive, BookOpen, FileText, RotateCcw } from "lucide-react";
import { apiClient } from "../../lib/apiClient";
import { useSessionUser } from "../../lib/auth-client";
import { getSkillName } from "../../lib/planning";
import { isProjectManager } from "../../lib/permissions";
import {
  ProjectAnalysisModal,
  ProjectAnalyzerModal,
} from "../projects/ProjectAnalyzerModal";
import ActiveProjects from "./ActiveProjects";
import AttentionRequired from "./AttentionRequired";
import DashboardEmptyState from "./DashboardEmptyState";
import DashboardHeader from "./DashboardHeader";
import DashboardSkeleton from "./DashboardSkeleton";
import PortfolioSummary from "./PortfolioSummary";
import RecentActivity from "./RecentActivity";
import TeamWorkload from "./TeamWorkload";
import UpcomingDeadlines from "./UpcomingDeadlines";
import {
  EMPTY_EMPLOYEE_DATA,
  EMPTY_MANAGER_DATA,
  deadlineStatus,
  pluralize,
  safeNumber,
  toneForSeverity,
} from "./dashboard-utils";

function ErrorState({ message, onRetry }) {
  return (
    <main className="co-dashboard">
      <section className="co-panel co-error" role="alert">
        <AlertTriangle size={18} />
        <div>
          <h1>Dashboard could not be loaded.</h1>
          <p>{message || "Please try again."}</p>
        </div>
        <button type="button" className="co-btn co-btn-primary" onClick={onRetry}>
          Retry
        </button>
      </section>
    </main>
  );
}

function normalizeEmployeeTask(task) {
  return {
    task_id: task?.task_id,
    task_name: task?.task_name || task?.name || "Untitled task",
    project_id: task?.project_id,
    project_name: task?.project_name || "",
    deadline: task?.deadline,
    status_label: task?.reason || deadlineStatus(task?.deadline),
    assignee: "",
  };
}

function StatusTaskRow({ task }) {
  const status = task?.reason || task?.status || "Focus";
  const tone = toneForSeverity(status);

  return (
    <article className="co-list-row">
      <div className="co-list-main">
        <h3>{task?.task_name || "Untitled task"}</h3>
        <p>{task?.project_name || "Project"}</p>
      </div>
      <div className="co-list-side">
        <span className={`co-badge co-badge-${tone}`}>{status}</span>
        <Link href="/tasks" className="co-row-link">
          Open Task
        </Link>
      </div>
    </article>
  );
}

function MyActiveTasks({ tasks }) {
  const activeTasks = (Array.isArray(tasks) ? tasks : [])
    .filter((task) => !String(task?.status || "").toLowerCase().includes("complete"))
    .slice(0, 4);

  return (
    <section className="co-panel" aria-labelledby="my-active-tasks-title">
      <div className="co-section-heading co-section-heading-row">
        <div>
          <h2 id="my-active-tasks-title">My Active Tasks</h2>
          <p>Current work assigned to you.</p>
        </div>
        <Link href="/tasks" className="co-link">
          View all tasks
        </Link>
      </div>
      <div className="co-list">
        {activeTasks.length ? (
          activeTasks.map((task) => <StatusTaskRow key={task.task_id} task={task} />)
        ) : (
          <DashboardEmptyState title="No active tasks.">
            Assigned work will appear here.
          </DashboardEmptyState>
        )}
      </div>
    </section>
  );
}

function LearningRecommendation({ learning }) {
  const item = Array.isArray(learning) ? learning[0] : null;

  return (
    <section className="co-panel" aria-labelledby="learning-title">
      <div className="co-section-heading">
        <h2 id="learning-title">Learning Recommendation</h2>
        <p>One skill that may help upcoming work.</p>
      </div>
      {item ? (
        <article className="co-learning-recommendation">
          <span className="co-learning-icon" aria-hidden="true">
            <BookOpen size={18} />
          </span>
          <div>
            <h3>{item.skill}</h3>
            <p>
              {item.sent
                ? "Learning path sent to your email."
                : `Required for ${pluralize(safeNumber(item.task_count), "upcoming task")}.`}
            </p>
          </div>
          <Link href="/notifications" className="co-btn co-btn-secondary">
            View Learning Path
          </Link>
        </article>
      ) : (
        <DashboardEmptyState title="No learning recommendation.">
          Skill recommendations will appear when a gap is detected.
        </DashboardEmptyState>
      )}
    </section>
  );
}

function ArchivedProjectsPanel({ projects, restoringProjectId, onRestore }) {
  const archived = Array.isArray(projects) ? projects.slice(0, 3) : [];

  if (!archived.length) return null;

  return (
    <section className="co-section" aria-labelledby="archived-projects-title">
      <div className="co-section-heading co-section-heading-row">
        <div>
          <h2 id="archived-projects-title">Archived Projects</h2>
          <p>Historical projects are preserved for reports and analytics.</p>
        </div>
        <Link href="/projects" className="co-link">
          View archive
        </Link>
      </div>
      <div className="co-project-grid">
        {archived.map((project) => {
          const projectId = project?.project_id;
          const totalTasks = safeNumber(project?.total_tasks);
          const completedTasks = safeNumber(project?.completed_tasks);
          const progress = safeNumber(project?.completion_percentage);
          return (
            <article key={projectId || project?.name} className="co-project-card">
              <div className="co-card-head">
                <h3>{project?.name || "Untitled project"}</h3>
                <span className="co-badge co-badge-success">
                  <Archive size={14} />
                  Archived
                </span>
              </div>
              <p className="co-project-count">
                {completedTasks} of {totalTasks} tasks completed
              </p>
              <div className="co-progress-row" aria-label={`${progress}% complete`}>
                <div className="co-progress">
                  <span style={{ width: `${progress}%` }} />
                </div>
                <strong>{progress}%</strong>
              </div>
              <div className="co-project-details">
                <span>Start: {project?.start_date || "N/A"}</span>
                <span>Archived: {project?.end_date || "N/A"}</span>
              </div>
              <div className="co-project-actions">
                <Link
                  href={`/projects?reportProject=${projectId}`}
                  className="co-btn co-btn-secondary"
                >
                  <FileText size={16} />
                  View Report
                </Link>
                <button
                  type="button"
                  className="co-btn co-btn-secondary"
                  onClick={() => onRestore(projectId)}
                  disabled={!projectId || restoringProjectId === projectId}
                >
                  <RotateCcw size={16} />
                  {restoringProjectId === projectId ? "Restoring..." : "Restore"}
                </button>
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}

function ManagerDashboard({ data, user, onCreateProject, restoringProjectId, onRestoreArchivedProject }) {
  const unreadCount = safeNumber(data?.kpis?.open_alerts);
  const readyToCloseProjects = (Array.isArray(data?.completed_projects)
    ? data.completed_projects
    : []
  ).filter((project) => String(project?.status || "").toLowerCase() !== "closed");

  return (
    <main className="co-dashboard">
      <DashboardHeader
        user={user}
        isManager
        subtitle="Here is what needs your attention today."
        unreadCount={unreadCount}
        onCreateProject={onCreateProject}
      />
      <div className="co-top-grid">
        <AttentionRequired data={data} />
        <PortfolioSummary kpis={data?.kpis} />
      </div>
      <ActiveProjects projects={data?.project_health} />
      <TeamWorkload members={data?.team_capacity} />
      {readyToCloseProjects.length ? (
        <ActiveProjects
          projects={readyToCloseProjects}
          title="Ready to Close"
          description="All tasks are complete. These projects need PM closure."
          emptyTitle="No projects ready to close."
          headingId="ready-to-close-projects-title"
        />
      ) : null}
      <ArchivedProjectsPanel
        projects={data?.archived_projects}
        restoringProjectId={restoringProjectId}
        onRestore={onRestoreArchivedProject}
      />
      <div className="co-bottom-grid">
        <UpcomingDeadlines tasks={data?.upcoming_deadlines} />
        <RecentActivity items={data?.recent_activity} />
      </div>
    </main>
  );
}

function EmployeeDashboard({ data, user }) {
  const focusItems = Array.isArray(data?.todays_focus) ? data.todays_focus.slice(0, 3) : [];
  const activeTasks = Array.isArray(data?.my_tasks) ? data.my_tasks : [];
  const upcoming = activeTasks
    .filter((task) => task?.deadline)
    .map(normalizeEmployeeTask)
    .sort((left, right) => {
      const leftOverdue = left.status_label === "Overdue" ? 0 : 1;
      const rightOverdue = right.status_label === "Overdue" ? 0 : 1;
      if (leftOverdue !== rightOverdue) return leftOverdue - rightOverdue;
      return new Date(left.deadline || 8640000000000000) - new Date(right.deadline || 8640000000000000);
    });
  const activity = (Array.isArray(data?.notifications) ? data.notifications : []).map((item) => ({
    title: item.title,
    type: item.type,
    created_at: item.created_at,
  }));

  return (
    <main className="co-dashboard">
      <DashboardHeader
        user={user}
        isManager={false}
        subtitle="Here is your work for today."
        unreadCount={safeNumber(data?.kpis?.notifications)}
      />
      <section className="co-panel" aria-labelledby="today-focus-title">
        <div className="co-section-heading">
          <h2 id="today-focus-title">Today&apos;s Focus</h2>
          <p>Tasks most likely to need your attention now.</p>
        </div>
        <div className="co-list">
          {focusItems.length ? (
            focusItems.map((task) => <StatusTaskRow key={task.task_id} task={task} />)
          ) : (
            <DashboardEmptyState title="No urgent focus items.">
              Your active work is currently clear of urgent signals.
            </DashboardEmptyState>
          )}
        </div>
      </section>
      <div className="co-bottom-grid">
        <MyActiveTasks tasks={activeTasks} />
        <UpcomingDeadlines tasks={upcoming} />
      </div>
      <div className="co-bottom-grid">
        <LearningRecommendation learning={data?.learning} />
        <RecentActivity items={activity} />
      </div>
    </main>
  );
}

export default function DashboardMain() {
  const { user, isLoading: isUserLoading } = useSessionUser({ requireAuth: true });
  const [data, setData] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState("");
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [analysisResult, setAnalysisResult] = useState(null);
  const [isResultOpen, setIsResultOpen] = useState(false);
  const [restoringProjectId, setRestoringProjectId] = useState(null);

  const isManager = isProjectManager(user);
  const endpoint = useMemo(
    () => (isManager ? "/dashboard/manager" : "/dashboard/employee"),
    [isManager]
  );

  const loadDashboard = useCallback(async () => {
    if (!user) return;
    setIsLoading(true);
    setError("");
    try {
      let payload = await apiClient(endpoint, { method: "GET" });
      if (isManager) {
        try {
          const archived = await apiClient("/projects/archived", { method: "GET" });
          payload = {
            ...payload,
            archived_projects: Array.isArray(archived?.projects) ? archived.projects : [],
          };
        } catch {
          payload = { ...payload, archived_projects: [] };
        }
      }
      setData(payload);
    } catch (err) {
      setError(err?.message || "Unable to load dashboard.");
      setData(isManager ? EMPTY_MANAGER_DATA : EMPTY_EMPLOYEE_DATA);
    } finally {
      setIsLoading(false);
    }
  }, [endpoint, isManager, user]);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  const handleAnalysisComplete = (payload) => {
    setAnalysisResult(payload);
    setIsResultOpen(true);
  };

  const handleSaveAnalyzedProject = useCallback(
    async (updated) => {
      if (!isManager) {
        throw new Error("Only project managers can create projects.");
      }

      const projectName = String(updated?.project_name || "").trim();
      if (!projectName) {
        throw new Error("Project name is required.");
      }

      const requestedTeamSize = Number.parseInt(
        updated?.requested_team_size ?? updated?.analysis?.requested_team_size,
        10
      );
      const payload = {
        name: projectName,
        description: String(updated?.description || "").trim(),
        requested_team_size: Number.isFinite(requestedTeamSize)
          ? requestedTeamSize
          : null,
        tasks: (updated?.analysis?.tasks || []).map((task) => ({
          ...task,
          skills: (task?.skills || []).map(getSkillName).filter(Boolean),
        })),
      };

      const saved = await apiClient("/projects/save", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      setAnalysisResult((current) => ({
        ...(current || updated),
        ...updated,
        project_id: saved?.project_id,
      }));
      await loadDashboard();
    },
    [isManager, loadDashboard]
  );

  const handleRestoreArchivedProject = useCallback(
    async (projectId) => {
      if (!projectId) return;
      setRestoringProjectId(projectId);
      setError("");
      try {
        await apiClient(`/projects/${projectId}/unarchive`, { method: "PUT" });
        await loadDashboard();
      } catch (err) {
        setError(err?.message || "Unable to restore archived project.");
      } finally {
        setRestoringProjectId(null);
      }
    },
    [loadDashboard]
  );

  if (isUserLoading || isLoading) return <DashboardSkeleton />;
  if (error) return <ErrorState message={error} onRetry={loadDashboard} />;

  return (
    <>
      {isManager ? (
        <ManagerDashboard
          data={data || EMPTY_MANAGER_DATA}
          user={user}
          onCreateProject={() => setIsCreateOpen(true)}
          restoringProjectId={restoringProjectId}
          onRestoreArchivedProject={handleRestoreArchivedProject}
        />
      ) : (
        <EmployeeDashboard data={data || EMPTY_EMPLOYEE_DATA} user={user} />
      )}

      <ProjectAnalyzerModal
        open={isCreateOpen}
        onClose={() => setIsCreateOpen(false)}
        onComplete={handleAnalysisComplete}
      />
      <ProjectAnalysisModal
        open={isResultOpen}
        onClose={() => {
          setIsResultOpen(false);
          setAnalysisResult(null);
        }}
        analysis={analysisResult}
        onSave={handleSaveAnalyzedProject}
      />
    </>
  );
}
