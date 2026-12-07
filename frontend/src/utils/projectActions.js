// Centralized project lifecycle policy — mirrors backend/app/projects/actions.py.
// Derived from persisted status; never from cached UI state.

export const ACTIVE_STATUSES = new Set([
  "analysis", "architecture", "development", "qa", "security",
  "documentation", "deployment_prep", "release_review",
]);
export const PRE_SUBMISSION_STATUSES = new Set(["draft", "awaiting_requirements"]);
export const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);
// Completed projects are the permanent delivery record for pause/resume, but
// the Product Owner may still delete one explicitly (audited).
export const HISTORY_LOCKED_STATUSES = new Set(["completed"]);

export function effectiveStatus(project) {
  if (!project) return "unknown";
  if (project.paused || project.paused_at) return "paused";
  return project.effective_status || project.status || "unknown";
}

export function isTerminalProjectStatus(status) {
  return TERMINAL_STATUSES.has(String(status || "").toLowerCase());
}

export function canPauseProject(project) {
  const status = effectiveStatus(project);
  if (status === "paused" || isTerminalProjectStatus(status)) return false;
  return ACTIVE_STATUSES.has(status);
}

export function canResumeProject(project) {
  const status = effectiveStatus(project);
  return status === "paused" && !isTerminalProjectStatus(project.status);
}

export function canDeleteProject(project) {
  const status = effectiveStatus(project);
  const raw = String(project?.status || "").toLowerCase();
  // Completed history may be deleted explicitly by the Product Owner.
  if (HISTORY_LOCKED_STATUSES.has(status) || HISTORY_LOCKED_STATUSES.has(raw)) return true;
  if (status === "paused") return true;
  return PRE_SUBMISSION_STATUSES.has(status) || status === "failed" || status === "cancelled";
}

/**
 * Canonical action list for a project. Use this in every card, table and detail
 * view so actions never diverge or duplicate.
 */
export function getProjectAvailableActions(project) {
  const actions = [];
  if (canPauseProject(project)) actions.push("pause");
  if (canResumeProject(project)) actions.push("resume");
  if (canDeleteProject(project)) actions.push("delete");
  return actions;
}

export const PROJECT_ACTION_LABELS = { pause: "Pause", resume: "Resume", delete: "Delete" };

// Completed work is read-only; refreshing metrics and navigation stay enabled.
export function isProjectReadOnly(project) {
  return effectiveStatus(project) === "completed";
}
