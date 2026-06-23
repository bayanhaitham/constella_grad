import Link from "next/link";
import ActiveProjectCard from "./ActiveProjectCard";
import DashboardEmptyState from "./DashboardEmptyState";

export default function ActiveProjects({
  projects,
  title = "Active Projects",
  description = "Delivery health across current work.",
  emptyTitle = "No active projects.",
  headingId = "active-projects-title",
}) {
  const visibleProjects = Array.isArray(projects) ? projects.slice(0, 3) : [];

  return (
    <section className="co-section" aria-labelledby={headingId}>
      <div className="co-section-heading co-section-heading-row">
        <div>
          <h2 id={headingId}>{title}</h2>
          <p>{description}</p>
        </div>
        <Link href="/projects" className="co-link">
          View all projects
        </Link>
      </div>
      {visibleProjects.length ? (
        <div className="co-project-grid">
          {visibleProjects.map((project) => (
            <ActiveProjectCard key={project.project_id || project.name} project={project} />
          ))}
        </div>
      ) : (
        <div className="co-panel">
          <DashboardEmptyState title={emptyTitle}>
            Create a project to begin planning work.
          </DashboardEmptyState>
        </div>
      )}
    </section>
  );
}
