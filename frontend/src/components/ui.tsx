import * as React from "react";
import * as Dialog from "@radix-ui/react-dialog";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import {
  AlertTriangle, ArrowDown, ArrowUp, Check, ChevronLeft, ChevronRight, ChevronsUpDown,
  FileText, Inbox, Loader2, Search, X,
} from "lucide-react";
import { cn, statusLabel, statusTone, type Tone } from "../lib/utils";

/* ------------------------------------------------------------------ button */
const buttonStyles = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap border text-[12.5px] font-medium transition-colors disabled:pointer-events-none disabled:opacity-40",
  {
    variants: {
      variant: {
        solid: "border-ink bg-ink text-paper hover:bg-[#2c3038] dark:hover:bg-[#d9d5cb]",
        signal: "border-signal bg-signal text-white hover:bg-[#bf3515]",
        outline: "border-line-strong bg-surface text-ink hover:border-ink hover:bg-panel",
        ghost: "border-transparent bg-transparent text-muted hover:bg-inset hover:text-ink",
        danger: "border-rose bg-transparent text-rose hover:bg-rose-soft",
      },
      size: {
        sm: "h-7 px-2.5 text-[11.5px]",
        md: "h-8 px-3.5",
        lg: "h-10 px-5 text-[13px]",
        icon: "h-8 w-8 px-0",
        "icon-sm": "h-7 w-7 px-0",
      },
      shape: { default: "rounded-[3px]", pill: "rounded-full" },
    },
    defaultVariants: { variant: "outline", size: "md", shape: "default" },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonStyles> {
  asChild?: boolean;
  loading?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, shape, asChild, loading, children, disabled, ...props }, ref) => {
    const classes = cn(buttonStyles({ variant, size, shape }), className);
    // Slot requires exactly one element child, so the spinner is only rendered for real buttons.
    if (asChild) {
      return <Slot ref={ref} className={classes} {...props}>{children}</Slot>;
    }
    return (
      <button ref={ref} className={classes} disabled={disabled || loading} {...props}>
        {loading ? <Loader2 size={13} className="animate-spin" /> : null}
        {children}
      </button>
    );
  },
);
Button.displayName = "Button";

/* --------------------------------------------------------------- surfaces */
export function Card({
  className, children, as: Tag = "section", ...props
}: React.HTMLAttributes<HTMLElement> & { as?: any }) {
  return <Tag className={cn("border border-line bg-surface", className)} {...props}>{children}</Tag>;
}

export function CardHeader({
  title, subtitle, eyebrow, action, className,
}: { title?: React.ReactNode; subtitle?: React.ReactNode; eyebrow?: React.ReactNode; action?: React.ReactNode; className?: string }) {
  return (
    <header className={cn("flex items-start gap-3 border-b border-line px-4 py-3", className)}>
      <div className="min-w-0">
        {eyebrow ? <div className="eyebrow mb-1">{eyebrow}</div> : null}
        {title ? <h3 className="text-[13.5px] font-semibold tracking-[-0.01em]">{title}</h3> : null}
        {subtitle ? <p className="mt-1 text-[11.5px] leading-relaxed text-muted">{subtitle}</p> : null}
      </div>
      {action ? <div className="ml-auto flex flex-wrap items-center gap-2">{action}</div> : null}
    </header>
  );
}

/* ----------------------------------------------------------------- badges */
const TONES: Record<Tone, string> = {
  ok: "text-forest bg-forest-soft",
  danger: "text-rose bg-rose-soft",
  warn: "text-amber bg-amber-soft",
  info: "text-sky bg-sky-soft",
  accent: "text-signal bg-signal-soft",
  neutral: "text-muted bg-inset",
};
const DOTS: Record<Tone, string> = {
  ok: "bg-forest", danger: "bg-rose", warn: "bg-amber", info: "bg-sky", accent: "bg-signal", neutral: "bg-faint",
};

export function Badge({ children, tone = "neutral", dot, className }: {
  children: React.ReactNode; tone?: Tone; dot?: boolean; className?: string;
}) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-[3px] text-[10px] font-semibold uppercase tracking-[0.06em]", TONES[tone], className)}>
      {dot ? <span className={cn("h-1.5 w-1.5 rounded-full", DOTS[tone])} /> : null}
      {children}
    </span>
  );
}

export function StatusBadge({ status, label, className }: { status?: string | null; label?: React.ReactNode; className?: string }) {
  return <Badge tone={statusTone(status)} dot className={className}>{label ?? statusLabel(status)}</Badge>;
}

/* ------------------------------------------------------------------- stat */
export function Stat({ label, value, hint, tone, icon, onClick, className }: {
  label: React.ReactNode; value: React.ReactNode; hint?: React.ReactNode;
  tone?: Tone; icon?: React.ReactNode; onClick?: () => void; className?: string;
}) {
  const Tag: any = onClick ? "button" : "div";
  return (
    <Tag onClick={onClick} type={onClick ? "button" : undefined}
      className={cn(
        "group relative flex min-w-0 flex-col border border-line bg-surface px-4 py-3.5 text-left",
        onClick && "transition-colors hover:border-line-strong hover:bg-panel",
        className,
      )}>
      <div className="flex items-center justify-between gap-2">
        <span className="eyebrow leading-none">{label}</span>
        {icon ? <span className={cn("shrink-0", tone ? TONES[tone].split(" ")[0] : "text-faint")}>{icon}</span> : null}
      </div>
      <div className="mt-2.5 font-mono text-[26px] font-medium leading-none tracking-[-0.03em] tabular-nums">{value}</div>
      {hint ? <div className="mt-1.5 text-[10.5px] text-faint">{hint}</div> : null}
      {tone ? <span className={cn("absolute inset-x-0 bottom-0 h-[2px]", DOTS[tone])} /> : null}
    </Tag>
  );
}

/* ------------------------------------------------------------------ forms */
export function Field({ label, hint, children, className }: {
  label?: React.ReactNode; hint?: React.ReactNode; children: React.ReactNode; className?: string;
}) {
  return (
    <label className={cn("block", className)}>
      {label ? <span className="mb-1.5 block text-[11px] font-semibold uppercase tracking-[0.07em] text-muted">{label}</span> : null}
      {children}
      {hint ? <span className="mt-1 block text-[11px] leading-relaxed text-faint">{hint}</span> : null}
    </label>
  );
}

const control =
  "w-full rounded-[3px] border border-line-strong bg-paper px-2.5 py-[7px] text-[12.5px] text-ink placeholder:text-faint focus:border-ink focus:outline-none";

export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => <input ref={ref} className={cn(control, className)} {...props} />,
);
Input.displayName = "Input";

export const Textarea = React.forwardRef<HTMLTextAreaElement, React.TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...props }, ref) => <textarea ref={ref} className={cn(control, "min-h-24 resize-y", className)} {...props} />,
);
Textarea.displayName = "Textarea";

export const Select = React.forwardRef<HTMLSelectElement, React.SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, ...props }, ref) => <select ref={ref} className={cn(control, "pr-7", className)} {...props} />,
);
Select.displayName = "Select";

export function SearchBar({ value, onChange, placeholder = "Search…", className }: {
  value: string; onChange: (v: string) => void; placeholder?: string; className?: string;
}) {
  return (
    <div className={cn("flex h-8 min-w-0 items-center gap-2 border border-line-strong bg-paper px-2.5", className)}>
      <Search size={13} className="shrink-0 text-faint" />
      <input value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder}
        className="min-w-0 flex-1 bg-transparent text-[12px] outline-none placeholder:text-faint" aria-label={placeholder} />
      {value ? <button onClick={() => onChange("")} aria-label="Clear search" className="text-faint hover:text-ink"><X size={12} /></button> : null}
    </div>
  );
}

export function FilterDropdown({ label, value, onChange, options }: {
  label: string; value: string; onChange: (v: string) => void; options: { value: string; label: string }[];
}) {
  return (
    <div className="flex h-8 items-center gap-1.5 border border-line-strong bg-paper px-2.5">
      <span className="eyebrow hidden sm:inline">{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}
        aria-label={label}
        className="max-w-[150px] bg-transparent text-[11.5px] text-ink outline-none">
        <option value="">All</option>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </div>
  );
}

/* ------------------------------------------------------------- navigation */
export function Tabs({ tabs, active, onChange, ariaLabel }: {
  tabs: { key: string; label: React.ReactNode }[]; active: string;
  onChange: (key: string) => void; ariaLabel?: string;
}) {
  return (
    <TabsPrimitive.Root value={active} onValueChange={onChange} className="min-w-0">
      <TabsPrimitive.List aria-label={ariaLabel}
        className="tabs-scroll flex gap-1 border-b border-line pb-px">
        {tabs.map((tab) => (
          <TabsPrimitive.Trigger key={tab.key} value={tab.key}
            className={cn(
              "-mb-px shrink-0 border-b-2 border-transparent px-2.5 py-2.5 text-[11.5px] font-medium text-muted transition-colors hover:text-ink",
              "data-[state=active]:border-signal data-[state=active]:text-ink",
            )}>
            {tab.label}
          </TabsPrimitive.Trigger>
        ))}
      </TabsPrimitive.List>
    </TabsPrimitive.Root>
  );
}

export function Tooltip({ label, children, side = "top" }: { label: string; children: React.ReactNode; side?: "top" | "right" | "bottom" | "left" }) {
  return (
    <TooltipPrimitive.Provider delayDuration={250}>
      <TooltipPrimitive.Root>
        <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
        <TooltipPrimitive.Portal>
          <TooltipPrimitive.Content side={side} sideOffset={8}
            className="z-[120] rounded-[3px] border border-line-strong bg-ink px-2 py-1 text-[10.5px] font-medium text-paper shadow-lg">
            {label}
          </TooltipPrimitive.Content>
        </TooltipPrimitive.Portal>
      </TooltipPrimitive.Root>
    </TooltipPrimitive.Provider>
  );
}

export function DropdownMenuRoot({ trigger, items, align = "end", ariaLabel }: {
  trigger: React.ReactNode;
  align?: "start" | "center" | "end";
  ariaLabel?: string;
  items: {
    key?: string; label?: React.ReactNode; icon?: React.ReactNode; onClick?: () => void;
    danger?: boolean; disabled?: boolean; separator?: boolean;
  }[];
}) {
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild aria-label={ariaLabel}>{trigger}</DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align={align} sideOffset={6}
          className="z-[130] min-w-[200px] border border-line-strong bg-panel p-1 shadow-xl">
          {items.map((item, i) => item.separator
            ? <DropdownMenu.Separator key={`sep-${i}`} className="my-1 h-px bg-line" />
            : (
              <DropdownMenu.Item key={item.key ?? i} disabled={item.disabled} onSelect={item.onClick}
                className={cn(
                  "flex cursor-pointer select-none items-center gap-2 px-2 py-[7px] text-[12px] outline-none",
                  "data-[highlighted]:bg-inset",
                  item.danger ? "text-rose" : "text-ink",
                  item.disabled && "cursor-not-allowed opacity-40",
                )}>
                {item.icon}<span className="truncate">{item.label}</span>
              </DropdownMenu.Item>
            ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/* --------------------------------------------------------- modal / drawer */
export function Modal({ title, subtitle, children, footer, onClose, wide, open = true }: {
  title: React.ReactNode; subtitle?: React.ReactNode; children: React.ReactNode;
  footer?: React.ReactNode; onClose: () => void; wide?: boolean; open?: boolean;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={(v) => { if (!v) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[100] bg-[#0b0c0e]/55 backdrop-blur-[2px]" />
        <Dialog.Content
          className={cn(
            "fixed left-1/2 top-1/2 z-[101] flex max-h-[88vh] w-[min(94vw,560px)] -translate-x-1/2 -translate-y-1/2 flex-col border border-line-strong bg-panel shadow-2xl",
            wide && "w-[min(94vw,920px)]",
          )}>
          <div className="flex items-start gap-3 border-b border-line px-5 py-4">
            <div className="min-w-0">
              <Dialog.Title className="text-[15px] font-semibold">{title}</Dialog.Title>
              {subtitle ? <Dialog.Description className="mt-1 text-[11.5px] text-muted">{subtitle}</Dialog.Description> : null}
            </div>
            <button onClick={onClose} aria-label="Close dialog" className="ml-auto text-faint hover:text-ink"><X size={16} /></button>
          </div>
          <div className="flex-1 overflow-auto px-5 py-4">{children}</div>
          {footer ? <div className="flex justify-end gap-2 border-t border-line px-5 py-3">{footer}</div> : null}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function Drawer({ title, subtitle, children, onClose, width = "480px" }: {
  title: React.ReactNode; subtitle?: React.ReactNode; children: React.ReactNode; onClose: () => void; width?: string;
}) {
  return (
    <Dialog.Root open onOpenChange={(v) => { if (!v) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[100] bg-[#0b0c0e]/45 backdrop-blur-[1px]" />
        <Dialog.Content style={{ width }}
          className="fixed inset-y-0 right-0 z-[101] flex max-w-[96vw] flex-col border-l border-line-strong bg-panel shadow-2xl">
          <div className="flex items-start gap-3 border-b border-line px-5 py-4">
            <div className="min-w-0">
              <Dialog.Title className="truncate text-[14px] font-semibold">{title}</Dialog.Title>
              {subtitle ? <Dialog.Description className="mt-1 text-[11.5px] text-muted">{subtitle}</Dialog.Description> : null}
            </div>
            <button onClick={onClose} aria-label="Close panel" className="ml-auto text-faint hover:text-ink"><X size={16} /></button>
          </div>
          <div className="flex-1 overflow-auto px-5 py-4">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function ConfirmDialog({ title, action, target, consequences, confirmLabel = "Confirm", danger = true, busy, onConfirm, onClose }: {
  title: string; action: string; target: string; consequences: string; confirmLabel?: string;
  danger?: boolean; busy?: boolean; onConfirm: () => void; onClose: () => void;
}) {
  return (
    <Modal title={title} onClose={onClose} footer={<>
      <Button onClick={onClose} disabled={busy}>Cancel</Button>
      <Button variant={danger ? "danger" : "signal"} onClick={onConfirm} loading={busy}>{confirmLabel}</Button>
    </>}>
      <div className="flex gap-3">
        <span className="grid h-9 w-9 shrink-0 place-items-center bg-rose-soft text-rose"><AlertTriangle size={17} /></span>
        <div className="min-w-0 text-[12.5px]">
          <p className="m-0">You are about to <strong>{action}</strong> <span className="font-mono text-[11.5px]">{target}</span>.</p>
          <p className="mt-2 text-muted">{consequences}</p>
        </div>
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ table */
export type Column<T> = {
  key: string;
  label: React.ReactNode;
  render?: (row: T) => React.ReactNode;
  get?: (row: T) => unknown;
  sortable?: boolean;
  align?: "left" | "right";
  width?: string;
  className?: string;
};

export function DataTable<T>({ columns, rows, rowKey, onRow, empty, pageSize = 12, initialSort, dense }: {
  columns: Column<T>[]; rows: T[]; rowKey: (row: T) => string;
  onRow?: (row: T) => void; empty?: React.ReactNode; pageSize?: number;
  initialSort?: { key: string; dir: "asc" | "desc" }; dense?: boolean;
}) {
  const [sort, setSort] = React.useState<{ key: string; dir: "asc" | "desc" } | null>(initialSort ?? null);
  const [page, setPage] = React.useState(0);

  const sorted = React.useMemo(() => {
    if (!sort) return rows;
    const col = columns.find((c) => c.key === sort.key);
    if (!col) return rows;
    const value = (row: T) => (col.get ? col.get(row) : (row as any)[col.key]);
    return [...rows].sort((a, b) => {
      const av = value(a); const bv = value(b);
      if (av === bv) return 0;
      if (av === null || av === undefined) return 1;
      if (bv === null || bv === undefined) return -1;
      const cmp = typeof av === "number" && typeof bv === "number" ? av - bv : String(av).localeCompare(String(bv));
      return sort.dir === "asc" ? cmp : -cmp;
    });
  }, [rows, sort, columns]);

  const pages = Math.max(1, Math.ceil(sorted.length / pageSize));
  const current = Math.min(page, pages - 1);
  const slice = sorted.slice(current * pageSize, current * pageSize + pageSize);

  const toggle = (col: Column<T>) => {
    if (col.sortable === false) return;
    setSort((prev) => prev?.key === col.key
      ? { key: col.key, dir: prev.dir === "asc" ? "desc" : "asc" }
      : { key: col.key, dir: "asc" });
  };

  return (
    <div className="min-w-0">
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-[12px]">
          <thead>
            <tr className="border-b border-line bg-inset/60">
              {columns.map((col) => (
                <th key={col.key} style={{ width: col.width }}
                  className={cn("whitespace-nowrap px-3 py-2 text-left text-[10px] font-semibold uppercase tracking-[0.08em] text-faint",
                    col.align === "right" && "text-right", col.sortable !== false && "cursor-pointer select-none hover:text-ink", col.className)}
                  onClick={() => toggle(col)} aria-sort={sort?.key === col.key ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}>
                  <span className="inline-flex items-center gap-1">
                    {col.label}
                    {col.sortable !== false ? (sort?.key === col.key ? (sort.dir === "asc" ? <ArrowUp size={11} /> : <ArrowDown size={11} />) : <ChevronsUpDown size={10} className="opacity-40" />) : null}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {slice.map((row) => (
              <tr key={rowKey(row)}
                onClick={onRow ? () => onRow(row) : undefined}
                className={cn("border-b border-line last:border-0", onRow && "cursor-pointer hover:bg-inset/70")}>
                {columns.map((col) => (
                  <td key={col.key} className={cn(dense ? "px-3 py-1.5" : "px-3 py-2.5", col.align === "right" && "text-right", col.className)}>
                    {col.render ? col.render(row) : String((row as any)[col.key] ?? "—")}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {!slice.length ? <div className="border-t border-line">{empty ?? <EmptyState title="Nothing here" />}</div> : null}
      </div>
      {sorted.length > pageSize ? (
        <div className="flex items-center justify-between gap-3 border-t border-line px-3 py-2 text-[11px] text-faint">
          <span className="font-mono">{current * pageSize + 1}–{Math.min(sorted.length, (current + 1) * pageSize)} of {sorted.length}</span>
          <div className="flex items-center gap-1">
            <Button size="icon-sm" variant="ghost" disabled={current === 0} onClick={() => setPage(current - 1)} aria-label="Previous page"><ChevronLeft size={14} /></Button>
            <span className="font-mono">{current + 1}/{pages}</span>
            <Button size="icon-sm" variant="ghost" disabled={current >= pages - 1} onClick={() => setPage(current + 1)} aria-label="Next page"><ChevronRight size={14} /></Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/* --------------------------------------------------------------- displays */
export function KV({ rows, columns = 1 }: { rows: [React.ReactNode, React.ReactNode][]; columns?: 1 | 2 }) {
  return (
    <dl className={cn("m-0 grid gap-x-6 gap-y-3", columns === 2 ? "grid-cols-1 sm:grid-cols-2" : "grid-cols-1")}>
      {rows.map(([key, value], i) => (
        <div key={i} className="min-w-0">
          <dt className="eyebrow leading-none">{key}</dt>
          <dd className="m-0 mt-1.5 break-words text-[12px]">{value === null || value === undefined || value === "" ? "—" : value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function ProgressBar({ value = 0, tone = "accent", label }: { value?: number; tone?: Tone; label?: string }) {
  const pct = Math.max(0, Math.min(100, Number(value) || 0));
  return (
    <div className="flex items-center gap-2" aria-label={label} role="group">
      <div className="h-1.5 flex-1 overflow-hidden bg-inset">
        <div className={cn("h-full transition-[width] duration-500", DOTS[tone])} style={{ width: `${pct}%` }} />
      </div>
      {label ? <span className="shrink-0 font-mono text-[10.5px] text-muted">{pct}%</span> : null}
    </div>
  );
}

const AVATAR_TONES = ["bg-signal-soft text-signal", "bg-forest-soft text-forest", "bg-sky-soft text-sky", "bg-amber-soft text-amber", "bg-rose-soft text-rose"];
export function Avatar({ name, size = 26, index = 0, className }: { name: string; size?: number; index?: number; className?: string }) {
  const initials = (name || "?").split(/[\s_-]+/).filter(Boolean).slice(0, 2).map((p) => p[0]?.toUpperCase()).join("");
  return (
    <span className={cn("inline-grid shrink-0 place-items-center rounded-full border border-line font-mono text-[9.5px] font-medium", AVATAR_TONES[index % AVATAR_TONES.length], className)}
      style={{ width: size, height: size }} title={name} aria-hidden="true">
      {initials || "?"}
    </span>
  );
}

export function AvatarGroup({ items, max = 6 }: { items: { id?: string; name: string }[]; max?: number }) {
  const shown = items.slice(0, max);
  return (
    <div className="flex items-center">
      {shown.map((item, i) => (
        <Avatar key={item.id ?? item.name} name={item.name} index={i} className={i ? "-ml-1.5 ring-2 ring-surface" : ""} />
      ))}
      {items.length > max ? <span className="-ml-1.5 grid h-[26px] w-[26px] place-items-center rounded-full border border-line bg-inset font-mono text-[9px] text-muted ring-2 ring-surface">+{items.length - max}</span> : null}
    </div>
  );
}

export function ActivityTimeline({ items, emptyLabel = "No activity recorded yet" }: { items: any[]; emptyLabel?: string }) {
  if (!items?.length) return <EmptyState icon={<Inbox size={16} />} title={emptyLabel} />;
  return (
    <ol className="relative m-0 list-none space-y-0 p-0">
      {items.map((item, i) => (
        <li key={item.id ?? item.seq ?? i} className="relative flex gap-3 pb-3.5 last:pb-0">
          {i < items.length - 1 ? <span className="absolute left-[3px] top-3 bottom-0 w-px bg-line" aria-hidden /> : null}
          <span className={cn("relative z-[1] mt-1.5 h-[7px] w-[7px] shrink-0 rounded-full",
            item.type && /fail|error|block|critical/.test(item.type) ? "bg-rose"
              : item.type && /complete|success|approve|publish|final/.test(item.type) ? "bg-forest"
                : item.type && /decision|escalat/.test(item.type) ? "bg-amber" : "bg-sky")} aria-hidden />
          <div className="min-w-0 flex-1">
            <p className="m-0 text-[12px] leading-snug">{item.summary ?? item.message ?? item.type ?? "Event"}</p>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 font-mono text-[10px] text-faint">
              <span>{item.type ?? "activity"}</span>
              {item.agent_name ? <span>· {item.agent_name}</span> : null}
              {item.created_at ? <span>· {new Date(item.created_at).toLocaleString()}</span> : null}
            </div>
          </div>
        </li>
      ))}
    </ol>
  );
}

export function EmptyState({ title, hint, icon, action }: {
  title: React.ReactNode; hint?: React.ReactNode; icon?: React.ReactNode; action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-4 py-10 text-center">
      <span className="grid h-9 w-9 place-items-center rounded-full border border-line bg-inset text-faint">
        {icon ?? <FileText size={15} />}
      </span>
      <strong className="text-[12.5px] font-semibold">{title}</strong>
      {hint ? <p className="m-0 max-w-[320px] text-[11.5px] leading-relaxed text-muted">{hint}</p> : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  );
}

export function LoadingState({ rows = 5, label = "Loading" }: { rows?: number; label?: string }) {
  return (
    <div role="status" aria-live="polite" aria-label={label} className="space-y-2">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="relative h-9 overflow-hidden border border-line bg-surface sweep" />
      ))}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message?: string | null; onRetry?: () => void }) {
  return (
    <div className="flex items-start gap-3 border border-rose/40 bg-rose-soft px-3.5 py-3 text-rose">
      <AlertTriangle size={15} className="mt-0.5 shrink-0" />
      <div className="min-w-0 flex-1">
        <strong className="block text-[11px] font-semibold uppercase tracking-[0.08em]">Request failed</strong>
        <p className="m-0 mt-1 break-words text-[11.5px] leading-relaxed text-ink">{message || "Unknown error"}</p>
      </div>
      {onRetry ? <Button size="sm" variant="outline" onClick={onRetry}>Retry</Button> : null}
    </div>
  );
}

export function PageHeader({ eyebrow, title, description, actions }: {
  eyebrow?: React.ReactNode; title: React.ReactNode; description?: React.ReactNode; actions?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow ? <div className="eyebrow">{eyebrow}</div> : null}
        <h1 className="serif mt-1.5 break-words text-[32px] leading-[1.05] sm:text-[38px]">{title}</h1>
        {description ? <p className="mt-2 max-w-[760px] break-words text-[12px] leading-relaxed text-muted">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function CheckMark({ ok }: { ok: boolean }) {
  return ok
    ? <Check size={14} className="text-forest" aria-label="pass" />
    : <X size={14} className="text-rose" aria-label="fail" />;
}
