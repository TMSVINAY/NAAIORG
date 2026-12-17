import * as React from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Bell, Check, Trash2 } from "lucide-react";
import {
  clearNotifications, createNotification, getNotificationPreferences, getNotifications,
  markAllNotificationsRead, markNotificationRead, patchNotificationPreferences,
} from "../lib/api";
import { useActivityStream, useLive } from "../lib/queries";
import { cn, fmtTime } from "../lib/utils";
import { Button, Card, EmptyState, StatusBadge, Tooltip } from "./ui";

type Notification = {
  id: string; title: string; body?: string; category?: string; href?: string;
  read?: boolean; created_at?: number; event_key?: string;
};

type Preferences = { enabled?: boolean; categories?: Record<string, boolean> };

const NotificationContext = React.createContext<any>(null);

/** Only significant delivery events surface as notifications. */
function describe(event: any) {
  const type = String(event?.type || "");
  const projectId = event?.project_id || event?.payload?.project_id || null;
  const taskId = event?.task_id || event?.payload?.task_id || null;
  const href = projectId ? `/projects/${projectId}` : "/decisions";

  if (/project\.completed/.test(type))
    return { key: `project.completed:${projectId || event.seq}`, category: "project", title: "Project completed", body: event.summary || "All phases and quality gates passed.", href };
  if (/project\.phase|stage\.advanced|phase\.completed/.test(type))
    return { key: `project.phase:${projectId}:${event.payload?.to || event.seq}`, category: "project", title: "Phase completed", body: event.summary || "A delivery phase completed; start the next phase explicitly when ready.", href };
  if (/^task\.blocked|task_blocked/.test(type))
    return { key: `task.blocked:${taskId || event.seq}`, category: "recovery", title: "Agent task blocked", body: event.summary || "A task is blocked and is being handled by the autonomous recovery flow.", href: projectId ? `/projects/${projectId}` : "/tasks" };
  if (/^task\.failed/.test(type))
    return { key: `task.failed:${taskId || event.seq}`, category: "recovery", title: "Task failed", body: event.summary || "A task failed. Review the failure and retry when ready.", href: projectId ? `/projects/${projectId}` : "/tasks" };
  if (/^(execution|agent_execution)\.(succeeded|completed|finished)/.test(type))
    return { key: `execution.completed:${event.payload?.execution_id || event.seq}`, category: "execution", title: "Agent execution completed", body: event.summary || "An agent finished work on its task.", href: "/executions" };
  if (/^(repository|repo)\.verification|verification.*(fail|blocked|stale)|repository.*(fail|blocked|stale)/.test(type))
    return { key: `repository.verification:${projectId || event.seq}`, category: "repository", title: "Repository verification problem", body: event.summary || "Repository verification reported a problem for this project.", href: projectId ? `/projects/${projectId}` : "/repository-verification" };
  if (/^quality\.|quality_gate|gate\.(fail|failed)/.test(type))
    return { key: `quality.gate:${projectId}:${event.payload?.gate || event.seq}`, category: "quality", title: "Quality gate failed", body: event.summary || "A mandatory quality gate failed for the active phase.", href: projectId ? `/projects/${projectId}` : "/quality" };
  if (/recovery.*fail|recovery\.exhausted/.test(type))
    return { key: `recovery.failed:${taskId || event.seq}`, category: "recovery", title: "Autonomous recovery failed", body: event.summary || "An agent task could not be recovered automatically.", href };
  if (/deployment.*fail|deploy.*failed/.test(type))
    return { key: `deployment.failed:${projectId || event.seq}`, category: "deployment", title: "Deployment failed", body: event.summary || "A deployment check failed; remediation has started.", href };
  if (/security.*critical|critical.*security|security.*failed/.test(type))
    return { key: `security.critical:${projectId || event.seq}`, category: "security", title: "Critical security finding", body: event.summary || "A critical security finding requires remediation.", href };
  if (/architecture.*decision|decision.*architecture|architectural/.test(type))
    return { key: `architecture.decision:${event.payload?.decision_id || event.seq}`, category: "decision", title: "Architectural decision recorded", body: event.summary || "An architectural decision was made by the AI executive team.", href };
  return null;
}

export function NotificationProvider({ children }: { children: React.ReactNode }) {
  const list = useLive(["notifications", 50], () => getNotifications({ limit: 50 }).catch(() => [] as Notification[]), 10000);
  const prefs = useQuery<Preferences>({
    queryKey: ["notification-preferences"],
    queryFn: () => getNotificationPreferences().catch(() => ({ enabled: true, categories: {} })),
    refetchInterval: 60000,
  });

  const seen = React.useRef(new Set<string>());
  const [permission, setPermission] = React.useState<string>(() => {
    try { return (window as any).Notification?.permission || "unsupported"; } catch { return "unsupported"; }
  });
  const [desktop, setDesktop] = React.useState<string>(() => {
    try { return localStorage.getItem("orch.notify.permission") || "default"; } catch { return "default"; }
  });

  const refresh = React.useCallback(() => { list.refetch(); }, [list.refetch]);
  const notifications: Notification[] = list.data || [];
  const unread = notifications.filter((n) => !n.read).length;

  const showDesktop = React.useCallback((n: Notification) => {
    if (permission !== "granted" || desktop !== "granted") return;
    try {
      const note = new (window as any).Notification(n.title, { body: n.body, tag: `orch-${n.event_key}`, data: { href: n.href } });
      note.onclick = () => {
        window.focus();
        window.dispatchEvent(new CustomEvent("orch:notify-navigate", { detail: n.href }));
        note.close();
      };
    } catch { /* in-app centre still records it */ }
  }, [permission, desktop]);

  useActivityStream(React.useCallback((event: any) => {
    const spec = describe(event);
    if (!spec) return;
    if (seen.current.has(spec.key)) return;
    seen.current.add(spec.key);

    const p = prefs.data || {};
    if (p.enabled === false || p.categories?.[spec.category] === false) return;

    createNotification({
      ...spec,
      project_id: event.project_id || null,
      task_id: event.task_id || null,
      agent_id: event.agent_id || null,
    })
      .then((created: any) => {
        if (created && !created.skipped && !created.duplicate) {
          showDesktop({ ...spec, id: created.id ?? spec.key, event_key: spec.key });
          refresh();
        }
      })
      .catch(() => { /* stream events are best-effort */ });
  }, [prefs.data, refresh, showDesktop]));

  const enableDesktop = React.useCallback(async () => {
    if (!(window as any).Notification) return "unsupported";
    const result = await (window as any).Notification.requestPermission();
    setPermission(result);
    setDesktop(result);
    try { localStorage.setItem("orch.notify.permission", result); } catch { /* noop */ }
    return result;
  }, []);

  const value = {
    notifications, loading: list.isLoading, error: (list.error as Error | null)?.message, unread,
    preferences: (prefs.data || { enabled: true, categories: {} }) as Preferences,
    refresh,
    read: async (id: string) => { try { await markNotificationRead(id); refresh(); } catch { /* noop */ } },
    readAll: async () => { try { await markAllNotificationsRead(); refresh(); } catch { /* noop */ } },
    clear: async () => { try { await clearNotifications(); refresh(); } catch { /* noop */ } },
    savePreferences: async (next: unknown) => {
      try { await patchNotificationPreferences(next); prefs.refetch(); } catch { /* noop */ }
    },
    permission, enableDesktop,
  };

  return <NotificationContext.Provider value={value}>{children}</NotificationContext.Provider>;
}

export function useNotifications() {
  const ctx = React.useContext(NotificationContext);
  if (!ctx) throw new Error("useNotifications must be used inside NotificationProvider");
  return ctx;
}

export function NotificationBell({ onOpen }: { onOpen: () => void }) {
  const { unread } = useNotifications();
  return (
    <Tooltip label={`Notifications${unread ? ` · ${unread} unread` : ""}`}>
      <button onClick={onOpen} aria-label={`Notifications (${unread} unread)`}
        className="relative grid h-8 w-8 place-items-center border border-line-strong bg-surface text-muted transition-colors hover:border-ink hover:text-ink">
        <Bell size={14} />
        {unread > 0 ? <span className="absolute -right-1 -top-1 grid h-4 min-w-4 place-items-center rounded-full bg-signal px-1 font-mono text-[9px] font-semibold text-white">{unread > 99 ? "99+" : unread}</span> : null}
      </button>
    </Tooltip>
  );
}

export default function NotificationCentre() {
  const nav = useNavigate();
  const { notifications, unread, read, readAll, clear, preferences, savePreferences, permission, enableDesktop } = useNotifications();

  React.useEffect(() => {
    const onNavigate = (e: Event) => nav((e as CustomEvent).detail || "/");
    window.addEventListener("orch:notify-navigate", onNavigate);
    return () => window.removeEventListener("orch:notify-navigate", onNavigate);
  }, [nav]);

  const knownCategories = ["project", "recovery", "execution", "repository", "quality", "deployment", "security", "decision"];
  const categories = [...new Set([...Object.keys(preferences.categories || {}), ...knownCategories])]
    .map((key) => [key, preferences.categories?.[key] !== false] as [string, boolean]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="eyebrow">System / signals</div>
          <h1 className="serif mt-1 text-[34px] leading-none">Notification centre</h1>
          <p className="mt-2 text-[12px] text-muted">Persisted organisation events, deduplicated by event key. {unread} unread.</p>
        </div>
        <div className="flex gap-2">
          <Button size="sm" onClick={readAll} disabled={!unread}><Check size={12} />Mark all read</Button>
          <Button size="sm" variant="danger" onClick={clear} disabled={!notifications.length}><Trash2 size={12} />Clear</Button>
        </div>
      </div>

      <Card>
        <div className="border-b border-line px-4 py-3">
          <h3 className="text-[13px] font-semibold">Preferences</h3>
          <p className="mt-1 text-[11.5px] text-muted">Choose which delivery events are allowed to raise a signal.</p>
        </div>
        <div className="space-y-4 p-4">
          <label className="flex cursor-pointer items-center gap-2 text-[12px]">
            <input type="checkbox" checked={preferences.enabled !== false}
              onChange={(e) => savePreferences({ enabled: e.target.checked })} />
            Enable notifications
          </label>
          <div className="flex flex-wrap gap-x-5 gap-y-2">
            {categories.map(([key, on]) => (
              <label key={key} className="flex cursor-pointer items-center gap-2 text-[11.5px] capitalize">
                <input type="checkbox" checked={on}
                  onChange={() => savePreferences({ categories: { ...preferences.categories, [key]: !on } })} />
                {key}
              </label>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
            <StatusBadge status={permission} label={`Browser: ${permission}`} />
            {permission !== "granted" ? (
              <Button size="sm" variant="outline" onClick={enableDesktop}><Bell size={12} />Enable desktop notifications</Button>
            ) : null}
          </div>
        </div>
      </Card>

      <Card>
        <div className="border-b border-line px-4 py-3"><h3 className="text-[13px] font-semibold">History</h3></div>
        {!notifications.length ? <EmptyState icon={<Bell size={15} />} title="No notifications" hint="Significant organisation events will appear here." /> : (
          <div className="divide-y divide-line">
            {notifications.map((n) => (
              <article key={n.id} className={cn("flex items-start gap-3 px-4 py-3", !n.read && "bg-signal-soft/30")}>
                <span className={cn("mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full", n.read ? "bg-line-strong" : "bg-signal")} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <strong className="text-[12px] font-semibold">{n.title}</strong>
                    {!n.read ? <span className="font-mono text-[9px] uppercase tracking-[0.1em] text-signal">new</span> : null}
                  </div>
                  {n.body ? <p className="mt-1 text-[11.5px] leading-relaxed text-muted">{n.body}</p> : null}
                  <div className="mt-1 font-mono text-[10px] text-faint">{fmtTime(n.created_at)} · {n.category || "general"}</div>
                </div>
                <div className="flex shrink-0 gap-1">
                  {!n.read ? <Button size="icon-sm" variant="ghost" aria-label="Mark as read" onClick={() => read(n.id)}><Check size={13} /></Button> : null}
                  {n.href ? <Button size="sm" variant="ghost" onClick={() => { read(n.id); nav(n.href!); }}>Open</Button> : null}
                </div>
              </article>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
