"use client";

export default function PeopleView({
  members,
  assignmentsByMember,
  scoreToPercent,
  showPrivateMetrics = true,
  onOpenPerson,
}) {
  const getWorkload = (member) => {
    const hours = Number(member?.required_daily_hours || 0);
    if (hours < 4) return { label: "Low", tone: "low" };
    if (hours <= 7.5) return { label: "Balanced", tone: "balanced" };
    return { label: "High", tone: "high" };
  };

  const getStatus = (member) => {
    const status = member?.busy_status || "Available";
    if (status === "Overloaded") return { label: status, tone: "busy" };
    if (status === "Busy") return { label: status, tone: "busy" };
    return { label: "Available", tone: "active" };
  };

  const getAverageMatch = (assignments) => {
    if (!assignments.length) return 0;
    const total = assignments.reduce(
      (sum, item) => sum + (item.semantic_match_score || 0),
      0
    );
    return scoreToPercent(total / assignments.length);
  };

  const getAverageWorkStyleFit = (assignments) => {
    const scored = assignments
      .map((item) => Number(item.work_style_score))
      .filter((score) => Number.isFinite(score) && score > 0);
    if (!scored.length) return null;
    const total = scored.reduce((sum, score) => sum + score, 0);
    return scoreToPercent(total / scored.length);
  };

  const getRoleLabel = (member) =>
    member?.role || member?.title || member?.position || "N/A";
  const getEmail = (member) => {
    const email = member?.email || member?.employee_email;
    return email || "";
  };

  return (
    <div className="tb2-members-table">
      <div
        className={`tb2-members-head${
          !showPrivateMetrics ? " tb2-members-head--team-only" : ""
        }`}
      >
        <span className="tb2-col-member">Member</span>
        <span className="tb2-col-role">Role</span>
        <span className="tb2-col-tasks">Tasks</span>
        {showPrivateMetrics ? (
          <>
            <span className="tb2-col-match">Average Skill Match</span>
            <span className="tb2-col-workload">Workload</span>
            <span className="tb2-col-status">Status</span>
          </>
        ) : null}
      </div>
      <div className="tb2-members-body">
        {members.map((member) => {
          const assignments = assignmentsByMember.get(member.id) || [];
          const count = assignments.length;
          const workload = getWorkload(member);
          const status = getStatus(member);
          const averageMatch = getAverageMatch(assignments);
          const workStyleFit = getAverageWorkStyleFit(assignments);
          const workStyleLabel = member?.work_style_name || member?.work_style_type || "";

          return (
            <button
              key={member.id}
              type="button"
              className={`tb2-members-row${
                !showPrivateMetrics ? " tb2-members-row--team-only" : ""
              }`}
              onClick={() => onOpenPerson(member.id)}
            >
              <span className="tb2-member-cell tb2-col-member">
                <span className="tb2-member-avatar">
                  {(member.name || getEmail(member) || "?")[0]}
                </span>
                <span className="tb2-member-name">
                  {member.name || getEmail(member)}
                  {member.name && getEmail(member) && (
                    <span className="tb2-member-sub">{getEmail(member)}</span>
                  )}
                  {showPrivateMetrics && (workStyleLabel || workStyleFit !== null) ? (
                    <span className="tb2-member-compatibility">
                      {workStyleLabel || "Work-style fit"}
                      {workStyleFit !== null ? ` · ${workStyleFit}%` : ""}
                    </span>
                  ) : null}
                </span>
              </span>
              <span className="tb2-member-role tb2-col-role">
                {getRoleLabel(member)}
              </span>
              <span className="tb2-member-count tb2-col-tasks">{count}</span>
              {showPrivateMetrics ? (
                <>
                  <span className="tb2-member-match tb2-col-match">
                    <span className="tb2-member-match-value">
                      {averageMatch}%
                    </span>
                    <span className="tb2-member-match-label">Skill Match</span>
                  </span>
                  <span
                    className={`tb2-pill tb2-pill--${workload.tone} tb2-col-workload`}
                    aria-label={`Workload ${workload.label}`}
                  >
                    {workload.label}
                  </span>
                  <span
                    className={`tb2-pill tb2-pill--${status.tone} tb2-col-status`}
                  >
                    {status.label}
                  </span>
                </>
              ) : null}
            </button>
          );
        })}
      </div>
    </div>
  );
}
