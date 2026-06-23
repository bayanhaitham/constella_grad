import { safeNumber } from "./dashboard-utils";

export default function PortfolioSummary({ kpis }) {
  const rows = [
    ["Active projects", safeNumber(kpis?.active_projects)],
    ["At risk", safeNumber(kpis?.projects_at_risk)],
    ["Overdue tasks", safeNumber(kpis?.overdue_tasks)],
    ["Open alerts", safeNumber(kpis?.open_alerts)],
    ["Overloaded team members", safeNumber(kpis?.team_workload)],
  ];

  return (
    <section className="co-panel co-summary-panel" aria-labelledby="portfolio-title">
      <div className="co-section-heading">
        <h2 id="portfolio-title">Portfolio Summary</h2>
      </div>
      <dl className="co-summary-list">
        {rows.map(([label, value]) => (
          <div key={label} className="co-summary-row">
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
