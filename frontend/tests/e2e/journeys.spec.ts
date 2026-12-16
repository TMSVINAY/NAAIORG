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

type MockOptions = {
  signedIn?: boolean;
  project?: Record<string, any>;
  tasks?: any[];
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
    if (path.startsWith("/api/projects/") && method === "GET") {
      return fulfill(route, project);
    }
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
    if (path === "/api/activity") return fulfill(route, []);
    if (path === "/api/activity/stream") {
      return route.fulfill({ status: 200, contentType: "text/event-stream", body: "" });
    }
    if (path === "/api/decisions") return fulfill(route, []);
    if (path === "/api/decision-centre") return fulfill(route, { counts: {} });
    if (path === "/api/dispatch-metrics") return fulfill(route, {});
    if (path === "/api/agents") return fulfill(route, []);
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
