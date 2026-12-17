// Shared API client — same-origin session cookie, explicit errors, no silent failures.

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(message: string, status: number, body: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

type Options = {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  isForm?: boolean;
  signal?: AbortSignal;
};

export async function api<T = any>(path: string, opts: Options = {}): Promise<T> {
  const { method = "GET", body, headers = {}, isForm = false, signal } = opts;
  const init: RequestInit = { method, headers: { ...headers }, signal, credentials: "same-origin" };
  if (body !== undefined && !isForm) {
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
    init.body = typeof body === "string" ? body : JSON.stringify(body);
  } else if (isForm) {
    init.body = body as FormData;
  }

  let res: Response;
  try {
    res = await fetch(path, init);
  } catch (e: any) {
    throw new ApiError(`Network error: ${e?.message ?? "request failed"}`, 0, null);
  }

  const contentType = res.headers.get("content-type") || "";
  let data: any = null;
  try {
    data = contentType.includes("application/json") ? await res.json() : await res.text();
  } catch { data = null; }

  if (!res.ok) {
    if (res.status === 401 && !path.startsWith("/api/auth/")) {
      try { window.dispatchEvent(new Event("orch:unauthorized")); } catch { /* noop */ }
    }
    const detail =
      (data && (data.detail || data.message || data.error)) ||
      (typeof data === "string" && data) ||
      `${res.status} ${res.statusText}`;
    throw new ApiError(typeof detail === "string" ? detail : JSON.stringify(detail), res.status, data);
  }
  return data as T;
}

const get = <T = any>(p: string) => api<T>(p);
const post = <T = any>(p: string, body?: unknown) => api<T>(p, { method: "POST", body });
const patch = <T = any>(p: string, body?: unknown) => api<T>(p, { method: "PATCH", body });
const del = <T = any>(p: string) => api<T>(p, { method: "DELETE" });
const qs = (params: Record<string, unknown> = {}) => {
  const q = new URLSearchParams(
    Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => [k, String(v)]),
  ).toString();
  return q ? `?${q}` : "";
};

/* ------------------------------------------------------------------ auth */
export const login = (email: string, password: string) => post("/api/auth/login", { email, password });
export const logout = () => post("/api/auth/logout");
export const getMe = () => get("/api/auth/me");

/* ------------------------------------------------------------- org state */
export const getDashboard = () => get("/api/org/dashboard");
export const getLifecyclePhases = () => get<any[]>("/api/lifecycle/phases");
export const getExecutions = (params: Record<string, unknown> = {}) => get<any[]>(`/api/executions${qs(params)}`);
export const getExecution = (id: string) => get(`/api/executions/${encodeURIComponent(id)}`);
export const getPortfolioOverview = () => get("/api/portfolio/overview");
export const getHealthDetails = () => get("/api/health/details");
export const getHierarchy = () => get("/api/org/hierarchy");
export const getDepartments = () => get("/api/org/departments");
export const getExecutives = () => get("/api/org/executives");
export const getAgents = (department?: string) => get(`/api/org/agents${department ? `?department=${encodeURIComponent(department)}` : ""}`);
export const getAgentActivity = (id: string, limit = 50) => get(`/api/org/agents/${encodeURIComponent(id)}/activity?limit=${limit}`);
export const patchAgent = (id: string, body: unknown) => patch(`/api/org/agents/${encodeURIComponent(id)}`, body);
export const regenerateAgents = () => post("/api/org/generate-agents");
export const getMeta = () => get("/api/meta");

/* --------------------------------------------------------------- git */
export const listGitCredentials = () => get<any[]>("/api/git/credentials");
export const createGitCredential = (body: unknown) => post("/api/git/credentials", body);
export const updateGitCredential = (id: string, body: unknown) => patch(`/api/git/credentials/${id}`, body);
export const deleteGitCredential = (id: string) => del(`/api/git/credentials/${id}`);
export const testGitCredential = (id: string) => post(`/api/git/credentials/${id}/test`, {});
export const getProjectBranches = (projectId: string) => get(`/api/git/projects/${projectId}/branches`);
export const fetchProjectBranches = (projectId: string) => post(`/api/git/projects/${projectId}/branches/fetch`, {});
export const switchProjectBranch = (projectId: string, branch: string, force = false) =>
  post(`/api/git/projects/${projectId}/branches/switch`, { branch, force });
export const createProjectBranch = (projectId: string, branch: string, base?: string) =>
  post(`/api/git/projects/${projectId}/branches/create`, { branch, base });
export const getProjectGitStatus = (projectId: string) => get(`/api/git/projects/${projectId}/status`);
export const getModels = () => get("/api/org/models");

/* ------------------------------------------------------------ governance */
export const getAuthorityRules = () => get("/api/governance/authority");
export const getGovernanceState = () => get("/api/governance/state");
export const getGovernanceBudgets = () => get("/api/governance/budgets");
export const getGovernanceAudit = (params: Record<string, unknown> = {}) =>
  get<any[]>(`/api/governance/audit${qs(params)}`);

/* -------------------------------------------------------------- projects */
export const getProjects = () => get<any[]>("/api/projects");
export const getProject = (id: string) => get(`/api/projects/${id}`);
export const createProject = (body: unknown) => post("/api/projects", body);
export const verifyGitHubRepo = (repository_url: string, branch?: string | null) =>
  post("/api/github/verify", branch ? { repository_url, branch } : { repository_url });
export const getProjectGitHub = (projectId: string, refresh = false) =>
  get(`/api/projects/${projectId}/github${refresh ? "?refresh=true" : ""}`);

export const getRequirements = (projectId: string) => get(`/api/projects/${projectId}/requirements`);
export const getRequirementCoverage = (projectId: string) => get(`/api/projects/${projectId}/requirements/coverage`);
export const getPhaseQualityGates = (projectId: string, phaseNumber: number) =>
  get(`/api/projects/${projectId}/phases/${phaseNumber}/quality-gates`);
export const getPhaseCompletionReport = (projectId: string, phaseNumber: number) =>
  get(`/api/projects/${projectId}/phases/${phaseNumber}/completion-report`);
export const getPhaseHistory = (projectId: string) => get<any[]>(`/api/projects/${projectId}/phase-history`);
export const getProjectEvidence = (projectId: string) => get<any[]>(`/api/projects/${projectId}/evidence`);
export const getRepositoryVerification = (projectId: string, phaseNumber?: number) =>
  get(`/api/projects/${projectId}/repository/verification${phaseNumber ? `?phase_number=${phaseNumber}` : ""}`);
export const startPhase = (projectId: string, phaseNumber: number) =>
  post(`/api/projects/${projectId}/phases/${phaseNumber}/start`, {});
export const completePhase = (projectId: string, phaseNumber: number) =>
  post(`/api/projects/${projectId}/phases/${phaseNumber}/complete`, {});
export const pauseProject = (projectId: string) => post(`/api/projects/${projectId}/pause`, {});
export const resumeProject = (projectId: string) => post(`/api/projects/${projectId}/resume`, {});
export const deleteProject = (projectId: string, deleteWorkspace = true) =>
  del(`/api/projects/${projectId}?delete_workspace=${deleteWorkspace ? "true" : "false"}`);
export const getProjectTasks = (projectId: string, params: Record<string, unknown> = {}) =>
  get<any[]>(`/api/projects/${projectId}/tasks${qs(params)}`);
export const getDeliverables = (projectId: string) => get(`/api/projects/${projectId}/deliverables`);
export const getDocumentContent = (projectId: string, path: string) =>
  get(`/api/projects/${projectId}/document-content?path=${encodeURIComponent(path)}`);
export const getProjectUiReferences = (projectId: string) =>
  get(`/api/projects/${projectId}/ui-references`);
export const rescanProjectUiReferences = (projectId: string) =>
  post(`/api/projects/${projectId}/ui-references/rescan`, {});
export const projectUiReferenceUrl = (projectId: string, path: string) =>
  `/api/projects/${projectId}/ui-reference-file?path=${encodeURIComponent(path)}`;

/* ------------------------------------------------------------ deployment */
export const getProjectDeployment = (projectId: string) => get(`/api/projects/${projectId}/deployment`);
export const getDeploymentFile = (projectId: string, path: string) =>
  get(`/api/projects/${projectId}/deployment/file?path=${encodeURIComponent(path)}`);
export const runDeploymentAction = (projectId: string, action: string, tail = 200) =>
  post(`/api/projects/${projectId}/deployment/action`, { action, tail });
export const getDeploymentLogs = (projectId: string, tail = 200) =>
  get(`/api/projects/${projectId}/deployment/logs?tail=${tail}`);

/* ----------------------------------------------------------------- tasks */
export const getTasks = (params: Record<string, unknown> = {}) => get<any[]>(`/api/tasks${qs(params)}`);
export const getTask = (id: string) => get(`/api/tasks/${id}`);
export const patchTask = (id: string, body: unknown) => patch(`/api/tasks/${id}`, body);

/* ------------------------------------------------------------- questions */
export const getQuestions = (params: Record<string, unknown> = {}) => get<any[]>(`/api/questions${qs(params)}`);

/* --------------------------------------------------------- notifications */
export const getNotifications = (params: Record<string, unknown> = {}) => get<any[]>(`/api/notifications${qs(params)}`);
export const getNotificationPreferences = () => get("/api/notifications/preferences");
export const patchNotificationPreferences = (value: unknown) => patch("/api/notifications/preferences", { value });
export const createNotification = (body: unknown) => post("/api/notifications", body);
export const markNotificationRead = (id: string) => post(`/api/notifications/${id}/read`, {});
export const markAllNotificationsRead = () => post("/api/notifications/read-all", {});
export const clearNotifications = () => del("/api/notifications");

/* -------------------------------------------------- discussion & decisions */
export const getDiscussion = (projectId: string) => get(`/api/projects/${projectId}/discussion`);
export const getDecisions = (params: Record<string, unknown> = {}) => get<any[]>(`/api/decisions${qs(params)}`);
export const getDecisionCentre = (params: Record<string, unknown> = {}) => get(`/api/decisions/centre${qs(params)}`);
export const resolveOpenQuestions = (projectId?: string) =>
  post(`/api/decisions/resolve-open${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, {});
export const resolveDecision = (id: string, body: unknown) => post(`/api/decisions/${id}/resolve`, body);
export const escalateStaleQuestions = (timeout_s?: number) =>
  post("/api/decisions/escalate-stale", timeout_s ? { timeout_s } : {});

/* -------------------------------------------------------------- activity */
export const getActivity = (params: Record<string, unknown> = {}) => get<any[]>(`/api/activity${qs(params)}`);

/* --------------------------------------------------------------- metrics */
export const getDispatchMetrics = (hours = 24) => get(`/api/metrics/dispatch?hours=${hours}`);

/* --------------------------------------------------- post-deployment review */
export const getPostDeploymentOverview = (organisationId?: string) =>
  get(`/api/post-deployment/overview${qs({ organisation_id: organisationId })}`);
export const getProjectPostDeployment = (projectId: string) =>
  get(`/api/projects/${projectId}/post-deployment`);
export const updateProjectReview = (projectId: string, body: unknown) =>
  post(`/api/projects/${projectId}/review`, body);
export const createTicket = (projectId: string, body: unknown) =>
  post(`/api/projects/${projectId}/tickets`, body);
export const getTickets = (params: Record<string, unknown> = {}) =>
  get<any[]>(`/api/tickets${qs(params)}`);
export const getTicket = (ticketId: string) => get(`/api/tickets/${encodeURIComponent(ticketId)}`);
export const updateTicketStatus = (ticketId: string, status: string, note = "") =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/status`, { status, note });
export const verifyTicket = (ticketId: string, body: unknown) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/verify`, body);
export const resolveTicket = (ticketId: string, resolution: string) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/resolve`, { resolution });
export const closeTicket = (ticketId: string) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/close`, {});
export const reopenTicket = (ticketId: string, reason: string) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/reopen`, { reason });
export const rejectTicket = (ticketId: string, reason: string) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/reject`, { reason });
export const startTicketWorkflow = (ticketId: string) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/workflow`, {});
export const recordTicketRootCause = (ticketId: string, category: string, rootCause: string) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/root-cause`, { category, root_cause: rootCause });
export const deployTicket = (ticketId: string) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/deploy`, {});
export const recordTicketDeployment = (ticketId: string, body: unknown) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/deployments`, body);
export const rollbackTicket = (ticketId: string, toCommit?: string) =>
  post(`/api/tickets/${encodeURIComponent(ticketId)}/rollback`, { to_commit: toCommit });
export const uploadTicketAttachments = (ticketId: string, files: File[]) => {
  const fd = new FormData();
  for (const f of files) fd.append("files", f, f.name);
  return api(`/api/tickets/${encodeURIComponent(ticketId)}/attachments`, {
    method: "POST", body: fd, isForm: true,
  });
};
export const ticketAttachmentUrl = (ticketId: string, storedName: string) =>
  `/api/tickets/${encodeURIComponent(ticketId)}/attachments/${encodeURIComponent(storedName)}`;
