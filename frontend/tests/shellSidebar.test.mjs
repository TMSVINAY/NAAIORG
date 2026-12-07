import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// Regression guard for the sidebar toggle: the shell must expose exactly one
// expand/collapse control, and it must live in the sticky main header.
const shellSource = readFileSync(
  fileURLToPath(new URL("../src/components/shell.tsx", import.meta.url)),
  "utf8",
);

const railSource = shellSource.slice(
  shellSource.indexOf("function Rail("),
  shellSource.indexOf("/* ----------------------------------------------------------------- header */"),
);
const headerSource = shellSource.slice(
  shellSource.indexOf("function Header("),
  shellSource.indexOf("/* ------------------------------------------------------------------- page */"),
);

test("shell has exactly one toggle control and it is in the header", () => {
  const toggles = shellSource.match(/onClick=\{onToggleSidebar\}/g) || [];
  assert.equal(toggles.length, 1);
  assert.match(headerSource, /onClick=\{onToggleSidebar\}/);
  assert.match(headerSource, /aria-expanded=\{!collapsed\}/);
  assert.match(headerSource, /aria-controls="app-sidebar"/);
});

test("sidebar itself has no toggle control", () => {
  assert.doesNotMatch(railSource, /onToggle/);
  assert.doesNotMatch(railSource, /Expand sidebar|Collapse sidebar/);
  assert.doesNotMatch(railSource, /PanelLeftOpen|PanelLeftClose/);
});

test("header and sidebar are sticky/fixed and only the page scrolls", () => {
  assert.match(headerSource, /sticky top-0/);
  assert.match(railSource, /sticky top-0/);
  assert.match(railSource, /h-screen/);
  const main = shellSource.match(/<main[^>]*className="([^"]+)"/);
  assert.ok(main, "main content element not found");
  assert.match(main[1], /overflow-y-auto/);
  assert.match(main[1], /min-h-0/);
  assert.match(main[1], /flex-1/);
});

test("sidebar state is shared by the shell", () => {
  assert.match(shellSource, /const \[collapsed, setCollapsed\] = React\.useState/);
  assert.match(shellSource, /<Rail collapsed=\{collapsed\}/);
  assert.match(shellSource, /onToggleSidebar=\{toggle\} collapsed=\{collapsed\}/);
  assert.match(shellSource, /id="app-sidebar"/);
});
