import { test, expect, type Page, type Route } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const CEO_USER = {
  id: "usr_ceo",
  kind: "user",
  role: "ceo",
  email: "ceo@test.local",
  display_name: "Test CEO",
  name: "Test CEO",
  can: { mutate: true, read_governance: true },
};

const PROJECT = {
  id: "prj_1",
  name: "Demo Project",
  slug: "demo-project",
  status: "awaiting_requirements",
  effective_status: "awaiting_requirements",
  progress_pct: 0,
  tasks_completed: 0,
  tasks_total: 0,
  tasks_failed: 0,
  tasks_blocked: 0,
  created_at: 1_700_000_000_000,
  updated_at: 1_700_000_000_000,
  available_actions: ["phase_start:1:analysis", "delete"],
  stages: [],
  phases: [],
};

// Mirrors the real backend Stage catalogue (backend/app/orchestrator/stages.py).
const PHASES = [
  { phase_number: 1, key: "analysis", label: "Requirement Analysis", description: "Discover and consolidate requirements.", task_templates: [], required_deliverables: [] },
  { phase_number: 2, key: "architecture", label: "Architecture & Planning", description: "Design architecture and plan.", task_templates: [], required_deliverables: [] },
  { phase_number: 3, key: "development", label: "Development", description: "Implement planned tasks.", task_templates: [], required_deliverables: [] },
  { phase_number: 4, key: "qa", label: "Quality Assurance", description: "Run tests and acceptance checks.", task_templates: [], required_deliverables: [] },
  { phase_number: 5, key: "security", label: "Security", description: "Audit security.", task_templates: [], required_deliverables: [] },
  { phase_number: 6, key: "documentation", label: "Documentation", description: "Write documentation.", task_templates: [], required_deliverables: [] },
  { phase_number: 7, key: "deployment_prep", label: "Deployment Preparation", description: "Prepare deployment package.", task_templates: [], required_deliverables: [] },
  { phase_number: 8, key: "release_review", label: "Release Review", description: "Run final review.", task_templates: [], required_deliverables: [] },
];

type MockOptions = {
  signedIn?: boolean;
  project?: Record<string, any>;
  tasks?: any[];
  agents?: any[];
  phases?: any[];
  executions?: any[];
  executionDetails?: Record<string, any>;
  portfolio?: Record<string, any>;
  repositoryVerification?: Record<string, any>;
  qualityGates?: Record<string, any>;
  evidence?: any[];
  activity?: any[];
  auditRows?: any[];
  auditForbidden?: boolean;
  orgAgents?: any[];
  orgDepartments?: any[];
  orgExecutives?: any[];
  authorityRules?: any[];
  hierarchy?: Record<string, any>;
  postDeploymentProjects?: any[];
};

async function fulfill(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

async function installApiMock(page: Page, options: MockOptions = {}) {
  const state = { signedIn: options.signedIn ?? true };
  const project = options.project ?? PROJECT;
  const tasks = options.tasks ?? [];

  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/\/+$/, "");
    const method = request.method();

    if (path === "/api/auth/me") {
      if (!state.signedIn) return fulfill(route, { detail: "Not authenticated" }, 401);
      return fulfill(route, CEO_USER);
    }
    if (path === "/api/auth/login" && method === "POST") {
      state.signedIn = true;
      return fulfill(route, { user: CEO_USER });
    }
    if (path === "/api/auth/logout" && method === "POST") {
      state.signedIn = false;
      return fulfill(route, { ok: true });
    }
    if (path === "/api/github/verify" && method === "POST") {
      return fulfill(route, {
        repository: {
          repository_url: "https://github.com/test-org/test-repo",
          full_name: "test-org/test-repo",
          repository_owner: "test-org",
          default_branch: "main",
          selected_branch: "main",
          branches: ["main", "develop"],
          visibility: "private",
          access_status: "verified",
          can_push: true,
          detected_signals: { languages: ["TypeScript"], frameworks: ["React"] },
        },
      });
    }
    if (path === "/api/projects" && method === "GET") {
      return fulfill(route, [project]);
    }
    if (path === "/api/projects" && method === "POST") {
      return fulfill(route, { ...project, id: "prj_new", name: "New Demo Project" }, 201);
    }
    if (path.startsWith("/api/projects/") && method === "DELETE") {
      return fulfill(route, { ok: true });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/start") && method === "POST") {
      return fulfill(route, {
        phase_key: "analysis",
        commit_sha: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        tasks_created: 3,
      });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/tasks")) {
      return fulfill(route, tasks);
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/deliverables")) {
      return fulfill(route, { deliverables: [], documents: [] });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/requirements")) {
      return fulfill(route, { requirements: [], count: 0 });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/requirement-coverage")) {
      return fulfill(route, { total_requirements: 0, covered: 0, coverage_pct: 0, by_status: {} });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/discussion")) {
      return fulfill(route, {
        discussion_id: "disc_1",
        status: "open",
        messages: [],
        questions: [],
        decisions: [],
        participants: [],
      });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/github")) {
      return fulfill(route, { activity: [], live: null });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/branches")) {
      return fulfill(route, { local_branches: ["main"], current_branch: "main", default_branch: "main" });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/git-status")) {
      return fulfill(route, { status: { clean: true, uncommitted_count: 0 }, latest_commit: null });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/deployment")) {
      return fulfill(route, { checklist: [], services: [], containers: [], files: [], urls: {}, blockers: [] });
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/phase-history")) {
      return fulfill(route, []);
    }
    if (path.startsWith("/api/projects/") && path.endsWith("/evidence")) {
      return fulfill(route, options.evidence ?? []);
    }
    if (path.startsWith("/api/projects/") && path.includes("/quality-gates")) {
      return fulfill(route, options.qualityGates ?? { ok: true, gates: [] });
    }
    if (path.startsWith("/api/projects/") && path.includes("/completion-report")) {
      return fulfill(route, { status: "pending" });
    }
    if (path.startsWith("/api/projects/") && path.includes("/repository/verification")) {
      return fulfill(route, options.repositoryVerification ?? {
        status: "not_applicable",
        repository: {},
        changes: {},
        deliverables: null,
        requirement_traceability: {},
        verification_levels: {},
        quality_gates: [],
      });
    }
    if (path.startsWith("/api/projects/") && method === "GET") {
      return fulfill(route, project);
    }
    if (path === "/api/lifecycle/phases") {
      return fulfill(route, options.phases ?? PHASES);
    }
    if (path === "/api/portfolio/overview") {
      return fulfill(route, options.portfolio ?? {
        projects: { prj_1: { project_id: "prj_1", repository_configured: true, repository_status: "pending", failed_gates: [], phase_number: 1 } },
        counts: { total_projects: 1, repository_problems: 0, quality_gate_failures: 0 },
      });
    }
    if (path === "/api/executions") return fulfill(route, options.executions ?? []);
    if (path.startsWith("/api/executions/")) {
      const executionId = path.slice("/api/executions/".length);
      return fulfill(route, options.executionDetails?.[executionId] ?? {});
    }
    if (path.startsWith("/api/tasks")) {
      if (method !== "GET") return fulfill(route, { ok: true });
      if (path === "/api/tasks") return fulfill(route, tasks);
      const taskId = path.slice("/api/tasks/".length);
      return fulfill(route, tasks.find((task) => task.id === taskId) ?? {});
    }
    if (path === "/api/org/dashboard") {
      return fulfill(route, {
        agents: 8, departments: 4, active_agents: 2, tasks_completed: 5, tasks_pending: 1,
        open_questions: 0, blocked_agents: 0, tasks_failed: 0, overall_progress_pct: 50,
        agents_by_status: { working: 2, idle: 6, blocked: 0 },
      });
    }
    if (path === "/api/org/agents") return fulfill(route, options.orgAgents ?? options.agents ?? []);
    if (path === "/api/org/departments") return fulfill(route, options.orgDepartments ?? []);
    if (path === "/api/org/executives") return fulfill(route, options.orgExecutives ?? []);
    if (path === "/api/org/hierarchy") return fulfill(route, options.hierarchy ?? { tree: [], departments: [] });
    if (path === "/api/governance/authority") return fulfill(route, options.authorityRules ?? []);
    if (path === "/api/git/credentials") return fulfill(route, []);
    if (path === "/api/governance/audit") {
      if (options.auditForbidden) return fulfill(route, { detail: "CEO or auditor access required" }, 403);
      return fulfill(route, options.auditRows ?? []);
    }
    if (path.startsWith("/api/governance/")) return fulfill(route, {});
    if (path === "/api/dashboard") {
      return fulfill(route, {
        agents: 8,
        departments: 4,
        active_agents: 2,
        tasks_completed: 5,
        tasks_pending: 1,
        open_questions: 0,
        blocked_agents: 0,
        tasks_failed: 0,
        overall_progress_pct: 50,
        agents_by_status: { working: 2, idle: 6, blocked: 0 },
      });
    }
    if (path === "/api/activity") return fulfill(route, options.activity ?? []);
    if (path === "/api/activity/stream") {
      return route.fulfill({ status: 200, contentType: "text/event-stream", body: "" });
    }
    if (path === "/api/decisions") return fulfill(route, []);
    if (path === "/api/decision-centre") return fulfill(route, { counts: {} });
    if (path === "/api/dispatch-metrics") return fulfill(route, {});
    if (path === "/api/agents") return fulfill(route, options.agents ?? []);
    if (path === "/api/notifications") return fulfill(route, []);
    if (path === "/api/git-credentials") return fulfill(route, []);
    if (path === "/api/meta") {
      return fulfill(route, {
        opencode_service_url: "http://127.0.0.1:4096",
        opencode_service_configured: true,
        workspace_root: "/tmp/workspace",
        database_path: "/tmp/orch.db",
        log_level: "INFO",
        env: {},
      });
    }
    if (path === "/api/post-deployment/overview") {
      return fulfill(route, {
        projects: options.postDeploymentProjects ?? [],
        counts: {},
        organisations: [],
      });
    }
    if (path === "/api/tickets") return fulfill(route, []);
    if (path === "/api/health") return fulfill(route, { ok: true });
    return fulfill(route, method === "GET" ? [] : { ok: true });
  });
}

test("login journey signs in and opens the dashboard", async ({ page }) => {
  await installApiMock(page, { signedIn: false });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await page.locator("#email").fill("ceo@test.local");
  await page.locator("#password").fill("correct-horse-battery");
  await page.getByRole("button", { name: /Enter workspace/i }).click();
  await expect(page.getByRole("heading", { name: "Operations overview" })).toBeVisible();
});

test("project creation requires repository verification", async ({ page }) => {
  await installApiMock(page);
  await page.goto("/new-project");
  await page.getByPlaceholder(/Jira Clone/i).fill("New Demo Project");
  await page.getByPlaceholder("https://github.com/owner/project").fill("https://github.com/test-org/test-repo");
  await page.getByRole("button", { name: /Verify repository/i }).click();
  await expect(page.getByRole("main").getByText("Repository verified")).toBeVisible();
  const create = page.getByRole("button", { name: /Create project/i });
  await expect(create).toBeEnabled();
  await create.click();
  await expect(page.getByRole("heading", { name: "Project submitted" })).toBeVisible();
});

test("phase start is manual and shows the pinned commit", async ({ page }) => {
  await installApiMock(page);
  await page.goto("/projects/prj_1");
  const start = page.getByRole("button", { name: "Start phase 1" });
  await expect(start).toBeVisible();
  await start.click();
  await expect(page.getByText("Phase 1 started at aaaaaaa")).toBeVisible();
});

test("task failure recovery shows the failed task and attempts", async ({ page }) => {
  await installApiMock(page, {
    project: {
      ...PROJECT,
      status: "analysis",
      effective_status: "analysis",
      available_actions: [],
    },
    tasks: [
      {
        id: "tsk_failed",
        task_key: "TSK-001",
        title: "Recover failed build",
        phase: "analysis",
        status: "failed",
        attempt_count: 1,
        max_attempts: 3,
        summary: "Execution failed and awaits retry",
      },
    ],
  });
  await page.goto("/projects/prj_1");
  await page.getByText("Tasks (1)", { exact: true }).click();
  await expect(page.getByText("Recover failed build")).toBeVisible();
  await expect(page.getByText("Failed", { exact: true })).toBeVisible();
});

test("project deletion asks for confirmation", async ({ page }) => {
  await installApiMock(page);
  await page.goto("/projects/prj_1");
  await page.getByRole("button", { name: "Project actions" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "Delete project" })).toBeVisible();
  await dialog.getByRole("button", { name: "Delete project" }).click();
  await expect(page.getByText("Project deleted")).toBeVisible();
});

test("settings loads runtime and governance information", async ({ page }) => {
  await installApiMock(page);
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Regenerate agent files/i })).toBeVisible();
  await expect(page.getByText("OpenCode configured")).toBeVisible();
});

test("post-deployment workflow loads the review centre", async ({ page }) => {
  await installApiMock(page, {
    postDeploymentProjects: [
      {
        id: "prj_done",
        name: "Shipped Project",
        status: "completed",
        organisation_name: "Default Organisation",
        ticket_counts: { open: 1, in_progress: 0, resolved: 2 },
        latest_modifications: [],
        deployment_history: [],
      },
    ],
  });
  await page.goto("/post-deployment");
  await expect(page.getByRole("heading", { name: "Post-deployment centre" })).toBeVisible();
  await expect(page.getByText("Shipped Project")).toBeVisible();
});

test("critical and serious accessibility violations are absent on login and dashboard", async ({ page }) => {
  await installApiMock(page, { signedIn: false });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  const loginResults = await new AxeBuilder({ page }).analyze();
  const loginBlocking = loginResults.violations.filter(
    (v) => v.impact === "critical" || v.impact === "serious",
  );
  expect(loginBlocking, JSON.stringify(loginBlocking, null, 2)).toEqual([]);

  await page.locator("#email").fill("ceo@test.local");
  await page.locator("#password").fill("correct-horse-battery");
  await page.getByRole("button", { name: /Enter workspace/i }).click();
  await expect(page.getByRole("heading", { name: "Operations overview" })).toBeVisible();
  const dashboardResults = await new AxeBuilder({ page }).analyze();
  const dashboardBlocking = dashboardResults.violations.filter(
    (v) => v.impact === "critical" || v.impact === "serious",
  );
  expect(dashboardBlocking, JSON.stringify(dashboardBlocking, null, 2)).toEqual([]);
});

test("lifecycle page shows the backend catalogue and starts a phase manually", async ({ page }) => {
  await installApiMock(page, {
    project: { ...PROJECT, status: "awaiting_requirements", effective_status: "awaiting_requirements", available_actions: ["phase_start:1:analysis"], phases: [] },
  });
  await page.goto("/lifecycle");
  await expect(page.getByRole("heading", { name: "Lifecycle Management" })).toBeVisible();
  await expect(page.getByText("Requirement Analysis").first()).toBeVisible();
  await expect(page.getByText("Release Review").first()).toBeVisible();
  const start = page.getByRole("button", { name: "Start phase 1" });
  await expect(start).toBeVisible();
  await start.click();
  await expect(page.getByText("Phase 1 started at aaaaaaa")).toBeVisible();
});

test("lifecycle page disables completion when a mandatory gate fails", async ({ page }) => {
  await installApiMock(page, {
    project: { ...PROJECT, status: "analysis", effective_status: "analysis", available_actions: ["phase_complete:1:analysis"] },
    qualityGates: {
      ok: false,
      gates: [{ key: "repository_verification", status: "fail", applicable: true, details: "repository verification blocked" }],
    },
  });
  await page.goto("/lifecycle");
  const complete = page.getByRole("button", { name: "Complete phase 1" });
  await expect(complete).toBeVisible();
  await expect(complete).toBeDisabled();
  await expect(page.getByText("Blocking gates: repository_verification").first()).toBeVisible();
  await expect(page.getByRole("button", { name: /Complete phase 2/ })).toHaveCount(0);
});

test("task board loads real tasks, columns and the task drawer", async ({ page }) => {
  await installApiMock(page, {
    agents: [{ id: "agt_1", name: "Backend Developer", designation: "Backend Developer", department: "Engineering", status: "working" }],
    tasks: [
      {
        id: "tsk_1", project_id: "prj_1", task_key: "DEV-001", title: "Build kernel",
        phase: "development", status: "in_progress", assigned_agent_id: "agt_1",
        description: "Implement the kernel module.", definition_of_done: "Kernel boots with zero test failures",
        dependencies: [], attempt_count: 1, max_attempts: 3, priority: "high",
        created_at: 1_700_000_000_000, updated_at: 1_700_000_000_000,
      },
    ],
  });
  await page.goto("/tasks");
  await expect(page.getByRole("heading", { name: "Task Board" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Task board columns" })).toBeVisible();
  await expect(page.getByText("Build kernel")).toBeVisible();
  await page.getByText("Build kernel").click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("DEV-001 · Build kernel")).toBeVisible();
  await expect(dialog.getByText("Acceptance criteria / definition of done")).toBeVisible();
  await expect(dialog.getByText("Kernel boots with zero test failures")).toBeVisible();
  await expect(dialog.getByText("Backend Developer").first()).toBeVisible();
});

test("executions page lists execution and copies the session from the detail drawer", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const row = {
    id: "exe_1", task_id: "tsk_failed", agent_id: "agt_1", project_id: "prj_1",
    project_name: "Demo Project", task_key: "TSK-9", task_title: "Build kernel",
    task_status: "failed", task_phase: "development", agent_name: "Backend Developer",
    agent_role: "Backend Developer", agent_key: "backend", department: "Engineering",
    state: "failed", status: "failed", attempt: 1, task_max_attempts: 3,
    session_id: "ses-live-123", locked_at: 1_700_000_000_000, created_at: 1_700_000_000_000,
    finished_at: 1_700_000_005_000, duration_ms: 5000, error: "exit code 1",
    result_summary: "Tests failed", checkpoint_state: "complete", branch_name: "main",
    workspace_path: "/tmp/work", model_used: "test-model",
  };
  await installApiMock(page, {
    executions: [row],
    executionDetails: {
      exe_1: {
        ...row,
        transitions: [{ id: "tr_1", from_state: "running", to_state: "failed", reason_code: "tests_failed", actor: "system", detail: {}, created_at: 1_700_000_004_000 }],
        checkpoints: [{ id: "cp_1", seq: 1, kind: "commit", file_count: 1, total_bytes: 12, manifest_sha256: "abc", created_at: 1_700_000_003_000, invalidated_at: null, is_valid: true }],
        modified_files: ["src/kernel.ts"],
      },
    },
  });
  await page.goto("/executions");
  await expect(page.getByRole("heading", { name: "Agent Executions" })).toBeVisible();
  await expect(page.getByText("Build kernel")).toBeVisible();
  await page.getByText("Build kernel").click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("ses-live-123")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Retry failed task" })).toBeVisible();
  await dialog.getByRole("button", { name: "Session ID: ses-live-123" }).click();
  await expect(page.getByText("Session ID copied")).toBeVisible();
});

test("repository verification keeps not_applicable separate from verified", async ({ page }) => {
  await installApiMock(page, {
    repositoryVerification: {
      status: "not_applicable", repository: {}, changes: {}, deliverables: null,
      requirement_traceability: {}, verification_levels: {}, quality_gates: [], completion_eligible: false,
    },
    auditRows: [
      { id: "aud_repo", seq: 1, ts: 1_700_000_000_000, action: "repository.verified", actor_type: "system", actor_id: "orchestrator", entity_type: "project", entity_id: "prj_1", hash: "abcd", prev_hash: "0" },
    ],
  });
  await page.goto("/repository-verification");
  await expect(page.getByRole("heading", { name: "Repository Verification", exact: true })).toBeVisible();
  await expect(page.getByText("Not applicable: no GitHub repository is configured for this project. This state is never shown as verified.")).toBeVisible();
  await expect(page.getByText("completion not proven")).toBeVisible();
  await expect(page.getByText("completion eligible", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Recent verification audit history")).toBeVisible();
  await expect(page.getByText("1 event(s)")).toBeVisible();
});

test("quality and evidence page renders backend gates and evidence details", async ({ page }) => {
  await installApiMock(page, {
    project: { ...PROJECT, status: "development", effective_status: "development", available_actions: [] },
    qualityGates: {
      ok: false,
      gates: [{ key: "repository_verification", status: "fail", applicable: true, details: "repository verification blocked: checkout missing" }],
    },
    evidence: [
      {
        id: "ev_1", phase_number: 3, phase_key: "development", valid: false,
        created_at: 1_700_000_000_000, created_by: "orchestrator", validation_errors: ["review evidence invalid"],
        payload: {
          independent_code_review: { reviewer: "review-agent", verdict: "approve", execution_id: "exe_rev", commit_sha: "bbbbbbb" },
          test_report: { status: "passed", passed: 12, failed: 0, execution_id: "exe_test", commit_sha: "bbbbbbb" },
          security_findings: { verification: "scanner" },
          repository: { repository: "test-org/test-repo", branch: "main", commit_sha: "bbbbbbb" },
        },
      },
    ],
  });
  await page.goto("/quality");
  await expect(page.getByRole("heading", { name: "Quality and Evidence" })).toBeVisible();
  await expect(page.getByText("Completion blocked").first()).toBeVisible();
  await expect(page.getByText("repository verification blocked: checkout missing")).toBeVisible();
  await expect(page.getByText("Completion evidence (1)")).toBeVisible();
  await expect(page.getByText("review-agent").first()).toBeVisible();
  await expect(page.getByText("review evidence invalid")).toBeVisible();
});

test("organisation page renders agents and departments from the backend", async ({ page }) => {
  const cto = { id: "agt_cto", agent_key: "cto", name: "Chief Technology Officer", designation: "CTO", status: "working", department: "Executive", department_id: "dep_exec", executive_role: "CTO" };
  await installApiMock(page, {
    orgAgents: [cto],
    orgExecutives: [cto],
    orgDepartments: [{ id: "dep_exec", name: "Executive Office", mission: "Governance", agent_count: 1, workload: { working_agents: 1, pending: 0 }, kpis: [] }],
    hierarchy: { tree: [{ id: "agt_cto", agent_key: "cto", name: "Chief Technology Officer", designation: "CTO", status: "working", children: [] }], departments: [] },
  });
  await page.goto("/organisation");
  await expect(page.getByRole("heading", { name: "Command structure" })).toBeVisible();
  await expect(page.getByText("1 agents")).toBeVisible();
  await expect(page.getByText("Chief Technology Officer").first()).toBeVisible();
  await expect(page.getByText("Executive Office").first()).toBeVisible();
  await expect(page.getByText("Chain of command")).toBeVisible();
});

test("activity and audit page shows activity events and hash-chained audit rows", async ({ page }) => {
  await installApiMock(page, {
    activity: [
      { id: "evt_1", seq: 1, type: "phase.started", summary: "Phase 1 started manually", created_at: 1_700_000_000_000, project_id: "prj_1", agent_id: null, payload: { phase_number: 1 } },
    ],
    auditRows: [
      { id: "aud_1", seq: 1, ts: 1_700_000_000_000, action: "phase.started", actor_type: "human", actor_id: "ceo", entity_type: "project", entity_id: "prj_1", hash: "abc123", prev_hash: "" },
    ],
  });
  await page.goto("/activity");
  await expect(page.getByRole("heading", { name: "Activity and Audit History" })).toBeVisible();
  await expect(page.getByText("Phase 1 started manually").first()).toBeVisible();
  await expect(page.getByRole("table").getByText("phase.started")).toBeVisible();
  await page.getByRole("tab", { name: "Audit log" }).click();
  await expect(page.getByText("human:ceo")).toBeVisible();
  await expect(page.getByText("1 of 1 audit rows")).toBeVisible();
});

test("audit log 403 is handled as restricted access", async ({ page }) => {
  await installApiMock(page, { auditForbidden: true });
  await page.goto("/activity");
  await page.getByRole("tab", { name: "Audit log" }).click();
  await expect(page.getByText("Audit log access is restricted")).toBeVisible();
});

test("github integration shows credentials empty state and write-only token field", async ({ page }) => {
  await installApiMock(page, {
    project: {
      ...PROJECT, status: "analysis", effective_status: "analysis",
      github_repo_url: "https://github.com/test-org/test-repo", github_repo_owner: "test-org",
      github_repo_name: "test-repo", github_default_branch: "main", github_working_branch: "main",
      github_connection_status: "verified",
    },
  });
  await page.goto("/github");
  await expect(page.getByRole("heading", { name: "GitHub Integration" })).toBeVisible();
  await page.getByRole("tab", { name: "Credentials (0)" }).click();
  await expect(page.getByRole("heading", { name: "Stored Git credentials" })).toBeVisible();
  await expect(page.getByText("No Git credentials configured")).toBeVisible();
  await expect(page.getByText("Stored tokens are never returned by the API. The browser never writes tokens to local storage.")).toBeVisible();
  await page.getByRole("button", { name: "Add credential" }).first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "Add Git credential" })).toBeVisible();
  const passwordInput = dialog.locator('input[type="password"]');
  await expect(passwordInput).toBeVisible();
  await expect(passwordInput).toHaveValue("");
});

test("mobile navigation drawer navigates to a new page", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installApiMock(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Open navigation menu" }).click();
  const nav = page.getByRole("navigation", { name: "Mobile navigation" });
  await expect(nav).toBeVisible();
  await nav.getByRole("link", { name: "Agent Executions" }).click();
  await expect(page).toHaveURL(/\/executions$/);
  await expect(page.getByRole("heading", { name: "Agent Executions" })).toBeVisible();
});
