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
  const closeHref = project?.project_id
    ? `${projectHref}${projectHref.includes("?") ? "&" : "?"}closeProject=1`
    : "/projects";

  return (
    <article className="co-project-card">
      <div className="co-card-head">
        <h3>{project?.name || "Untitled project"}</h3>
        <span className={`co-badge co-badge-${healthTone(health)}`}>{health}</span>
      </div>
      <p className="co-project-count">
        {completed} of {total} tasks completed
      </p>
      <div className="co-progress-row" aria-label={`${progress}% complete`}>
        <div className="co-progress">
          <span style={{ width: `${progress}%` }} />
        </div>
        <strong>{progress}%</strong>
      </div>
      <div className="co-project-details">
        <span>Deadline: {formatDate(project?.deadline)}</span>
        <span>Team: {teamSize} {teamSize === 1 ? "member" : "members"}</span>
      </div>
      {progress >= 100 && total > 0 ? (
        <div className="co-completion-banner">
          <span>All tasks complete. Ready to close this project?</span>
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
