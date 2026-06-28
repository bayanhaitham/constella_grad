import Link from "next/link";
import {
  buildProjectHref,
  clampPercent,
  formatDate,
  healthTone,
  safeNumber,
} from "./dashboard-utils";

export default function ActiveProjectCard({ project }) {
  const progress = clampPercent(project?.progress);
  const completed = safeNumber(project?.completed_tasks);
  const total = safeNumber(project?.total_tasks);
  const teamSize = safeNumber(project?.team_size);
  const health = project?.status || "On Track";
  const projectHref = buildProjectHref(project?.project_id);
  const isComplete = progress >= 100 && total > 0;
  const closeHref = project?.project_id
    ? `${projectHref}${projectHref.includes("?") ? "&" : "?"}closeProject=1`
    : "/projects";

  return (
    <article className={`co-project-card ${isComplete ? "co-project-card-complete" : ""}`}>
      <div className="co-card-head">
        <h3>{project?.name || "Untitled project"}</h3>
        <span className={`co-badge co-badge-${healthTone(health)}`}>{health}</span>
      </div>
      <div className="co-project-stats flex flex-wrap items-center gap-2" aria-label="Project delivery stats">
        <span className="co-project-stat inline-flex items-baseline gap-1 rounded-full bg-white/[0.05] px-2 py-1 text-xs font-bold text-white/55">
          <strong>{completed}/{total}</strong> tasks
        </span>
        <span className="co-project-stat inline-flex items-baseline gap-1 rounded-full bg-white/[0.05] px-2 py-1 text-xs font-bold text-white/55">
          <strong>{teamSize}</strong> {teamSize === 1 ? "member" : "members"}
        </span>
        <span className="co-project-stat inline-flex items-baseline gap-1 rounded-full bg-white/[0.05] px-2 py-1 text-xs font-bold text-white/55">
          <strong>{formatDate(project?.deadline)}</strong> deadline
        </span>
      </div>
      <div className="co-progress-row" aria-label={`${progress}% complete`}>
        <div className="co-progress">
          <span style={{ width: `${progress}%` }} />
        </div>
        <strong>{progress}%</strong>
      </div>
      {isComplete ? (
        <div className="co-completion-banner">
          <span>Ready to close.</span>
          <Link
            href={closeHref}
            className="co-btn co-btn-primary"
          >
            Close Project
          </Link>
        </div>
      ) : null}
      <Link href={projectHref} className="co-btn co-btn-secondary">
        Open Project
      </Link>
    </article>
  );
}
