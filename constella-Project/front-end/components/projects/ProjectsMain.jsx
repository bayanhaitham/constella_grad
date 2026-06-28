"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  CheckCircle2,
  ChevronRight,
  Download,
  FileText,
  FileUp,
  Plus,
  RefreshCw,
  RotateCcw,
  Users,
  X,
} from "lucide-react";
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

const formatReportValue = (value, fallback = "N/A") => {
  if (value === null || value === undefined || value === "") return fallback;
  return value;
};

const formatPercent = (value) => {
  const parsed = Number.parseFloat(value);
  if (!Number.isFinite(parsed)) return "0%";
  const normalized = parsed <= 1 ? parsed * 100 : parsed;
  return `${Math.round(normalized)}%`;
};

const getReportKpiTone = ({ label = "", value, scoreValue, risk = false } = {}) => {
  const labelText = String(label).toLowerCase();
  const isRisk =
    risk || /\b(late|blocked|overdue|unresolved|risk|issue|delay|failed)\b/.test(labelText);
  const parsedScore =
    scoreValue !== undefined && scoreValue !== null && scoreValue !== ""
      ? Number.parseFloat(scoreValue)
      : Number.parseFloat(String(value ?? "").replace("%", ""));

  if (!Number.isFinite(parsedScore)) return "neutral";

  const normalizedScore = parsedScore <= 1 && !String(value ?? "").includes("%")
    ? parsedScore * 100
    : parsedScore;

  if (isRisk) return normalizedScore === 0 ? "good" : "bad";
  if (normalizedScore >= 85) return "good";
  if (normalizedScore >= 60) return "warn";
  return "bad";
};

const escapeHtml = (value) =>
  String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

const slugifyFilePart = (value) =>
  String(value || "project-report")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 80) || "project-report";

const buildReportDownloadHtml = (report) => {
  const overview = report?.project_overview || {};
  const metrics = report?.metrics || {};
  const timeline = report?.timeline || {};
  const taskBreakdown = report?.task_breakdown || {};
  const skills = report?.skill_match_analysis || {};
  const workload = report?.workload_distribution || {};
  const workStyle = report?.work_style_analysis || {};
  const alerts = report?.alerts_summary || {};
  const team = Array.isArray(report?.team_contribution) ? report.team_contribution : [];
  const recommendations = Array.isArray(report?.learning_recommendations)
    ? report.learning_recommendations
    : [];
  const lessons = Array.isArray(report?.lessons_learned) ? report.lessons_learned : [];
  const takeaways = Array.isArray(report?.stakeholder_takeaways)
    ? report.stakeholder_takeaways
    : [];
  const projectName = overview.project_name || "Project report";
  const workStyleProfiles = Array.isArray(workStyle.profiles) ? workStyle.profiles : [];

  const metricCard = (label, value, options = {}) => {
    const tone = getReportKpiTone({ label, value, ...options });
    return `
    <div class="metric">
      <span>${escapeHtml(label)}</span>
      <strong class="kpi-value kpi-${escapeHtml(tone)}">${escapeHtml(value)}</strong>
    </div>
  `;
  };
  const definitionRow = (label, value) => `
    <tr>
      <th>${escapeHtml(label)}</th>
      <td>${escapeHtml(value)}</td>
    </tr>
  `;
  const listItems = (items, emptyText = "No data available.") =>
    items.length
      ? items.map((item) => `<li title="${escapeHtml(item)}">${escapeHtml(item)}</li>`).join("")
      : `<li>${escapeHtml(emptyText)}</li>`;

  const teamRows = team.length
    ? team
        .map(
          (member) => `
            <tr>
              <td>${escapeHtml(member.employee_name || member.employee_id)}</td>
              <td>${escapeHtml(formatReportValue(member.assigned_tasks, 0))}</td>
              <td>${escapeHtml(formatReportValue(member.completed_tasks, 0))}</td>
              <td>${escapeHtml(formatReportValue(member.late_tasks, 0))}</td>
              <td>${escapeHtml(formatPercent(member.average_skill_match))}</td>
            </tr>
          `
        )
        .join("")
    : `<tr><td colspan="5">No team contribution data.</td></tr>`;

  const recommendationItems = recommendations.length
    ? recommendations
        .map(
          (item) => `
            <li>
              <strong>${escapeHtml(item.focus_skill || "Recommendation")}</strong>
              <span>${escapeHtml(item.employee_name || "Team")}</span>
              <p>${escapeHtml(item.recommended_action || item.reason || "")}</p>
            </li>
          `
        )
        .join("")
    : "<li>No recommendations available.</li>";

  const weakestTasks = Array.isArray(skills.weakest_matched_tasks)
    ? skills.weakest_matched_tasks
    : [];
  const weakestSkillRows = weakestTasks.length
    ? weakestTasks
        .map(
          (task) => `
            <tr>
              <td>${escapeHtml(task.task_name)}</td>
              <td>${escapeHtml(formatPercent(task.average_skill_match))}</td>
            </tr>
          `
        )
        .join("")
    : `<tr><td colspan="2">No saved skill match data.</td></tr>`;

  const workloadRows = Array.isArray(workload.estimated_hours_per_employee)
    ? workload.estimated_hours_per_employee
        .map(
          (member) => `
            <tr>
              <td>${escapeHtml(member.employee_name)}</td>
              <td>${escapeHtml(formatReportValue(member.estimated_hours, 0))}h</td>
            </tr>
          `
        )
        .join("")
    : "";
  const workStyleRows = workStyleProfiles.length
    ? workStyleProfiles
        .map((profile) => {
          const topDimensions = Array.isArray(profile.top_dimensions)
            ? profile.top_dimensions
                .map((item) => `${item.dimension}: ${item.label || `${item.score}%`}`)
                .join(", ")
            : "";
          return `
            <tr>
              <td>${escapeHtml(profile.employee_name || profile.employee_id)}</td>
              <td>${escapeHtml(profile.work_style_name || profile.work_style_type || "Profiled")}</td>
              <td>${escapeHtml(profile.summary || topDimensions || "No assessment summary available")}</td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="3">No work-style assessment data available.</td></tr>`;

  return `<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>${escapeHtml(projectName)} Report</title>
  <style>
    body { margin: 0; padding: 40px; font-family: Arial, sans-serif; color: #e2e8f0; background: #090b12; }
    main { max-width: 1040px; margin: 0 auto; background: #111420; border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 18px; padding: 36px; box-shadow: 0 24px 70px rgba(0, 0, 0, 0.38); }
    h1, h2, h3, p { margin-top: 0; }
    h1 { font-size: 32px; margin-bottom: 8px; letter-spacing: 0; color: #f8fafc; }
    h2 { font-size: 18px; margin: 30px 0 12px; padding-bottom: 8px; border-bottom: 1px solid rgba(148, 163, 184, 0.18); color: #f8fafc; }
    .muted { color: #94a3b8; }
    .summary { padding: 20px; border-radius: 14px; background: rgba(168, 85, 247, 0.09); border: 1px solid rgba(168, 85, 247, 0.22); border-left: 4px solid #a855f7; line-height: 1.7; }
    .metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 12px; margin: 22px 0; }
    .metric { padding: 16px; min-height: 84px; border-radius: 14px; border: 1px solid rgba(148, 163, 184, 0.18); background: rgba(255, 255, 255, 0.045); display: grid; align-content: space-between; }
    .metric span { display: block; font-size: 12px; color: #94a3b8; margin-bottom: 8px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; }
    .metric strong { font-size: 24px; line-height: 1; }
    .kpi-good { color: #16a34a; }
    .kpi-warn { color: #ca8a04; }
    .kpi-bad { color: #dc2626; }
    .kpi-neutral { color: #f8fafc; }
    table { width: 100%; border-collapse: collapse; margin-bottom: 18px; border: 1px solid rgba(148, 163, 184, 0.18); border-radius: 12px; overflow: hidden; }
    th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid rgba(148, 163, 184, 0.14); vertical-align: top; line-height: 1.5; }
    th { color: #94a3b8; background: rgba(15, 23, 42, 0.42); font-weight: 700; }
    ul { padding-left: 20px; line-height: 1.6; }
    .takeaways { list-style: none; padding-left: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }
    .takeaways li { min-height: 88px; padding: 14px; border: 1px solid rgba(148, 163, 184, 0.16); border-radius: 12px; background: rgba(15, 23, 42, 0.34); overflow: hidden; display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; }
    .recommendations li { margin-bottom: 12px; }
    .recommendations span { display: block; color: #94a3b8; font-size: 13px; margin: 3px 0; }
    .compatibility-panel { padding: 18px; border-radius: 14px; background: linear-gradient(135deg, rgba(14, 165, 233, 0.16), rgba(34, 197, 94, 0.09)); border: 1px solid rgba(56, 189, 248, 0.26); margin-bottom: 14px; }
    .compatibility-panel strong { display: block; font-size: 28px; margin-bottom: 6px; color: #f8fafc; }
    .compatibility-panel p { margin: 0 0 8px; line-height: 1.55; }
    .lessons { max-width: 820px; padding-left: 0; list-style-position: inside; text-align: center; }
    @media print { body { background: #090b12; padding: 0; } main { border: 0; border-radius: 0; } }
  </style>
</head>
<body>
  <main>
    <p class="muted">Project Report</p>
    <h1>${escapeHtml(projectName)}</h1>
    <p class="muted">Generated ${escapeHtml(formatDateLabel(report?.generated_at))} | ${escapeHtml(report?.ai_model || "No AI model recorded")} | ${escapeHtml(report?.ai_status || "unknown")}</p>

    <section class="summary">${escapeHtml(report?.ai_summary || "No summary available.")}</section>

    <h2>Stakeholder Takeaways</h2>
    <ul class="takeaways">${listItems(takeaways, "No stakeholder takeaways available.")}</ul>

    <section class="metrics">
      ${metricCard("Completion", formatPercent(metrics.completion_rate), { scoreValue: metrics.completion_rate })}
      ${metricCard("Tasks", `${formatReportValue(metrics.completed_tasks, 0)}/${formatReportValue(metrics.total_tasks, 0)}`, { scoreValue: metrics.completion_rate })}
      ${metricCard("Late", formatReportValue(metrics.late_tasks, 0), { risk: true })}
      ${metricCard("Skill match", formatPercent(metrics.average_skill_match), { scoreValue: metrics.average_skill_match })}
      ${metricCard("Load balance", formatPercent(metrics.load_balance_score), { scoreValue: metrics.load_balance_score })}
      ${metricCard("Team compatibility", formatPercent(metrics.team_compatibility), { scoreValue: metrics.team_compatibility })}
    </section>

    <h2>Project Overview</h2>
    <table>
      ${definitionRow("Manager", overview.manager_name || overview.manager_id || "N/A")}
      ${definitionRow("Status", overview.status || "N/A")}
      ${definitionRow("Start date", formatDateLabel(overview.start_date))}
      ${definitionRow("Deadline", formatDateLabel(overview.deadline))}
      ${definitionRow("Completed at", formatDateLabel(overview.completed_at))}
      ${definitionRow("Budget", formatReportValue(overview.budget))}
    </table>

    <h2>Timeline</h2>
    <table>
      ${definitionRow("Planned start", formatDateLabel(timeline.planned_start))}
      ${definitionRow("Planned end", formatDateLabel(timeline.planned_end))}
      ${definitionRow("Actual end", formatDateLabel(timeline.actual_end))}
      ${definitionRow("Delay", `${formatReportValue(timeline.delay_days, 0)} days`)}
      ${definitionRow("On-time tasks", formatReportValue(timeline.on_time_tasks, 0))}
    </table>

    <h2>Task Breakdown</h2>
    <table>
      ${definitionRow("Total tasks", formatReportValue(taskBreakdown.total_tasks, 0))}
      ${definitionRow("Completed tasks", formatReportValue(taskBreakdown.completed_tasks, 0))}
      ${definitionRow("Blocked tasks", formatReportValue(taskBreakdown.blocked_tasks, 0))}
      ${definitionRow("Review tasks", formatReportValue(taskBreakdown.review_tasks, 0))}
      ${definitionRow("Average progress", formatPercent(taskBreakdown.average_progress))}
    </table>

    <h2>Team Contribution</h2>
    <table>
      <thead><tr><th>Member</th><th>Tasks</th><th>Done</th><th>Late</th><th>Match</th></tr></thead>
      <tbody>${teamRows}</tbody>
    </table>

    <h2>Skill Match</h2>
    <table>
      <thead><tr><th>Weakest matched task</th><th>Match</th></tr></thead>
      <tbody>${weakestSkillRows}</tbody>
    </table>

    <h2>Workload</h2>
    <p class="muted">${escapeHtml(workload.load_balance_explanation || "No load balance explanation available.")}</p>
    <table>
      <thead><tr><th>Member</th><th>Estimated hours</th></tr></thead>
      <tbody>${workloadRows || `<tr><td colspan="2">No workload data.</td></tr>`}</tbody>
    </table>

    <h2>Work-Style Compatibility</h2>
    <div class="compatibility-panel">
      <strong>${escapeHtml(workStyle.interpretation || "Work-style fit")} — ${escapeHtml(formatPercent(workStyle.team_compatibility_score))}</strong>
      <p>${escapeHtml(workStyle.business_summary || "No work-style compatibility summary available.")}</p>
      <p class="muted">${escapeHtml(workStyle.management_note || "No PM action note available.")}</p>
    </div>
    <p class="muted">${escapeHtml(workStyle.method || "Work-style assessment data was not available for this report.")}</p>
    <table>
      ${definitionRow("Team-building signal", workStyle.team_builder_signal_label || "N/A")}
      ${definitionRow("Assessment coverage", formatPercent(workStyle.assessment_coverage))}
      ${definitionRow("PM interpretation", workStyle.interpretation || "N/A")}
      ${definitionRow("How to read this", workStyle.explanation || "N/A")}
    </table>
    <table>
      <thead><tr><th>Member</th><th>Work-style profile</th><th>Assessment output</th></tr></thead>
      <tbody>${workStyleRows}</tbody>
    </table>

    <h2>Alerts</h2>
    <table>
      ${definitionRow("Total alerts", formatReportValue(alerts.total_alerts, 0))}
      ${definitionRow("Unresolved alerts", formatReportValue(alerts.unresolved_alerts, 0))}
      ${definitionRow("Deadline risk alerts", formatReportValue(alerts.deadline_risk_alerts, 0))}
      ${definitionRow("Blocked task alerts", formatReportValue(alerts.blocked_task_alerts, 0))}
    </table>

    <h2>Recommendations</h2>
    <ul class="recommendations">${recommendationItems}</ul>

    <h2>Lessons Learned</h2>
    <ul class="lessons">${listItems(lessons, "No lessons available.")}</ul>
  </main>
</body>
</html>`;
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
  const estimatedHours = toNumber(task.estimated_hours, null);
  let duration = toNumber(task.duration_days, null);
  if (!Number.isFinite(duration)) {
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
    estimated_hours: Number.isFinite(estimatedHours)
      ? Math.max(0.5, estimatedHours)
      : Math.max(1, duration) * HOURS_PER_DAY,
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
  const isArchived = rawStatus === "archived";
  const isFinished = ["completed", "complete", "done", "closed"].includes(rawStatus);
  return {
    id: project.project_id,
    dbId: project.project_id,
    name: project.name,
    description: project.description || "",
    status: isArchived
      ? "Archived"
      : isFinished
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
    requestedTeamSize: toNumber(project?.requested_team_size, 0),
    totalTasks,
    completedTasks,
    teamSize: toNumber(project?.team_size, 0),
    lateTasks: toNumber(project?.late_tasks, 0),
    onTimeTasks: toNumber(project?.on_time_tasks, Math.max(0, totalTasks - toNumber(project?.late_tasks, 0))),
    durationDays: project?.days_from_start_to_completion ?? null,
    isArchived,
    isFinished,
    hasTasks: derivedHasTasks,
    hasTeam: derivedHasTeam,
    team: project?.team || null,
    analysis: {
      project_name: project.name,
      requested_team_size: toNumber(project?.requested_team_size, 0) || undefined,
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
  const [archiveProjectId, setArchiveProjectId] = useState(null);
  const [isArchivingProject, setIsArchivingProject] = useState(false);
  const [reopeningProjectId, setReopeningProjectId] = useState(null);
  const [restoringProjectId, setRestoringProjectId] = useState(null);
  const [showCompletedProjects, setShowCompletedProjects] = useState(true);
  const [showArchivedProjects, setShowArchivedProjects] = useState(true);
  const [archivedProjects, setArchivedProjects] = useState([]);
  const [isArchivedLoading, setIsArchivedLoading] = useState(false);
  const [dismissedArchivePromptId, setDismissedArchivePromptId] = useState(null);
  const [activeReportProjectId, setActiveReportProjectId] = useState(null);
  const [projectReport, setProjectReport] = useState(null);
  const [isReportLoading, setIsReportLoading] = useState(false);
  const [isReportGenerating, setIsReportGenerating] = useState(false);
  const [reportError, setReportError] = useState("");

  const progressDots = useMemo(() => Array.from({ length: 10 }), []);
  const loadingIntervalRef = useRef(null);
  const loadingTimeoutRef = useRef(null);
  const handledQueryRef = useRef("");
  const isManager = canManageProjects(user);

  const loadArchivedProjects = useCallback(async () => {
    if (!isManager) {
      setArchivedProjects([]);
      return;
    }
    setIsArchivedLoading(true);
    try {
      const data = await apiClient("/projects/archived", { method: "GET" });
      const items = Array.isArray(data?.projects) ? data.projects : [];
      setArchivedProjects(items.map(mapDbProjectToCard));
    } catch (err) {
      setActionError(err?.message || "Unable to load archived projects.");
    } finally {
      setIsArchivedLoading(false);
    }
  }, [isManager]);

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

  useEffect(() => {
    if (!user || !isManager) return;
    loadArchivedProjects();
  }, [isManager, loadArchivedProjects, user]);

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
    const requestedTeamSize = toNumber(payload?.requested_team_size, 3) || 3;

    setProjects((prev) => [
      {
        id: projectId,
        name: projectName,
        description: projectDescription,
        status: "In Review",
        progress: 12,
        accent: "purple",
        due: "New",
        requestedTeamSize,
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
  const archiveProject = projects.find((project) => project.id === archiveProjectId);
  const allProjectCards = useMemo(
    () => [...projects, ...archivedProjects],
    [archivedProjects, projects]
  );
  const reportProject = allProjectCards.find((project) => project.id === activeReportProjectId);
  const activeProjects = projects.filter((project) => !project.isFinished && !project.isArchived);
  const completedProjects = projects.filter((project) => project.isFinished && !project.isArchived);
  const queryProjectId = searchParams?.get("projectId") || "";
  const queryTaskId = searchParams?.get("taskId") || "";
  const queryPanel = searchParams?.get("panel") || "";
  const queryCloseProject = searchParams?.get("closeProject") || "";
  const queryReportProject = searchParams?.get("reportProject") || "";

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

  const fetchLatestReport = async (target) => {
    const data = await apiClient(`/projects/${target.dbId}/report`, {
      method: "GET",
    });
    return data?.report || null;
  };

  const generateProjectReport = async (target) => {
    const data = await apiClient(`/projects/${target.dbId}/report`, {
      method: "POST",
    });
    return data?.report || null;
  };

  const handleOpenReport = async (projectId) => {
    const target = allProjectCards.find((project) => project.id === projectId);
    if (!target?.dbId) {
      setActionError("Save the project before generating a report.");
      return;
    }

    setActiveReportProjectId(projectId);
    setProjectReport(null);
    setReportError("");
    setIsReportLoading(true);
    try {
      const report = await fetchLatestReport(target);
      setProjectReport(report);
    } catch (err) {
      if (!isManager) {
        setReportError(err?.message || "Unable to load report.");
        return;
      }
      try {
        setIsReportGenerating(true);
        const report = await generateProjectReport(target);
        setProjectReport(report);
      } catch (generateError) {
        setReportError(generateError?.message || "Unable to generate report.");
      } finally {
        setIsReportGenerating(false);
      }
    } finally {
      setIsReportLoading(false);
    }
  };

  const handleRegenerateReport = async () => {
    if (!isManager || !reportProject?.dbId) {
      blockManagerAction();
      return;
    }
    setReportError("");
    setIsReportGenerating(true);
    try {
      const report = await generateProjectReport(reportProject);
      setProjectReport(report);
    } catch (err) {
      setReportError(err?.message || "Unable to regenerate report.");
    } finally {
      setIsReportGenerating(false);
    }
  };

  const handleDownloadReport = () => {
    if (!projectReport) return;
    const projectName =
      projectReport?.project_overview?.project_name || reportProject?.name || "project-report";
    const generatedDate = formatDateLabel(projectReport.generated_at);
    const filename = `${slugifyFilePart(projectName)}-${generatedDate}-report.html`;
    const html = buildReportDownloadHtml(projectReport);
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  const closeReportModal = () => {
    setActiveReportProjectId(null);
    setProjectReport(null);
    setReportError("");
    setIsReportLoading(false);
    setIsReportGenerating(false);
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

  useEffect(() => {
    if (isLoading || !queryReportProject) return;
    const target = allProjectCards.find(
      (project) =>
        String(project.dbId || project.id) === String(queryReportProject) ||
        String(project.id) === String(queryReportProject)
    );
    if (!target) return;
    const queryKey = `report:${queryReportProject}`;
    if (handledQueryRef.current === queryKey) return;
    handledQueryRef.current = queryKey;
    handleOpenReport(target.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allProjectCards, isLoading, queryReportProject]);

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
      requested_team_size:
        toNumber(target.requestedTeamSize, 0) ||
        toNumber(target.analysis?.requested_team_size, 0) ||
        null,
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
                requestedTeamSize:
                  toNumber(saved?.requested_team_size, 0) ||
                  toNumber(project.requestedTeamSize, 0),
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
      if (data?.report) {
        setActiveReportProjectId(closeProject.id);
        setProjectReport(data.report);
        setReportError("");
        setDismissedArchivePromptId(null);
      }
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

  const handleArchiveProject = async (projectId = archiveProject?.id) => {
    const target = allProjectCards.find((project) => project.id === projectId);
    if (!isManager || !target?.dbId) {
      blockManagerAction();
      return;
    }
    setIsArchivingProject(true);
    setActionError("");
    try {
      await apiClient(`/projects/${target.dbId}/archive`, { method: "PUT" });
      setProjects((prev) => prev.filter((project) => project.id !== target.id));
      setArchiveProjectId(null);
      setDismissedArchivePromptId(target.id);
      await loadArchivedProjects();
    } catch (err) {
      setActionError(err?.message || "Unable to archive project.");
    } finally {
      setIsArchivingProject(false);
    }
  };

  const handleRestoreProject = async (projectId) => {
    if (!isManager) {
      blockManagerAction();
      return;
    }
    const target = archivedProjects.find((project) => project.id === projectId);
    if (!target?.dbId) return;
    setRestoringProjectId(projectId);
    setActionError("");
    try {
      await apiClient(`/projects/${target.dbId}/unarchive`, { method: "PUT" });
      const restored = await apiClient(`/projects/${target.dbId}`, { method: "GET" });
      setArchivedProjects((prev) => prev.filter((project) => project.id !== projectId));
      if (restored?.project_id) {
        const restoredCard = mapDbProjectToCard(restored);
        setProjects((prev) => [
          restoredCard,
          ...prev.filter((project) => project.id !== restoredCard.id),
        ]);
      }
    } catch (err) {
      setActionError(err?.message || "Unable to restore project.");
    } finally {
      setRestoringProjectId(null);
    }
  };

  const reportMetrics = projectReport?.metrics || {};
  const reportOverview = projectReport?.project_overview || {};
  const reportTimeline = projectReport?.timeline || {};
  const reportTasks = projectReport?.task_breakdown || {};
  const reportSkills = projectReport?.skill_match_analysis || {};
  const reportWorkload = projectReport?.workload_distribution || {};
  const reportWorkStyle = projectReport?.work_style_analysis || {};
  const reportAlerts = projectReport?.alerts_summary || {};
  const reportTeam = Array.isArray(projectReport?.team_contribution)
    ? projectReport.team_contribution
    : [];
  const reportRecommendations = Array.isArray(projectReport?.learning_recommendations)
    ? projectReport.learning_recommendations
    : [];
  const reportLessons = Array.isArray(projectReport?.lessons_learned)
    ? projectReport.lessons_learned
    : [];
  const reportTakeaways = Array.isArray(projectReport?.stakeholder_takeaways)
    ? projectReport.stakeholder_takeaways
    : [];
  const reportWorkStyleProfiles = Array.isArray(reportWorkStyle.profiles)
    ? reportWorkStyle.profiles
    : [];
  const reportKpiCards = [
    {
      label: "Completion",
      value: formatPercent(reportMetrics.completion_rate),
      tone: getReportKpiTone({
        label: "Completion",
        value: formatPercent(reportMetrics.completion_rate),
        scoreValue: reportMetrics.completion_rate,
      }),
    },
    {
      label: "Tasks",
      value: `${formatReportValue(reportMetrics.completed_tasks, 0)}/${formatReportValue(
        reportMetrics.total_tasks,
        0
      )}`,
      tone: getReportKpiTone({
        label: "Tasks",
        scoreValue: reportMetrics.completion_rate,
      }),
    },
    {
      label: "Late",
      value: formatReportValue(reportMetrics.late_tasks, 0),
      tone: getReportKpiTone({
        label: "Late",
        value: reportMetrics.late_tasks,
        risk: true,
      }),
    },
    {
      label: "Skill match",
      value: formatPercent(reportMetrics.average_skill_match),
      tone: getReportKpiTone({
        label: "Skill match",
        scoreValue: reportMetrics.average_skill_match,
      }),
    },
    {
      label: "Load balance",
      value: formatPercent(reportMetrics.load_balance_score),
      tone: getReportKpiTone({
        label: "Load balance",
        scoreValue: reportMetrics.load_balance_score,
      }),
    },
    {
      label: "Compatibility",
      value: formatPercent(reportMetrics.team_compatibility),
      tone: getReportKpiTone({
        label: "Compatibility",
        scoreValue: reportMetrics.team_compatibility,
      }),
    },
  ];
  const compatibilityLabel = reportWorkStyle.interpretation || "Work-style fit";
  const compatibilityPercent = formatPercent(reportWorkStyle.team_compatibility_score);
  const showReportArchivePrompt =
    isManager &&
    Boolean(projectReport) &&
    Boolean(reportProject?.isFinished) &&
    !reportProject?.isArchived &&
    dismissedArchivePromptId !== reportProject?.id;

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
                        className="ws-btn ws-btn-ghost ws-project-action-btn"
                        onClick={(event) => {
                          event.stopPropagation();
                          setArchiveProjectId(project.id);
                        }}
                        onKeyDown={(event) => event.stopPropagation()}
                        title="Archive project"
                      >
                        <Archive size={16} />
                        Archive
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
                      {isManager ? (
                        <button
                          type="button"
                          className="ws-btn ws-btn-ghost ws-project-action-btn"
                          onClick={() => handleOpenReport(project.id)}
                        >
                          <FileText size={16} />
                          Report
                        </button>
                      ) : null}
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
                          className="ws-btn ws-btn-ghost ws-project-action-btn"
                          onClick={() => setArchiveProjectId(project.id)}
                        >
                          <Archive size={16} />
                          Archive
                        </button>
                      ) : null}
                    </div>
                  </article>
                ))}
              </div>
            ) : null}
          </section>
        ) : null}

        {isManager ? (
          <section className="ws-panel ws-archived-projects">
            <div className="ws-panel-head">
              <div>
                <h2>Archived Projects</h2>
                <p>Historical projects are hidden from active dashboards but kept for reports and analytics.</p>
              </div>
              <button
                type="button"
                className="ws-btn ws-btn-ghost"
                onClick={() => setShowArchivedProjects((value) => !value)}
              >
                {showArchivedProjects ? "Hide" : "Show"} archived
              </button>
            </div>
            {showArchivedProjects ? (
              isArchivedLoading ? (
                <div className="ws-empty">Loading archived projects...</div>
              ) : archivedProjects.length ? (
                <div className="ws-card-grid">
                  {archivedProjects.map((project) => (
                    <article
                      key={`archived-${project.id}`}
                      className="ws-project-card ws-project-card-completed"
                    >
                      <div className="ws-card-head">
                        <span className="ws-pill ws-pill-completed">
                          <Archive size={14} />
                          Archived
                        </span>
                        <span className="ws-date">
                          {formatDateLabel(project.endDate || project.closedAt || project.completedAt)}
                        </span>
                      </div>
                      <h3>{project.name}</h3>
                      <p className="ws-completed-meta">
                        {project.completedTasks} of {project.totalTasks} tasks completed
                      </p>
                      <div className="ws-progress">
                        <div className="ws-dots">
                          {progressDots.map((_, idx) => (
                            <span
                              key={`${project.id}-archived-${idx}`}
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
                        <button
                          type="button"
                          className="ws-btn ws-btn-ghost ws-project-action-btn"
                          onClick={() => handleOpenReport(project.id)}
                        >
                          <FileText size={16} />
                          View Report
                        </button>
                        <button
                          type="button"
                          className="ws-btn ws-btn-ghost ws-project-action-btn"
                          onClick={() => handleRestoreProject(project.id)}
                          disabled={restoringProjectId === project.id}
                        >
                          <RotateCcw size={16} />
                          {restoringProjectId === project.id ? "Restoring..." : "Restore"}
                        </button>
                      </div>
                    </article>
                  ))}
                </div>
              ) : (
                <div className="ws-empty">No archived projects yet.</div>
              )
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
      {archiveProject ? (
        <div className="ws-modal-backdrop is-open" role="presentation">
          <section
            className="ws-close-project-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="archive-project-title"
          >
            <div className="ws-panel-head">
              <div>
                <p className="ws-kicker">Archive Project</p>
                <h2 id="archive-project-title">Archive {archiveProject.name}?</h2>
                <p>
                  This will remove the project from your active dashboard.
                  Historical data will be preserved in the Data Warehouse for
                  reports and analytics.
                </p>
              </div>
            </div>
            <div className="ws-close-actions">
              <button
                type="button"
                className="ws-btn ws-btn-ghost"
                onClick={() => setArchiveProjectId(null)}
                disabled={isArchivingProject}
              >
                Cancel
              </button>
              <button
                type="button"
                className="ws-btn ws-btn-primary"
                onClick={() => handleArchiveProject(archiveProject.id)}
                disabled={isArchivingProject}
              >
                <Archive size={16} />
                {isArchivingProject ? "Archiving..." : "Archive Project"}
              </button>
            </div>
          </section>
        </div>
      ) : null}
      {activeReportProjectId ? (
        <div className="ws-modal-backdrop is-open" role="presentation">
          <section
            className="ws-report-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="project-report-title"
          >
            <header className="ws-report-header">
              <div className="ws-report-title-block">
                <p className="ws-kicker">Project Report</p>
                <h2 id="project-report-title">
                  {reportOverview.project_name || reportProject?.name || "Project report"}
                </h2>
                <p>
                  {projectReport?.generated_at
                    ? `Generated ${formatDateLabel(projectReport.generated_at)}`
                    : "Generating report"}
                </p>
              </div>
              <div className="ws-report-header-actions">
                <button
                  type="button"
                  className="ws-btn ws-btn-ghost"
                  onClick={handleDownloadReport}
                  disabled={!projectReport || isReportGenerating || isReportLoading}
                >
                  <Download size={16} />
                  Download
                </button>
                {isManager ? (
                  <button
                    type="button"
                    className="ws-btn ws-btn-ghost"
                    onClick={handleRegenerateReport}
                    disabled={isReportGenerating || isReportLoading}
                  >
                    <RefreshCw size={16} />
                    {isReportGenerating ? "Generating..." : "Regenerate"}
                  </button>
                ) : null}
                <button
                  type="button"
                  className="ws-report-close"
                  onClick={closeReportModal}
                  aria-label="Close report"
                >
                  <X size={18} />
                </button>
              </div>
            </header>

            {isReportLoading || isReportGenerating ? (
              <div className="ws-report-loading" role="status" aria-live="polite">
                <RefreshCw size={18} />
                <span>{isReportGenerating ? "Generating report..." : "Loading report..."}</span>
              </div>
            ) : null}
            {reportError ? <p className="ws-error">{reportError}</p> : null}

            {projectReport ? (
              <div className="ws-report-body">
                {showReportArchivePrompt ? (
                  <section className="ws-report-archive-prompt">
                    <div>
                      <strong>This project is complete.</strong>
                      <p>Would you like to archive it from your active dashboard?</p>
                    </div>
                    <div className="ws-report-archive-actions">
                      <button
                        type="button"
                        className="ws-btn ws-btn-ghost"
                        onClick={() => setDismissedArchivePromptId(reportProject.id)}
                        disabled={isArchivingProject}
                      >
                        Not now
                      </button>
                      <button
                        type="button"
                        className="ws-btn ws-btn-primary"
                        onClick={() => handleArchiveProject(reportProject.id)}
                        disabled={isArchivingProject}
                      >
                        <Archive size={16} />
                        {isArchivingProject ? "Archiving..." : "Archive"}
                      </button>
                    </div>
                  </section>
                ) : null}
                <section className="ws-report-summary">
                  <span>Executive Summary</span>
                  <p>{projectReport.ai_summary || "No summary available."}</p>
                </section>

                <section className="ws-report-metrics" aria-label="Report metrics">
                  {reportKpiCards.map((card) => (
                    <div key={card.label} className={`ws-report-kpi-card is-${card.tone}`}>
                      <span>{card.label}</span>
                      <strong className={`ws-report-kpi-value is-${card.tone}`}>{card.value}</strong>
                    </div>
                  ))}
                </section>

                {reportTakeaways.length ? (
                  <section className="ws-report-section ws-report-section-wide">
                    <h3>Stakeholder Takeaways</h3>
                    <ul className="ws-report-takeaways">
                      {reportTakeaways.map((item, index) => (
                        <li key={`takeaway-${index}`} title={String(item)}>
                          {item}
                        </li>
                      ))}
                    </ul>
                  </section>
                ) : null}

                <div className="ws-report-grid">
                  <section className="ws-report-section">
                    <h3>Timeline</h3>
                    <dl className="ws-report-definition-grid">
                      <div>
                        <dt>Planned start</dt>
                        <dd>{formatDateLabel(reportTimeline.planned_start)}</dd>
                      </div>
                      <div>
                        <dt>Planned end</dt>
                        <dd>{formatDateLabel(reportTimeline.planned_end)}</dd>
                      </div>
                      <div>
                        <dt>Actual end</dt>
                        <dd>{formatDateLabel(reportTimeline.actual_end)}</dd>
                      </div>
                      <div>
                        <dt>Delay</dt>
                        <dd>{formatReportValue(reportTimeline.delay_days, 0)} days</dd>
                      </div>
                    </dl>
                  </section>

                  <section className="ws-report-section">
                    <h3>Task Breakdown</h3>
                    <dl className="ws-report-definition-grid">
                      <div>
                        <dt>Blocked</dt>
                        <dd>{formatReportValue(reportTasks.blocked_tasks, 0)}</dd>
                      </div>
                      <div>
                        <dt>Review</dt>
                        <dd>{formatReportValue(reportTasks.review_tasks, 0)}</dd>
                      </div>
                      <div>
                        <dt>Average progress</dt>
                        <dd>{formatPercent(reportTasks.average_progress)}</dd>
                      </div>
                      <div>
                        <dt>On time</dt>
                        <dd>{formatReportValue(reportTimeline.on_time_tasks, 0)}</dd>
                      </div>
                    </dl>
                  </section>

                  <section className="ws-report-section">
                    <h3>Skill Match</h3>
                    <div className="ws-report-list">
                      {(reportSkills.weakest_matched_tasks || []).slice(0, 4).map((task) => (
                        <div key={`weak-${task.task_id}`} className="ws-report-list-row">
                          <span>{task.task_name}</span>
                          <strong>{formatPercent(task.average_skill_match)}</strong>
                        </div>
                      ))}
                      {!(reportSkills.weakest_matched_tasks || []).length ? (
                        <p className="ws-report-muted">No saved skill match data.</p>
                      ) : null}
                    </div>
                  </section>

                  <section className="ws-report-section">
                    <h3>Alerts</h3>
                    <dl className="ws-report-definition-grid">
                      <div>
                        <dt>Total</dt>
                        <dd>{formatReportValue(reportAlerts.total_alerts, 0)}</dd>
                      </div>
                      <div>
                        <dt>Unresolved</dt>
                        <dd>{formatReportValue(reportAlerts.unresolved_alerts, 0)}</dd>
                      </div>
                      <div>
                        <dt>Deadline risk</dt>
                        <dd>{formatReportValue(reportAlerts.deadline_risk_alerts, 0)}</dd>
                      </div>
                      <div>
                        <dt>Blocked</dt>
                        <dd>{formatReportValue(reportAlerts.blocked_task_alerts, 0)}</dd>
                      </div>
                    </dl>
                  </section>
                </div>

                <section className="ws-report-section ws-report-section-wide">
                  <h3>Team Contribution</h3>
                  <div className="ws-report-table">
                    <div className="ws-report-table-head">
                      <span>Member</span>
                      <span>Tasks</span>
                      <span>Done</span>
                      <span>Late</span>
                      <span>Match</span>
                    </div>
                    {reportTeam.slice(0, 8).map((member) => (
                      <div key={member.employee_id} className="ws-report-table-row">
                        <span>{member.employee_name || member.employee_id}</span>
                        <span>{formatReportValue(member.assigned_tasks, 0)}</span>
                        <span>{formatReportValue(member.completed_tasks, 0)}</span>
                        <span>{formatReportValue(member.late_tasks, 0)}</span>
                        <span>{formatPercent(member.average_skill_match)}</span>
                      </div>
                    ))}
                    {!reportTeam.length ? (
                      <p className="ws-report-muted">No team contribution data.</p>
                    ) : null}
                  </div>
                </section>

                <div className="ws-report-grid ws-report-grid-insights">
                  <section className="ws-report-section">
                    <h3>Workload</h3>
                    {reportWorkload.load_balance_explanation ? (
                      <p className="ws-report-muted">{reportWorkload.load_balance_explanation}</p>
                    ) : null}
                    <div className="ws-report-list">
                      {(reportWorkload.estimated_hours_per_employee || []).slice(0, 6).map((member) => (
                        <div key={`hours-${member.employee_id}`} className="ws-report-list-row">
                          <span>{member.employee_name}</span>
                          <strong>{formatReportValue(member.estimated_hours, 0)}h</strong>
                        </div>
                      ))}
                      {!(reportWorkload.estimated_hours_per_employee || []).length ? (
                        <p className="ws-report-muted">No workload data.</p>
                      ) : null}
                    </div>
                  </section>

                  <section className="ws-report-section">
                    <h3>Work-Style Compatibility</h3>
                    <div className="ws-report-compatibility-card">
                      <strong>
                        {compatibilityLabel} — {compatibilityPercent}
                      </strong>
                      <p>
                        {reportWorkStyle.business_summary ||
                          "No work-style compatibility summary is available."}
                      </p>
                    </div>
                    <dl className="ws-report-definition-grid">
                      <div>
                        <dt>Team-building signal</dt>
                        <dd>{reportWorkStyle.team_builder_signal_label || "N/A"}</dd>
                      </div>
                      <div>
                        <dt>Assessment coverage</dt>
                        <dd>{formatPercent(reportWorkStyle.assessment_coverage)}</dd>
                      </div>
                    </dl>
                    <p className="ws-report-muted">
                      {reportWorkStyle.management_note ||
                        reportWorkStyle.explanation ||
                        "No work-style assessment data available."}
                    </p>
                    <div className="ws-report-list">
                      {reportWorkStyleProfiles.slice(0, 5).map((profile) => (
                        <div
                          key={`work-style-${profile.employee_id}`}
                          className="ws-report-list-row ws-report-profile-row"
                        >
                          <span className="ws-report-profile-main">
                            <strong className="ws-report-profile-name" title={profile.employee_name || profile.employee_id}>
                              {profile.employee_name || profile.employee_id}
                            </strong>
                            <small>
                              {profile.summary ||
                                (profile.assessment_highlights || []).join(", ") ||
                                "Assessment completed"}
                            </small>
                          </span>
                          <strong className="ws-report-profile-badge">
                            {profile.work_style_name || profile.work_style_type || "Profiled"}
                          </strong>
                        </div>
                      ))}
                      {!reportWorkStyleProfiles.length ? (
                        <p className="ws-report-muted">No completed work-style assessments were available.</p>
                      ) : null}
                    </div>
                  </section>

                  <section className="ws-report-section">
                    <h3>Recommendations</h3>
                    <div className="ws-report-recommendations">
                      {reportRecommendations.slice(0, 5).map((item, index) => (
                        <article key={`${item.focus_skill || "rec"}-${index}`}>
                          <strong>{item.focus_skill || "Recommendation"}</strong>
                          <span>{item.employee_name || "Team"}</span>
                          <p>{item.recommended_action || item.reason}</p>
                        </article>
                      ))}
                      {!reportRecommendations.length ? (
                        <p className="ws-report-muted">No recommendations available.</p>
                      ) : null}
                    </div>
                  </section>
                </div>

                <section className="ws-report-section ws-report-section-wide ws-report-lessons-section">
                  <h3>Lessons Learned</h3>
                  <ul className="ws-report-lessons">
                    {reportLessons.map((lesson, index) => (
                      <li key={`${lesson}-${index}`}>{lesson}</li>
                    ))}
                    {!reportLessons.length ? (
                      <li>No lessons available.</li>
                    ) : null}
                  </ul>
                </section>
              </div>
            ) : !isReportLoading && !isReportGenerating ? (
              <div className="ws-report-empty">
                <FileText size={22} />
                <span>No report available.</span>
              </div>
            ) : null}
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
