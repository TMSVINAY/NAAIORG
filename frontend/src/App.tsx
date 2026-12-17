import { lazy, Suspense, useEffect, useState } from "react";
import { Route, Routes } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import AppShell from "./components/shell";
import NotificationCentre, { NotificationProvider } from "./components/notifications";
import { useTheme } from "./lib/utils";
import { getMe, logout } from "./lib/api";

import Login from "./pages/Login";
import NotFound from "./pages/NotFound";

/* One chunk per route: the shell and login stay in the entry bundle. */
const Dashboard = lazy(() => import("./pages/Dashboard"));
const ProjectList = lazy(() => import("./pages/ProjectList"));
const ProjectDetail = lazy(() => import("./pages/ProjectDetail"));
const NewProject = lazy(() => import("./pages/NewProject"));
const Organisation = lazy(() => import("./pages/Organisation"));
const Agents = lazy(() => import("./pages/Agents"));
const ModelConfig = lazy(() => import("./pages/ModelConfig"));
const Workflow = lazy(() => import("./pages/Workflow"));
const Reports = lazy(() => import("./pages/Reports"));
const PostDeployment = lazy(() => import("./pages/PostDeployment"));
const Settings = lazy(() => import("./pages/Settings"));
const Lifecycle = lazy(() => import("./pages/Lifecycle"));
const TaskBoard = lazy(() => import("./pages/TaskBoard"));
const Executions = lazy(() => import("./pages/Executions"));
const RepositoryVerification = lazy(() => import("./pages/RepositoryVerification"));
const QualityEvidence = lazy(() => import("./pages/QualityEvidence"));
const Deployments = lazy(() => import("./pages/Deployments"));
const Operations = lazy(() => import("./pages/Operations"));
const ActivityAudit = lazy(() => import("./pages/ActivityAudit"));
const GitHubIntegration = lazy(() => import("./pages/GitHubIntegration"));
const DiscussionCentre = lazy(() => import("./pages/Collaboration").then((m) => ({ default: m.DiscussionCentre })));
const DecisionCentre = lazy(() => import("./pages/Collaboration").then((m) => ({ default: m.DecisionCentre })));
const DocumentationCentre = lazy(() => import("./pages/Collaboration").then((m) => ({ default: m.DocumentationCentre })));

function RouteFallback() {
  return (
    <div className="grid min-h-[50vh] place-items-center">
      <div className="flex items-center gap-2 border border-line bg-surface px-4 py-2.5 font-mono text-[10px] uppercase tracking-[0.14em] text-muted">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-signal" />
        Loading view
      </div>
    </div>
  );
}

export default function App() {
  useTheme();
  const queryClient = useQueryClient();
  const [signedOut, setSignedOut] = useState(false);
  const me = useQuery({
    queryKey: ["me"],
    queryFn: getMe,
    retry: false,
    refetchOnWindowFocus: false,
  });

  useEffect(() => {
    const onUnauthorized = () => { setSignedOut(true); queryClient.clear(); };
    window.addEventListener("orch:unauthorized", onUnauthorized);
    return () => window.removeEventListener("orch:unauthorized", onUnauthorized);
  }, [queryClient]);

  async function signOut() {
    try { await logout(); } catch { /* the session ends locally regardless */ }
    setSignedOut(true);
    queryClient.clear();
  }

  if (me.isLoading) {
    return (
      <div className="canvas-grid grid min-h-screen place-items-center bg-paper">
        <div className="border border-line bg-surface px-6 py-4 font-mono text-[11px] uppercase tracking-[0.14em] text-muted">
          Opening secure workspace…
        </div>
      </div>
    );
  }

  if (signedOut || me.isError || !me.data) {
    return <Login onLogin={() => { setSignedOut(false); queryClient.invalidateQueries({ queryKey: ["me"] }); }} />;
  }

  return (
    <NotificationProvider>
      <AppShell user={me.data?.user ?? me.data} onLogout={signOut}>
        <Suspense fallback={<RouteFallback />}>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/projects" element={<ProjectList />} />
            <Route path="/projects/:id" element={<ProjectDetail />} />
            <Route path="/new-project" element={<NewProject />} />
            <Route path="/lifecycle" element={<Lifecycle />} />
            <Route path="/tasks" element={<TaskBoard />} />
            <Route path="/executions" element={<Executions />} />
            <Route path="/repository-verification" element={<RepositoryVerification />} />
            <Route path="/quality" element={<QualityEvidence />} />
            <Route path="/deployments" element={<Deployments />} />
            <Route path="/operations" element={<Operations />} />
            <Route path="/activity" element={<ActivityAudit />} />
            <Route path="/github" element={<GitHubIntegration />} />
            <Route path="/organisation" element={<Organisation />} />
            <Route path="/agents" element={<Agents />} />
            <Route path="/discussion" element={<DiscussionCentre />} />
            <Route path="/decisions" element={<DecisionCentre />} />
            <Route path="/workflow" element={<Workflow />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/post-deployment" element={<PostDeployment />} />
            <Route path="/documentation" element={<DocumentationCentre />} />
            <Route path="/notifications" element={<NotificationCentre />} />
            <Route path="/models" element={<ModelConfig />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </Suspense>
      </AppShell>
    </NotificationProvider>
  );
}
