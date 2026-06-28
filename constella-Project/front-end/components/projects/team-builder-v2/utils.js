const clampScore = (score) => {
  if (!Number.isFinite(score)) return 0;
  return Math.min(1, Math.max(0, score));
};

export const scoreToPercent = (score) =>
  Math.round(clampScore(score) * 100);

export const getProgressTone = (percent) => {
  if (percent >= 75) return "good";
  if (percent >= 50) return "mid";
  return "low";
};

export const formatDayRange = (startDay, endDay) =>
  `Day ${startDay} \u2192 Day ${endDay}`;

export const getInitials = (name = "") =>
  name
    .split(" ")
    .map((part) => part.trim()[0])
    .filter(Boolean)
    .slice(0, 2)
    .join("")
    .toUpperCase();

export const getTaskCategory = (name = "") => {
  const value = name.toLowerCase();
  if (/(research|discovery|insight|user interview|survey)/.test(value)) {
    return "Research";
  }
  if (/(design|wireframe|prototype|ui|ux|visual|brand)/.test(value)) {
    return "Design";
  }
  if (/(implement|build|develop|code|engineering|api|backend|frontend)/.test(value)) {
    return "Implementation";
  }
  if (/(test|qa|quality|validate|review)/.test(value)) {
    return "QA";
  }
  if (/(plan|strategy|roadmap|kickoff)/.test(value)) {
    return "Planning";
  }
  return "";
};

const toWorkloadNumber = (value, fallback = 0) => {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : fallback;
};

export const getAssignmentDailyHours = (assignment) => {
  const task = assignment?.task || {};
  const start = toWorkloadNumber(assignment?.start_day ?? task.start_day, 0);
  const end = toWorkloadNumber(assignment?.end_day ?? task.end_day, start + 1);
  const duration =
    toWorkloadNumber(task.duration_days, 0) || Math.max(1, end - start);
  const estimatedHours =
    toWorkloadNumber(task.estimated_hours, 0) || Math.max(1, duration) * 8;
  return estimatedHours / Math.max(1, duration);
};

export const getWorkloadSummary = (assignments = []) => {
  const dayLoads = new Map();
  assignments.forEach((assignment) => {
    const task = assignment?.task || {};
    const start = Math.max(
      0,
      Math.floor(toWorkloadNumber(assignment?.start_day ?? task.start_day, 0))
    );
    const end = Math.max(
      start + 1,
      Math.ceil(toWorkloadNumber(assignment?.end_day ?? task.end_day, start + 1))
    );
    const dailyHours = getAssignmentDailyHours(assignment);
    for (let day = start; day < end; day += 1) {
      dayLoads.set(day, (dayLoads.get(day) || 0) + dailyHours);
    }
  });
  const dailyHours = Math.max(0, ...Array.from(dayLoads.values()));
  if (dailyHours < 4) {
    return { label: "Available", tone: "active", dailyHours, dayLoads };
  }
  if (dailyHours <= 8) {
    return { label: "Busy", tone: "busy", dailyHours, dayLoads };
  }
  return { label: "Overloaded", tone: "high", dailyHours, dayLoads };
};

export const getPlannedWorkloadStatus = (member, workload) => {
  const baseline = String(member?.busy_status || "").trim();
  if (baseline.toLowerCase() === "overloaded") {
    return { label: "Overloaded", tone: "high" };
  }
  const dailyHours = toWorkloadNumber(workload?.dailyHours, 0);
  if (dailyHours < 4) {
    return { label: "Available", tone: "active" };
  }
  if (dailyHours <= 8) {
    return { label: "Busy", tone: "busy" };
  }
  return { label: "Overloaded", tone: "high" };
};

export const formatDailyHours = (hours) => {
  const value = toWorkloadNumber(hours, 0);
  if (Math.abs(value - Math.round(value)) < 0.05) {
    return `${Math.round(value)}h/day`;
  }
  return `${value.toFixed(1)}h/day`;
};
