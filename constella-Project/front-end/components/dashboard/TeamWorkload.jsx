import DashboardEmptyState from "./DashboardEmptyState";
import { formatDate, safeNumber } from "./dashboard-utils";

const STATUS_TONE = {
  Healthy: "healthy",
  "At Capacity": "capacity",
  Overloaded: "overloaded",
};

export default function TeamWorkload({ members }) {
  const team = Array.isArray(members) ? members : [];
  const activeTeam = team
    .filter((member) => {
      const tasks = Array.isArray(member?.workload_tasks) ? member.workload_tasks : [];
      return tasks.length > 0 || safeNumber(member?.workload_hours) > 0;
    })
    .sort((left, right) => {
      const leftHours = safeNumber(left?.workload_hours);
      const rightHours = safeNumber(right?.workload_hours);
      if (rightHours !== leftHours) return rightHours - leftHours;
      return String(left?.name || "").localeCompare(String(right?.name || ""));
    });
  const visibleTeam = activeTeam.slice(0, 6);
  const hiddenIdleCount = Math.max(0, team.length - activeTeam.length);
  const hiddenActiveCount = Math.max(0, activeTeam.length - visibleTeam.length);

  return (
    <section className="co-panel" aria-labelledby="team-workload-title">
      <div className="co-section-heading co-section-heading-row">
        <div>
          <h2 id="team-workload-title">Team Workload</h2>
          <p>Peak daily load per employee based on overlapping active task schedules.</p>
        </div>
        <span className="co-section-count">
          {activeTeam.length} active · {hiddenIdleCount} idle
        </span>
      </div>
      {visibleTeam.length ? (
        <div className="co-workload-list">
          {visibleTeam.map((member) => {
            const status = member?.workload_status || "Healthy";
            const tone = STATUS_TONE[status] || "healthy";
            const tasks = Array.isArray(member?.workload_tasks)
              ? member.workload_tasks
              : [];
            const dailyLoads = Array.isArray(member?.workload_daily_loads)
              ? member.workload_daily_loads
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
                    Workload = highest daily total after overlapping each assigned task by day.
                  </p>
                  {dailyLoads.length ? (
                    <div className="co-workload-table-wrap">
                      <table className="co-workload-table">
                        <thead>
                          <tr>
                            <th>Day</th>
                            <th>Total scheduled load</th>
                          </tr>
                        </thead>
                        <tbody>
                          {dailyLoads.map((day) => (
                            <tr key={day.date}>
                              <td>{formatDate(day.date)}</td>
                              <td>
                                <strong>{safeNumber(day.hours).toFixed(2)} h</strong>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : null}
                  <div className="co-workload-table-wrap">
                    <table className="co-workload-table">
                      <thead>
                        <tr>
                          <th>Task</th>
                          <th>Estimate</th>
                          <th>Progress</th>
                          <th>Remaining</th>
                          <th>Deadline</th>
                          <th>Active days</th>
                          <th>Per active day</th>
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
          {hiddenActiveCount > 0 ? (
            <p className="co-section-note">
              {hiddenActiveCount} more active team member
              {hiddenActiveCount === 1 ? "" : "s"} hidden. Open Projects for the full staffing view.
            </p>
          ) : null}
        </div>
      ) : (
        <DashboardEmptyState title="No active team workload.">
          No employees currently have active scheduled work.
        </DashboardEmptyState>
      )}
    </section>
  );
}
