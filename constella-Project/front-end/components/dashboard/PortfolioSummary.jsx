import { safeNumber } from "./dashboard-utils";

export default function PortfolioSummary({ kpis }) {
  const rows = [
    {
      label: "Active",
      detail: "Projects",
      value: safeNumber(kpis?.active_projects),
      tone: "info",
    },
    {
      label: "At risk",
      detail: "Need attention",
      value: safeNumber(kpis?.projects_at_risk),
      tone: safeNumber(kpis?.projects_at_risk) > 0 ? "warning" : "success",
    },
    {
      label: "Overdue",
      detail: "Tasks",
      value: safeNumber(kpis?.overdue_tasks),
      tone: safeNumber(kpis?.overdue_tasks) > 0 ? "danger" : "success",
    },
    {
      label: "Alerts",
      detail: "Open",
      value: safeNumber(kpis?.open_alerts),
      tone: safeNumber(kpis?.open_alerts) > 0 ? "warning" : "success",
    },
    {
      label: "Capacity",
      detail: "Overloaded",
      value: safeNumber(kpis?.team_workload),
      tone: safeNumber(kpis?.team_workload) > 0 ? "danger" : "success",
    },
  ];

  return (
    <section className="co-panel co-summary-panel" aria-labelledby="portfolio-title">
      <div className="co-section-heading">
        <h2 id="portfolio-title">Portfolio Summary</h2>
        <p>One-screen health check across active delivery.</p>
      </div>
      <div className="co-summary-list grid grid-cols-2 gap-2" role="list">
        {rows.map((row) => (
          <article
            key={row.label}
            className={`co-summary-tile co-summary-tile-${row.tone} grid min-h-[74px] content-center gap-1 rounded-2xl border border-white/10 bg-white/[0.04] p-3`}
            role="listitem"
          >
            <span className="co-summary-label text-xs font-extrabold uppercase tracking-wide text-white/60">
              {row.label}
            </span>
            <strong className="co-summary-value text-2xl font-black leading-none">
              {row.value}
            </strong>
            <span className="co-summary-detail text-xs font-bold text-white/45">
              {row.detail}
            </span>
          </article>
        ))}
      </div>
    </section>
  );
}
