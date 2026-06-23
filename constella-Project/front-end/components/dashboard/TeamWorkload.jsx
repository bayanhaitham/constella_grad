import DashboardEmptyState from "./DashboardEmptyState";
import { formatDate, safeNumber } from "./dashboard-utils";

const STATUS_TONE = {
  Healthy: "healthy",
  "At Capacity": "capacity",
  Overloaded: "overloaded",
};

export default function TeamWorkload({ members }) {
  const team = Array.isArray(members) ? members : [];

  return (
    <section className="co-panel" aria-labelledby="team-workload-title">
      <div className="co-section-heading">
        <h2 id="team-workload-title">Team Workload</h2>
        <p>Required daily hours based on remaining effort and working days to each deadline.</p>
      </div>
      {team.length ? (
        <div className="co-workload-list">
          {team.map((member) => {
            const status = member?.workload_status || "Healthy";
            const tone = STATUS_TONE[status] || "healthy";
            const tasks = Array.isArray(member?.workload_tasks)
              ? member.workload_tasks
              : [];
            return (
              <details
                className="co-workload-card"
                key={member.employee_id || member.name}
              >
                <summary className="co-workload-row">
                  <span
                    className={`co-workload-dot co-workload-dot-${tone}`}
                    aria-label={status}
                    title={status}
                  />
                  <div className="co-workload-person">
                    <strong>{member.name || "Employee"}</strong>
                    <span>
                      {member.role || "Team member"} · {tasks.length} active task
                      {tasks.length === 1 ? "" : "s"}
                    </span>
                  </div>
                  <div className="co-workload-value">
                    <strong>{safeNumber(member.workload_hours).toFixed(2)} h/day</strong>
                    <span>{status} · View calculation</span>
                  </div>
                </summary>
                <div className="co-workload-breakdown">
                  <p className="co-workload-formula">
                    Required hours/day = remaining hours ÷ working days left
                  </p>
                  <div className="co-workload-table-wrap">
                    <table className="co-workload-table">
                      <thead>
                        <tr>
                          <th>Task</th>
                          <th>Estimate</th>
                          <th>Progress</th>
                          <th>Remaining</th>
                          <th>Deadline</th>
                          <th>Days left</th>
                          <th>Needed/day</th>
                        </tr>
                      </thead>
                      <tbody>
                        {tasks.map((task) => (
                          <tr key={task.task_id}>
                            <td>{task.task_name || "Untitled task"}</td>
                            <td>
                              {safeNumber(task.estimated_hours).toFixed(2)} h
                              {task.estimate_source === "duration_days" ? (
                                <small>
                                  From {safeNumber(task.duration_days)} day
                                  {safeNumber(task.duration_days) === 1 ? "" : "s"} × 8h
                                </small>
                              ) : null}
                            </td>
                            <td>{safeNumber(task.progress_percent).toFixed(0)}%</td>
                            <td>{safeNumber(task.remaining_hours).toFixed(2)} h</td>
                            <td>{formatDate(task.deadline)}</td>
                            <td>{safeNumber(task.working_days_left)}</td>
                            <td>
                              <strong>
                                {safeNumber(task.daily_hours_needed).toFixed(2)} h
                              </strong>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </details>
            );
          })}
        </div>
      ) : (
        <DashboardEmptyState title="No active team workload.">
          Employees with active assigned tasks will appear here.
        </DashboardEmptyState>
      )}
    </section>
  );
}
