import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  ALL_TASK_STATUSES, QUALITY_GATES, TASK_COLUMNS, activityOutcome, columnForStatus,
  gatePresentation, phaseState, verificationExplanation, verificationPresentation,
} from "../src/utils/status.js";

function src(relative) {
  return readFileSync(fileURLToPath(new URL(`../src/${relative}`, import.meta.url)), "utf8");
}

const read = {
  app: src("App.tsx"),
  shell: src("components/shell.tsx"),
  dashboard: src("pages/Dashboard.tsx"),
  projectList: src("pages/ProjectList.tsx"),
  cards: src("components/cards.tsx"),
  newProject: src("pages/NewProject.tsx"),
  projectDetail: src("pages/ProjectDetail.tsx"),
  lifecycle: src("pages/Lifecycle.tsx"),
  taskBoard: src("pages/TaskBoard.tsx"),
  taskDrawer: src("components/TaskDrawer.tsx"),
  executions: src("pages/Executions.tsx"),
  organisation: src("pages/Organisation.tsx"),
  agents: src("pages/Agents.tsx"),
  collaboration: src("pages/Collaboration.tsx"),
  repository: src("pages/RepositoryVerification.tsx"),
  quality: src("pages/QualityEvidence.tsx"),
  qualityComponent: src("components/quality.tsx"),
  enterprise: src("components/enterprise.tsx"),
  notifications: src("components/notifications.tsx"),
  settings: src("pages/Settings.tsx"),
  github: src("pages/GitHubIntegration.tsx"),
  operations: src("pages/Operations.tsx"),
  activity: src("pages/ActivityAudit.tsx"),
  deployments: src("pages/Deployments.tsx"),
  api: src("lib/api.ts"),
};

/* 1. Application navigation and routes */
test("navigation exposes the five groups and all Phase 8 modules", () => {
  for (const group of ["Overview", "Engineering", "Organization", "Operations", "Administration"]) {
    assert.match(read.shell, new RegExp(`group: "${group}"`), `missing nav group ${group}`);
  }
  for (const route of [
    "/", "/projects", "/lifecycle", "/tasks", "/executions", "/repository-verification",
    "/quality", "/organisation", "/agents", "/decisions", "/deployments", "/operations",
    "/activity", "/github", "/settings",
  ]) {
    assert.ok(read.app.includes(`path="${route}"`), `missing route ${route}`);
  }
  for (const label of [
    "Dashboard", "Projects", "Lifecycle Management", "Task Board", "Agent Executions",
    "Repository Verification", "Quality and Evidence", "Organization Structure",
    "Agents and Departments", "Decisions", "Deployments", "Operations and Monitoring",
    "Activity and Audit History", "GitHub Integration", "Settings",
  ]) {
    assert.ok(read.shell.includes(label), `missing navigation entry ${label}`);
  }
  assert.match(read.shell, /location\.pathname|useLocation/);
});

/* 2. Sidebar collapse and 3. Mobile navigation */
test("sidebar collapse, mobile drawer and breadcrumbs are wired", () => {
  assert.match(read.shell, /const \[collapsed, setCollapsed\] = React\.useState/);
  assert.match(read.shell, /function MobileNavigation/);
  assert.match(read.shell, /Dialog\.Content id="mobile-navigation"/);
  assert.match(read.shell, /Open navigation menu/);
  assert.match(read.shell, /onOpenMobileNav/);
  assert.match(read.shell, /<MobileNavigation open=\{mobileOpen\}/);
  assert.match(read.shell, /function Breadcrumbs/);
  assert.match(read.shell, /matchMedia\("\(max-width: 1023px\)"\)/);
});

/* 4. Dashboard data loading and real metrics */
test("dashboard loads real backend data, live stream and required sections", () => {
  for (const fn of [
    "getDashboard", "getProjects", "getTasks", "getExecutions", "getPortfolioOverview",
    "getAgents", "getDecisions", "getActivity",
  ]) {
    assert.ok(read.dashboard.includes(fn), `dashboard must call ${fn}`);
  }
  assert.match(read.dashboard, /useActivityStream/);
  assert.match(read.dashboard, /title="Operations overview"/);
  for (const label of [
    "Total projects", "Active projects", "Completed projects", "Blocked projects",
    "Active tasks", "Pending tasks", "Failed tasks", "Running agents", "Project activity",
    "Current execution status", "Agent activity", "Recent decisions",
    "Quality and verification alerts", "Recent system events",
  ]) {
    assert.ok(read.dashboard.includes(label), `dashboard missing section/metric ${label}`);
  }
  assert.doesNotMatch(read.dashboard, /Math\.random|mock[A-Z]|placeholder.?stat/i);
});

/* 5. Project listing and 6. Project creation */
test("project list shows real repository, phase, task and verification fields with search/filter/sort/pagination", () => {
  assert.ok(read.projectList.includes("getPortfolioOverview"));
  assert.ok(read.projectList.includes("getLifecyclePhases"));
  for (const marker of [
    "github_repo_url", "github_working_branch", "phaseLabels[p.status]", "progress_pct",
    "activeTaskCount", "tasks_failed", "verificationFor", "SearchBar", "FilterDropdown",
    "useDeferredValue", "sortable: true", "pageSize", "LayoutGrid", "List",
  ]) {
    assert.ok(read.projectList.includes(marker), `project list missing ${marker}`);
  }
  assert.ok(read.cards.includes("verification?"), "project card must show verification status");
  assert.ok(read.cards.includes("active"), "project card must show active task count");
});

test("project creation keeps GitHub validation and has no document upload", () => {
  for (const marker of ["Project name", "Description", "GitHub repository", "Working branch", "github_branch"]) {
    assert.ok(read.newProject.includes(marker), `new project missing ${marker}`);
  }
  assert.match(read.newProject, /verifyGitHubRepo/);
  assert.doesNotMatch(read.newProject, /type="file"|<input[^>]+file/i);
  assert.ok(read.api.includes("verifyGitHubRepo"));
});

/* 7. Project detail navigation */
test("project detail exposes the required workspace tabs and preserves legacy tabs", () => {
  for (const label of [
    "Overview", "Lifecycle", "Tasks", "Agents", "Repository", "Requirements",
    "Quality", "Evidence", "Activity",
  ]) {
    assert.match(read.projectDetail, new RegExp(`label: "${label}"`), `missing project tab ${label}`);
  }
  for (const marker of [
    "ProjectLifecyclePanel", "QualityEvidencePanel", "ProjectEvidencePanel",
    "ProjectRepositoryPanel", "TaskDrawer", "tab === \"deployment\"",
    "ProjectPostDeploymentPanel", 'location.hash === "#deployment"',
  ]) {
    assert.ok(read.projectDetail.includes(marker), `project detail missing ${marker}`);
  }
  assert.doesNotMatch(read.projectDetail, /__legacy_phases|function RepositoryVerificationPanel/);
});

/* 8. Manual phase start, 9. Manual completion, 10. Failed gates block completion */
test("lifecycle page renders eight backend phases with manual actions only", () => {
  assert.ok(read.lifecycle.includes("getLifecyclePhases"));
  assert.ok(read.lifecycle.includes("phase_start:${phaseNumber}:${key}"));
  assert.ok(read.lifecycle.includes("phase_complete:${phaseNumber}:${key}"));
  assert.ok(read.lifecycle.includes("startPhase("));
  assert.ok(read.lifecycle.includes("completePhase("));
  assert.match(read.lifecycle, /Start phase \{phase\.phase_number\}/);
  assert.match(read.lifecycle, /Complete phase \{phase\.phase_number\}/);
  assert.match(read.lifecycle, /Mandatory quality gates have failed/);
  assert.match(read.lifecycle, /never starts the next one|never starts the next/i);
  assert.doesNotMatch(read.lifecycle, /setTimeout\([^)]*startPhase/);
});

test("failed quality gate blocks completion in both lifecycle and project detail", () => {
  assert.match(read.lifecycle, /blockedByGates/);
  assert.match(read.lifecycle, /disabled=\{phaseBusy \|\| blockedByGates\}/);
  assert.match(read.projectDetail, /blockedByGates/);
  assert.match(read.projectDetail, /completeGate\.data\?\.ok === false/);
  const fail = gatePresentation({ status: "fail", applicable: true });
  assert.equal(fail.passed, false);
  assert.equal(fail.tone, "danger");
  const pass = gatePresentation({ status: "pass", applicable: true });
  assert.equal(pass.passed, true);
  assert.equal(pass.tone, "ok");
});

/* 11. Task board data and status mapping, 12. Task detail */
test("task board maps every backend task status to the correct column", () => {
  assert.equal(columnForStatus("backlog"), "backlog");
  assert.equal(columnForStatus("assigned"), "ready");
  assert.equal(columnForStatus("in_progress"), "in_progress");
  assert.equal(columnForStatus("under_review"), "review");
  assert.equal(columnForStatus("testing"), "review");
  assert.equal(columnForStatus("blocked"), "blocked");
  assert.equal(columnForStatus("completed"), "completed");
  assert.equal(columnForStatus("failed"), "failed");
  assert.equal(columnForStatus("cancelled"), "failed");
  assert.deepEqual(TASK_COLUMNS.map((c) => c.label), [
    "Backlog", "Ready", "In Progress", "Review", "Blocked", "Completed", "Failed",
  ]);
  assert.equal(new Set(ALL_TASK_STATUSES).size, ALL_TASK_STATUSES.length);
  assert.ok(read.taskBoard.includes("getTasks"));
  assert.ok(read.taskBoard.includes("columnForStatus"));
  assert.ok(read.taskBoard.includes("TaskCard"));
  assert.doesNotMatch(read.taskBoard, /draggable|onDragStart|onDrop/);
});

test("task detail shows acceptance criteria, dependencies, requirements, changes, timeline, checkpoints and evidence", () => {
  for (const marker of [
    "Acceptance criteria / definition of done", "Dependencies", "Related requirements",
    "Repository changes and related files", "Execution timeline", "Checkpoint history",
    "Failure details", "test_results", "Deliverables, test and review evidence",
    "getRequirements", "getExecutions", "getExecution", "patchTask(t.id, { status: \"backlog\" })",
    "Retry failed task", "OpenCode session ID", "navigator.clipboard.writeText",
  ]) {
    assert.ok(read.taskDrawer.includes(marker), `task drawer missing ${marker}`);
  }
  assert.match(read.taskDrawer, /<Modal title=\{`Retry/);
});

/* 13. Agent execution details, 14. Session ID copy */
test("agent executions show detailed sessions, timelines, checkpoints and safe controls", () => {
  for (const marker of [
    "getExecutions", "getExecution", "CopyButton", "Session ID", "session_id",
    "transitions", "checkpoints", "modified_files", "failure", "Retry failed task",
    "patchTask(exec.task_id, { status: \"backlog\" })",
  ]) {
    assert.ok(read.executions.includes(marker), `executions missing ${marker}`);
  }
  assert.doesNotMatch(read.api, /cancelExecution|executions\/.*cancel/);
  assert.match(read.enterprise, /navigator\.clipboard\.writeText/);
  assert.match(read.enterprise, /export function CopyButton/);
});

/* 15. Organization structure */
test("organisation structure uses backend catalogue and agent details expose read-only permissions", () => {
  assert.match(read.organisation, /getAgents|useLive/);
  assert.match(read.organisation, /getDepartments|departments/);
  assert.doesNotMatch(read.organisation, /15 active agents|8 departments/);
  for (const marker of [
    "Responsibilities", "Allowed tools", "Allowed file paths (write scope)",
    "Restricted tools", "Restricted file paths", "Prohibited actions",
    "read-only, enforced by backend",
  ]) {
    assert.ok(read.agents.includes(marker), `agent detail missing ${marker}`);
  }
  assert.doesNotMatch(read.agents, /patchAgentPermissions|updatePermissions/);
});

/* 16. Decision history */
test("decision history shows real decision records with evidence drawer and no fake approvals", () => {
  for (const marker of [
    "Decision history", "selectedDecision", "Reasoning summary", "Evidence and recorded context",
    "source_task_id", "decided_by", "impact", "rationale", "Related project", "Related task",
    "d.source_task_id", "setSelectedDecision",
  ]) {
    assert.ok(read.collaboration.includes(marker), `decision history missing ${marker}`);
  }
  assert.doesNotMatch(read.collaboration, /pending approval|Pending approvals|Approve decision/i);
  assert.ok(read.collaboration.includes("No human approvals"));
});

/* 17. Repository verification display, 18. not_applicable is never verified */
test("repository verification renders identity, changes, traceability, levels and states", () => {
  assert.ok(read.repository.includes("RepositoryStatusPanel"));
  assert.ok(read.repository.includes("getRepositoryVerification"));
  assert.ok(read.projectDetail.includes("RepositoryStatusPanel"));
  for (const marker of [
    "Repository identity", "Pinned commit SHA", "Current HEAD SHA", "Stale context", "Added", "Modified", "Deleted",
    "Untracked", "Out-of-scope changes", "Missing files", "Requirement traceability",
    "Repository evidence", "File existence", "Deliverable content", "Requirement acceptance",
  ]) {
    assert.ok(read.enterprise.includes(marker), `repository panel missing ${marker}`);
  }
});

test("not_applicable is never represented as verified", () => {
  const na = verificationPresentation("not_applicable");
  assert.equal(na.label, "Not applicable");
  assert.equal(na.verified, false);
  assert.equal(na.applicable, false);
  assert.equal(na.tone, "neutral");
  assert.notEqual(na.label.toLowerCase(), "verified");
  const verified = verificationPresentation("verified");
  assert.equal(verified.verified, true);
  assert.equal(verified.label, "Verified");
  assert.match(verificationExplanation("not_applicable"), /not a verification/i);
  for (const state of ["failed", "blocked", "stale", "pending"]) {
    assert.equal(verificationPresentation(state).verified, false);
    assert.ok(verificationExplanation(state).length > 10);
  }
  assert.match(read.enterprise, /displayStatus === "not_applicable"/);
  assert.match(read.enterprise, /never shown as verified|never displayed as verified/i);
  assert.match(read.enterprise, /not_applicable/);
  const gateNa = gatePresentation({ status: "not_applicable", applicable: false });
  assert.equal(gateNa.label, "Not applicable");
  assert.equal(gateNa.applicable, false);
});

/* 19. Quality gate statuses */
test("quality gates cover the six quality gates plus repository verification and use backend verdicts", () => {
  assert.deepEqual(QUALITY_GATES.map((g) => g.label), [
    "Completion evidence", "Independent review", "Tests", "Security",
    "Requirements traceability", "Deliverables", "Repository verification",
  ]);
  assert.ok(read.quality.includes("QualityEvidencePanel"));
  assert.ok(read.qualityComponent.includes("getPhaseQualityGates"));
  assert.ok(read.qualityComponent.includes("gateData.ok"));
  assert.ok(read.qualityComponent.includes("Completion blocked"));
  assert.ok(read.qualityComponent.includes("QualityGateCard"));
  assert.doesNotMatch(read.qualityComponent, /Math\.random|fake/i);
});

/* 20. Evidence detail rendering */
test("evidence viewer shows reviewer, execution reference, commit SHA, verification levels and payload", () => {
  for (const marker of [
    "export function EvidenceViewer", "Reviewer identity", "Review execution reference",
    "Review commit SHA", "Test execution reference", "Test commit SHA",
    "Security verification", "Validation errors", "Evidence payload and records",
    "record.valid", "record.created_by",
  ]) {
    assert.ok(read.enterprise.includes(marker), `evidence viewer missing ${marker}`);
  }
  assert.ok(read.qualityComponent.includes("EvidenceViewer"));
  assert.ok(read.projectDetail.includes("ProjectEvidencePanel"));
});

/* 21. GitHub settings */
test("GitHub integration uses secure credential endpoints and never exposes or stores tokens", () => {
  for (const marker of [
    "listGitCredentials", "createGitCredential", "updateGitCredential",
    "deleteGitCredential", "testGitCredential", "connection status",
    "Stored tokens are never returned", "token stored (hidden)", "type=\"password\"",
    "autoComplete=\"new-password\"",
  ]) {
    assert.ok(read.github.includes(marker), `GitHub integration missing ${marker}`);
  }
  assert.doesNotMatch(read.github, /localStorage/);
  assert.doesNotMatch(read.settings, /localStorage/);
  assert.match(read.github, /function redactUrl/);
  assert.match(read.app, /path="\/github"/);
  assert.ok(read.settings.includes("Open GitHub Integration"));
});

/* 22. Error and empty states */
test("pages handle loading, empty and error states", () => {
  const pages = [
    ["Dashboard", read.dashboard], ["ProjectList", read.projectList], ["Lifecycle", read.lifecycle],
    ["TaskBoard", read.taskBoard], ["Executions", read.executions], ["RepositoryVerification", read.repository],
    ["ActivityAudit", read.activity], ["Operations", read.operations], ["GitHubIntegration", read.github],
  ];
  for (const [name, source] of pages) {
    assert.match(source, /ErrorState/, `${name} needs ErrorState`);
    assert.match(source, /EmptyState/, `${name} needs EmptyState`);
  }
  assert.match(read.enterprise, /export function RepositoryStatusPanel/);
  assert.match(read.enterprise, /if \(loading && !snapshot\)/);
  assert.match(read.qualityComponent, /LoadingState/);
});

/* 23. Authorization failures */
test("governance, audit and credential views respect 403 authorization failures", () => {
  assert.match(read.activity, /status === 403/);
  assert.match(read.activity, /Audit log access is restricted/);
  assert.match(read.operations, /status === 403/);
  assert.match(read.operations, /Governance state requires CEO or auditor access/);
  assert.match(read.github, /credForbidden/);
  assert.match(read.github, /Credential metadata requires CEO or auditor access/);
  assert.match(read.repository, /auditForbidden/);
  assert.match(read.repository, /Audit history requires CEO or auditor access/);
});

/* 24. Notifications */
test("notifications map real events, avoid duplicates and request desktop permission only on click", () => {
  for (const marker of [
    "task\\.blocked", "task\\.failed", "execution|agent_execution", "repository", "quality\\.",
    "deployment.*fail", "security.*critical", "project\\.completed", "phase\\.completed",
    "^(repository|repo)\\.verification", "seen.current.has(spec.key)", "showDesktop", "event.summary",
  ]) {
    assert.ok(read.notifications.includes(marker), `notifications missing ${marker}`);
  }
  // Repository onboarding is not a verification problem.
  assert.ok(!read.notifications.includes("^(repository|repo)\\.|"), "broad repository regex must stay removed");
  assert.match(read.notifications, /useActivityStream/);
  assert.match(read.notifications, /onClick=\{enableDesktop\}/);
  assert.match(read.notifications, /requestPermission/);
  const requestCalls = read.notifications.match(/requestPermission/g) || [];
  assert.equal(requestCalls.length, 1, "requestPermission must only exist in enableDesktop");
});

/* 25. Responsive navigation and accessibility */
test("responsive navigation exposes accessible labels and mobile layout", () => {
  assert.match(read.shell, /aria-label="Open navigation menu"/);
  assert.match(read.shell, /aria-label="Close navigation menu"/);
  assert.match(read.shell, /aria-label="Mobile navigation"/);
  assert.match(read.shell, /aria-controls="mobile-navigation"/);
  assert.match(read.shell, /hidden[^"`]*lg:(flex|block)/);
  assert.match(read.enterprise, /aria-label=\{`\$\{label\}: \$\{value\}`\}/);
});

/* Pure helpers used across pages */
test("phase and activity helpers stay honest", () => {
  const active = phaseState({
    phaseKey: "development", phaseNumber: 5,
    project: { status: "development" }, history: [],
  });
  assert.equal(active, "in_progress");
  const completed = phaseState({
    phaseKey: "analysis", phaseNumber: 1,
    project: { status: "development" }, history: [],
  });
  assert.equal(completed, "completed");
  assert.equal(phaseState({ phaseKey: "qa", phaseNumber: 6, project: { status: "analysis" }, history: [] }), "planned");
  assert.equal(phaseState({ phaseKey: "release_review", phaseNumber: 8, project: { status: "completed" }, history: [] }), "completed");
  assert.equal(activityOutcome({ type: "task.failed" }), "failure");
  assert.equal(activityOutcome({ type: "phase.completed" }), "success");
  assert.equal(activityOutcome({ type: "task.updated" }), "info");
});
