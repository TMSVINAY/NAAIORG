import { useCallback, useEffect, useState } from "react";
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function fmtTime(value?: number | string | null) {
  if (!value) return "—";
  const n = typeof value === "number" ? value : Date.parse(value);
  if (Number.isNaN(n)) return "—";
  return new Date(n).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

export function timeAgo(value?: number | null) {
  if (!value) return "—";
  const seconds = Math.floor((Date.now() - value) / 1000);
  if (seconds < 45) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

export function fmtDuration(ms?: number) {
  if (!ms || ms <= 0) return "—";
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.round(s / 60)}m`;
  return `${(s / 3600).toFixed(1)}h`;
}

export type Tone = "ok" | "danger" | "info" | "warn" | "neutral" | "accent";

export function statusTone(status?: string | null): Tone {
  const s = String(status || "").toLowerCase();
  if (["completed", "succeeded", "approved", "done", "ok", "accepted", "active", "ready", "healthy", "granted", "resolved", "closed", "reviewed", "clear", "verified", "pass", "passed", "clean"].includes(s)) return "ok";
  if (["failed", "cancelled", "rejected", "error", "blocked", "critical", "superseded", "degraded", "issues_open", "fail", "denied", "violation"].includes(s)) return "danger";
  if (["in_progress", "working", "assigned", "testing", "under_review", "running", "open", "analysing", "under_testing", "ready_for_review", "reopened", "changes_in_progress", "queued", "dispatching", "waiting", "planning", "configured", "stored"].includes(s)) return "info";
  if (["pending", "backlog", "paused", "draft", "proposed", "escalated", "awaiting_requirements", "attention", "warn", "stale", "no_lease", "no_lesse", "missing", "not_writable", "expired_or_released", "never"].includes(s)) return "warn";
  return "neutral";
}

const LABELS: Record<string, string> = {
  not_applicable: "Not applicable",
  verified: "Verified",
  stale: "Stale",
  awaiting_requirements: "Awaiting requirements",
  deployment_prep: "Deployment prep",
  release_review: "Release review",
  in_progress: "In progress",
  under_review: "Under review",
  needs_clarification: "Needs clarification",
  under_testing: "Under testing",
  ready_for_review: "Ready for review",
  changes_in_progress: "Changes in progress",
  issues_open: "Issues open",
  post_deployment: "Post-deployment",
  ai_executive: "CTO / AI executive",
  deputy_fallback: "Deputy CTO fallback",
  human_ceo: "Human-reserved",
};

export function statusLabel(status?: string | null) {
  const s = String(status ?? "");
  if (!s) return "Unknown";
  return LABELS[s] || s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/* ---------------------------------------------------------------- theme */
const THEME_KEY = "orch.theme";
export type ThemeChoice = "light" | "dark" | "system";

function systemTheme(): "light" | "dark" {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function applyTheme(choice: ThemeChoice) {
  const resolved = choice === "system" ? systemTheme() : choice;
  document.documentElement.setAttribute("data-theme", resolved);
  document.documentElement.style.colorScheme = resolved;
  try { localStorage.setItem(THEME_KEY, choice); } catch { /* private mode */ }
}

export function useTheme() {
  const [choice, setChoiceState] = useState<ThemeChoice>(() => {
    try {
      const stored = localStorage.getItem(THEME_KEY);
      if (stored === "light" || stored === "dark" || stored === "system") return stored;
    } catch { /* noop */ }
    return "light";
  });

  useEffect(() => {
    applyTheme(choice);
    if (choice !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => applyTheme("system");
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, [choice]);

  const setTheme = useCallback((next: ThemeChoice) => {
    setChoiceState(next);
    applyTheme(next);
  }, []);

  return { theme: choice, setTheme };
}
