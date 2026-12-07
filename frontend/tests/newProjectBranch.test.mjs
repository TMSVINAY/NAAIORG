import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// Regression guard: creating a project from a GitHub repository must let the
// user pick the working branch during repository verification, and the chosen
// branch must be carried through to project creation.
const pageSource = readFileSync(
  fileURLToPath(new URL("../src/pages/NewProject.tsx", import.meta.url)),
  "utf8",
);
const apiSource = readFileSync(
  fileURLToPath(new URL("../src/lib/api.ts", import.meta.url)),
  "utf8",
);

test("verify request can carry a selected branch", () => {
  assert.match(apiSource, /export const verifyGitHubRepo = \(repository_url: string, branch\?: string \| null\)/);
  assert.match(apiSource, /branch \? \{ repository_url, branch \} : \{ repository_url \}/);
});

test("new project page exposes a working-branch selector after verification", () => {
  assert.match(pageSource, /Select/);
  assert.match(pageSource, /const \[branch, setBranch\] = useState/);
  assert.match(pageSource, /function selectBranch\(next: string\)/);
  assert.match(pageSource, /await verify\(next\)/);
  assert.match(pageSource, /Working branch/);
  assert.match(pageSource, /repo\.branches/);
});

test("selected branch is sent when creating the project", () => {
  assert.match(pageSource, /github_branch: branch \|\| repo\.selected_branch \|\| repo\.default_branch/);
});
