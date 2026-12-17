// Pure, testable UI mappings for statuses, verification states and phases.
// The backend remains authoritative: these helpers only choose labels/colours
// and never compute quality or verification verdicts.

/** @typedef {"ok"|"danger"|"warn"|"info"|"neutral"|"accent"} Tone */

export const VERIFICATION_STATES = ["verified", "pending", "failed", "blocked", "stale", "not_applicable"];

/**
 * Map a backend verification status to a display label, tone and safety flag.
 * `not_applicable` is never represented as verified.
 * @param {string | null | undefined} status
 * @returns {{ key: string, label: string, tone: Tone, verified: boolean, applicable: boolean }}
 */
export function verificationPresentation(status) {
  const key = String(status || "").toLowerCase();
  if (key === "verified" || key === "pass") {
    return { key: "verified", label: "Verified", tone: "ok", verified: true, applicable: true };
  }
  if (key === "pending" || key === "loading" || key === "") {
    return { key: "pending", label: "Pending", tone: "warn", verified: false, applicable: true };
  }
  if (key === "stale") {
    return { key: "stale", label: "Stale", tone: "warn", verified: false, applicable: true };
  }
  if (key === "blocked") {
    return { key: "blocked", label: "Blocked", tone: "danger", verified: false, applicable: true };
  }
  if (key === "failed" || key === "fail") {
    return { key: "failed", label: "Failed", tone: "danger", verified: false, applicable: true };
  }
  if (key === "not_applicable") {
    return { key: "not_applicable", label: "Not applicable", tone: "neutral", verified: false, applicable: false };
  }
  return { key: key || "unknown", label: "Unknown", tone: "neutral", verified: false, applicable: true };
}

/** Human explanation for blocked/failed/stale verification states. */
export function verificationExplanation(status, reasons = []) {
  const key = String(status || "").toLowerCase();
  if (reasons && reasons.length) return reasons.join(" · ");
  if (key === "blocked") return "Verification cannot run: the repository checkout is missing or unreadable.";
  if (key === "failed") return "Repository identity or reported changes could not be verified.";
  if (key === "stale") return "The checkout changed after the pinned phase commit.";
  if (key === "not_applicable") return "No GitHub repository is configured for this project. This is not a verification.";
  if (key === "pending") return "Verification has not run yet.";
  if (key === "verified") return "Repository, branch and commit match the pinned phase context.";
  return "No verification data is available.";
}

/** Backend task statuses mapped to kanban lanes. Every task status appears once. */
export const TASK_COLUMNS = [
  { key: "backlog", label: "Backlog", statuses: ["backlog"] },
  { key: "ready", label: "Ready", statuses: ["assigned"] },
  { key: "in_progress", label: "In Progress", statuses: ["in_progress"] },
  { key: "review", label: "Review", statuses: ["under_review", "testing"] },
  { key: "blocked", label: "Blocked", statuses: ["blocked"] },
  { key: "completed", label: "Completed", statuses: ["completed"] },
  { key: "failed", label: "Failed", statuses: ["failed", "cancelled"] },
];

export const ALL_TASK_STATUSES = TASK_COLUMNS.flatMap((c) => c.statuses);

export function columnForStatus(status) {
  return TASK_COLUMNS.find((col) => col.statuses.includes(status))?.key || "backlog";
}

/**
 * Display state of one of the eight phases for a project. Derived from the
 * persisted project status, the server action policy and phase history.
 * Manual start/completion is never inferred here.
 */
/** @param {{ phaseKey?: string | null, phaseNumber?: number, project?: any, history?: any[] }} args */
export function phaseState({ phaseKey, phaseNumber, project, history = [] }) {
  const status = project?.status;
  const stageOrder = ["analysis", "architecture", "development", "qa", "security",
    "documentation", "deployment_prep", "release_review"];
  const currentIndex = stageOrder.indexOf(status);
  const completedEvent = history.some((h) =>
    h.event_type === "phase.completed" &&
    (h.phase_key === phaseKey || h.phase_number === phaseNumber));
  if (project?.status === "completed" || completedEvent) return "completed";
  if (currentIndex >= 0) {
    const phaseIndex = stageOrder.indexOf(phaseKey);
    if (phaseIndex < currentIndex) return "completed";
    if (phaseIndex === currentIndex) return "in_progress";
  }
  return "planned";
}

/** Backend quality gate keys mapped to the display order and labels. */
export const QUALITY_GATES = [
  { key: "completion_evidence", label: "Completion evidence" },
  { key: "independent_review", label: "Independent review" },
  { key: "tests", label: "Tests" },
  { key: "security", label: "Security" },
  { key: "requirements_traceability", label: "Requirements traceability" },
  { key: "deliverables", label: "Deliverables" },
  { key: "repository_verification", label: "Repository verification" },
];

/** @param {any} gate @returns {{ label: string, tone: Tone, passed: boolean, applicable: boolean }} */
export function gatePresentation(gate) {
  const status = String(gate?.status || "pending").toLowerCase();
  const applicable = gate?.applicable !== false;
  const passed = status === "pass" || !applicable;
  if (applicable === false || status === "not_applicable") {
    return { label: "Not applicable", tone: "neutral", passed: true, applicable: false };
  }
  if (status === "pass") return { label: "Passed", tone: "ok", passed: true, applicable: true };
  if (status === "fail") return { label: "Failed", tone: "danger", passed: false, applicable: true };
  return { label: "Pending", tone: "warn", passed: false, applicable: true };
}

/** Event outcome classification used by the Activity filters. */
export function activityOutcome(event) {
  const type = String(event?.type || "").toLowerCase();
  if (/(failed|error|violation|blocked|stop|exhausted)/.test(type)) return "failure";
  if (/(completed|succeeded|verified|approved|permitted|connected)/.test(type)) return "success";
  if (/(pending|warning|retry|question)/.test(type)) return "attention";
  return "info";
}
