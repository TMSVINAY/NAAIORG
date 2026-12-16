import * as React from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import {
  BookOpen, Cpu, FileBarChart, FolderKanban, Gavel, GitBranch, LayoutDashboard,
  ListTodo, LogOut, MessagesSquare, Moon, Network, PanelLeftClose, PanelLeftOpen, Plus, Search, Settings2, Sun, UsersRound, Command as CommandIcon, ClipboardCheck,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { getProjects } from "../lib/api";
import { cn, useTheme } from "../lib/utils";
import { Avatar, DropdownMenuRoot, Tooltip } from "./ui";
import { NotificationBell, useNotifications } from "./notifications";

type NavItem = { to: string; label: string; icon: React.ComponentType<any>; end?: boolean };

const NAV: { group?: string; items: NavItem[] }[] = [
  { items: [
    { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
    { to: "/projects", label: "Projects", icon: FolderKanban },
    { to: "/tasks", label: "Tasks", icon: ListTodo },
    { to: "/workflow", label: "Workflow", icon: GitBranch },
  ] },
  { group: "Organisation", items: [
    { to: "/organisation", label: "Organisation", icon: Network },
    { to: "/agents", label: "Agents", icon: UsersRound },
    { to: "/discussion", label: "Discussion", icon: MessagesSquare },
    { to: "/decisions", label: "Decision centre", icon: Gavel },
  ] },
  { group: "Delivery", items: [
    { to: "/reports", label: "Reports", icon: FileBarChart },
    { to: "/post-deployment", label: "Post-deployment", icon: ClipboardCheck },
    { to: "/documentation", label: "Documentation", icon: BookOpen },
  ] },
  { group: "System", items: [
    { to: "/models", label: "Models", icon: Cpu },
    { to: "/settings", label: "Settings", icon: Settings2 },
  ] },
];

const ALL_ITEMS: NavItem[] = NAV.flatMap((g) => g.items).concat({ to: "/new-project", label: "New project", icon: Plus });

const BREADCRUMBS: Record<string, string> = {
  projects: "Projects", organisation: "Organisation", agents: "Agents", workflow: "Workflow",
  reports: "Reports", settings: "Settings", models: "Models", discussion: "Discussion",
  decisions: "Decision centre", tasks: "Tasks", notifications: "Notifications",
  documentation: "Documentation", "new-project": "New project",
  "post-deployment": "Post-deployment",
};

/* ---------------------------------------------------------------- palette */
function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const nav = useNavigate();
  const [query, setQuery] = React.useState("");
  const results = ALL_ITEMS.filter((i) => !query || i.label.toLowerCase().includes(query.toLowerCase()));

  React.useEffect(() => { if (open) setQuery(""); }, [open]);

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[140] bg-[#0b0c0e]/50 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-[18vh] z-[141] w-[min(94vw,560px)] -translate-x-1/2 border border-line-strong bg-panel shadow-2xl">
          <Dialog.Title className="sr-only">Command palette</Dialog.Title>
          <div className="flex items-center gap-2.5 border-b border-line px-4 py-3">
            <Search size={15} className="text-faint" />
            <input autoFocus value={query} onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && results[0]) { nav(results[0].to); onOpenChange(false); }
              }}
              placeholder="Jump to a page…" aria-label="Search pages"
              className="min-w-0 flex-1 bg-transparent text-[13px] outline-none placeholder:text-faint" />
            <kbd className="border border-line px-1.5 py-0.5 font-mono text-[9.5px] text-faint">ESC</kbd>
          </div>
          <div className="max-h-[52vh] overflow-auto p-1.5">
            {!results.length ? <p className="px-3 py-6 text-center text-[12px] text-faint">No matching destination</p> : null}
            {results.map((item) => (
              <button key={item.to} onClick={() => { nav(item.to); onOpenChange(false); }}
                className="flex w-full items-center gap-3 px-3 py-2 text-left text-[12px] hover:bg-inset">
                <item.icon size={14} />
                <span className="flex-1">{item.label}</span>
                <span className="font-mono text-[10px] text-faint">{item.to}</span>
              </button>
            ))}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/* ------------------------------------------------------------------- rail */
function Rail({ collapsed, onOpenPalette }: { collapsed: boolean; onOpenPalette: () => void }) {
  const { unread } = useNotifications();
  const width = collapsed ? "w-[62px]" : "w-[220px]";
  return (
    <aside id="app-sidebar"
      className={cn("sticky top-0 z-50 flex h-screen shrink-0 flex-col overflow-x-hidden border-r border-line bg-surface transition-[width] duration-200", width)}>
      {/* Branding only; the single collapse/expand control lives in the header. */}
      <div className={cn("flex h-14 shrink-0 items-center border-b border-line",
        collapsed ? "justify-center" : "px-3")}>
        <Link to="/" aria-label="AI Organisation home" className="flex items-center gap-2 text-ink">
          <span className={cn("grid shrink-0 place-items-center border border-ink", collapsed ? "h-6 w-6" : "h-7 w-7")}>
            <span className={cn("border-l-2 border-t-2 border-signal", collapsed ? "h-2.5 w-2.5" : "h-3 w-3")} style={{ transform: "rotate(45deg)" }} />
          </span>
          {!collapsed ? <span className="truncate text-[12px] font-semibold tracking-tight">AI Organisation</span> : null}
        </Link>
      </div>

      <nav className="flex w-full flex-1 flex-col gap-1 overflow-y-auto py-3" aria-label="Main navigation">
        {NAV.map((group, gi) => (
          <React.Fragment key={group.group ?? `g${gi}`}>
            {group.group && !collapsed ? (
              <div className="px-4 pt-2 pb-1 font-mono text-[9.5px] uppercase tracking-[0.14em] text-faint">{group.group}</div>
            ) : group.group ? <div className="my-1.5 h-px w-6 mx-auto bg-line" aria-hidden /> : null}
            {group.items.map((item) => {
              const link = (
                <NavLink to={item.to} end={item.end} aria-label={item.label}
                  className={({ isActive }) => cn(
                    "relative flex items-center gap-3 px-3 py-2 text-muted transition-colors hover:bg-inset hover:text-ink",
                    isActive && "bg-signal-soft text-signal",
                    collapsed && "justify-center px-0",
                  )}>
                  {({ isActive }) => (<>
                    {isActive ? <span className="absolute left-0 top-2 bottom-2 w-[2px] bg-signal" aria-hidden /> : null}
                    <item.icon size={16} strokeWidth={1.7} className="shrink-0" />
                    {!collapsed ? <span className="truncate text-[12px]">{item.label}</span> : null}
                    {item.to === "/decisions" && unread > 0 ? <span className="absolute right-2 top-2 h-1 w-1 rounded-full bg-signal" /> : null}
                  </>)}
                </NavLink>
              );
              return collapsed ? (
                <Tooltip key={item.to} label={item.label} side="right">{link}</Tooltip>
              ) : (
                <React.Fragment key={item.to}>{link}</React.Fragment>
              );
            })}
          </React.Fragment>
        ))}
      </nav>

      <div className="border-t border-line p-2">
        <button onClick={onOpenPalette} aria-label="Open command palette"
          className={cn("flex w-full items-center gap-3 px-3 py-2 text-faint hover:bg-inset hover:text-ink", collapsed && "justify-center px-0")}>
          <CommandIcon size={14} className="shrink-0" />
          {!collapsed ? <span className="text-[12px]">Command palette</span> : null}
        </button>
      </div>
    </aside>
  );
}

/* ----------------------------------------------------------------- header */
function Breadcrumbs() {
  const { pathname } = useLocation();
  const parts = pathname.split("/").filter(Boolean);
  if (!parts.length) return <span className="eyebrow text-muted">Workspace / overview</span>;
  return (
    <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.12em] text-faint">
      <Link to="/" className="hover:text-ink">Workspace</Link>
      {parts.map((part, i) => (
        <React.Fragment key={`${part}-${i}`}>
          <span aria-hidden>/</span>
          <span className={cn("truncate", i === parts.length - 1 && "text-muted")}>
            {BREADCRUMBS[part] ?? (part.length > 12 ? `${part.slice(0, 8)}…` : part)}
          </span>
        </React.Fragment>
      ))}
    </nav>
  );
}

function ProjectSwitcher() {
  const nav = useNavigate();
  const { data } = useQuery({ queryKey: ["projects"], queryFn: getProjects, refetchInterval: 30000 });
  const [value, setValue] = React.useState("");
  return (
    <select value={value} aria-label="Jump to project"
      onChange={(e) => { setValue(e.target.value); if (e.target.value) nav(`/projects/${e.target.value}`); }}
      className="hidden h-8 max-w-[170px] border border-line-strong bg-surface px-2 text-[11px] text-muted outline-none focus:border-ink lg:block">
      <option value="">Active project…</option>
      {(data || []).filter((p: any) => p.status !== "completed").map((p: any) => (
        <option key={p.id} value={p.id}>{p.name}</option>
      ))}
    </select>
  );
}

function Header({ onOpenPalette, onOpenNotifications, user, onLogout, onToggleSidebar, collapsed }: {
  onOpenPalette: () => void; onOpenNotifications: () => void;
  user: any; onLogout: () => void; onToggleSidebar: () => void; collapsed: boolean;
}) {
  const { setTheme } = useTheme();
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  const accountInitials = (user?.display_name || user?.email || "User")
    .split(" ").map((p: string) => p[0]).slice(0, 2).join("").toUpperCase();

  return (
    <header className="sticky top-0 z-40 flex h-14 shrink-0 items-center gap-3 border-b border-line bg-paper/90 px-4 backdrop-blur-md sm:px-6">
      {/* The single sidebar toggle lives in the sticky header. */}
      <button onClick={onToggleSidebar} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        aria-expanded={!collapsed} aria-controls="app-sidebar" title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        className="grid h-8 w-8 shrink-0 place-items-center border border-line-strong bg-surface text-muted hover:border-ink hover:text-ink">
        {collapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
      </button>
      <Breadcrumbs />
      <div className="flex-1" />
      <ProjectSwitcher />
      <button onClick={onOpenPalette}
        className="hidden h-8 items-center gap-2 border border-line-strong bg-surface px-2.5 text-[11px] text-faint hover:border-ink hover:text-ink sm:flex">
        <Search size={12} aria-hidden="true" />
        <span>Search</span>
        <kbd className="ml-3 border border-line px-1 font-mono text-[9px]">⌘K</kbd>
      </button>
      <Tooltip label={isDark ? "Switch to light" : "Switch to dark"}>
        <button onClick={() => setTheme(isDark ? "light" : "dark")} aria-label="Toggle colour theme"
          className="grid h-8 w-8 place-items-center border border-line-strong bg-surface text-muted hover:border-ink hover:text-ink">
          {isDark ? <Sun size={14} /> : <Moon size={14} />}
        </button>
      </Tooltip>
      <NotificationBell onOpen={onOpenNotifications} />
      <DropdownMenuRoot align="end" ariaLabel={`Account menu ${accountInitials}`}
        trigger={<button className="flex items-center gap-2 border border-transparent p-0.5 pl-1 hover:border-line" aria-label={`Account menu ${accountInitials}`}>
          <Avatar name={user?.display_name || user?.email || "User"} size={28} index={1} />
        </button>}
        items={[
          { key: "who", label: <span className="block"><span className="block text-[12px] font-medium">{user?.display_name || "Account"}</span><span className="block text-[10px] text-faint">{user?.email}</span></span>, disabled: true },
          { separator: true },
          { key: "settings", label: "Settings", icon: <Settings2 size={13} />, onClick: () => { window.location.assign("/settings"); } },
          { key: "notifications", label: "Notifications", icon: <MessagesSquare size={13} />, onClick: onOpenNotifications },
          { separator: true },
          { key: "logout", label: "Sign out", icon: <LogOut size={13} />, danger: true, onClick: onLogout },
        ]} />
    </header>
  );
}

/* ------------------------------------------------------------------- page */
export default function AppShell({ children, user, onLogout }: {
  children: React.ReactNode; user: any; onLogout: () => void;
}) {
  const [palette, setPalette] = React.useState(false);
  const [collapsed, setCollapsed] = React.useState<boolean>(() => {
    try { return localStorage.getItem("sidebar-collapsed") === "1"; } catch { return false; }
  });
  const nav = useNavigate();

  React.useEffect(() => {
    try { localStorage.setItem("sidebar-collapsed", collapsed ? "1" : "0"); } catch { /* noop */ }
  }, [collapsed]);

  // Keep the rail out of the way on narrow viewports: collapse when the
  // window shrinks below the desktop breakpoint. The user can still expand it
  // again with the single sidebar toggle.
  React.useEffect(() => {
    const mq = window.matchMedia("(max-width: 1023px)");
    const apply = (small: boolean) => { if (small) setCollapsed(true); };
    apply(mq.matches);
    const onChange = (e: MediaQueryListEvent) => apply(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette(true); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const toggle = () => setCollapsed((c) => !c);

  return (
    <div className="flex h-screen w-full overflow-hidden bg-paper">
      <Rail collapsed={collapsed} onOpenPalette={() => setPalette(true)} />
      <div className="flex h-screen min-w-0 flex-1 flex-col">
        <Header onOpenPalette={() => setPalette(true)} onOpenNotifications={() => nav("/notifications")}
          user={user} onLogout={onLogout} onToggleSidebar={toggle} collapsed={collapsed} />
        <main className="canvas-grid min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          <div className="mx-auto w-full max-w-[1500px] space-y-6 pb-16">{children}</div>
        </main>
        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-line bg-surface px-4 py-3 text-[10px] text-faint sm:px-6">
          <span className="font-mono uppercase tracking-[0.12em]">AI Organisation · operations studio</span>
          <span>CTO → AI Approval Manager &amp; Orchestrator (parallel) → Departments</span>
        </footer>
      </div>
      <CommandPalette open={palette} onOpenChange={setPalette} />
    </div>
  );
}
