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
  const allProjects = Array.isArray(projects) ? projects : [];
  const visibleProjects = allProjects.slice(0, 4);

  return (
    <section className="co-section" aria-labelledby={headingId}>
      <div className="co-section-heading co-section-heading-row">
        <div>
          <h2 id={headingId}>{title}</h2>
          <p>
            {description}
            {allProjects.length > visibleProjects.length
              ? ` Showing ${visibleProjects.length} of ${allProjects.length}.`
              : ""}
          </p>
        </div>
        <Link href="/projects" className="co-link">
          View all projects
        </Link>
      </div>
      {visibleProjects.length ? (
        <div className="co-project-grid co-project-grid-compact grid grid-cols-1 gap-3 xl:grid-cols-4 lg:grid-cols-2">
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
