import test from "node:test";
import assert from "node:assert/strict";
import {
  getProjectAvailableActions, canPauseProject, canResumeProject, canDeleteProject,
  isTerminalProjectStatus, effectiveStatus,
} from "../src/utils/projectActions.js";

const project = (status, paused = false, extra = {}) => ({ status, paused, effective_status: paused ? "paused" : status, ...extra });

test("completed projects allow explicit deletion only", () => {
  const p = project("completed");
  assert.deepEqual(getProjectAvailableActions(p), ["delete"]);
  assert.equal(canPauseProject(p), false);
  assert.equal(canResumeProject(p), false);
  assert.equal(canDeleteProject(p), true);
  assert.equal(isTerminalProjectStatus("completed"), true);
  assert.equal(effectiveStatus(p), "completed");
});

test("active lifecycle stages allow pause only", () => {
  const stages = ["analysis", "architecture", "development", "qa", "security", "documentation", "deployment_prep", "release_review"];
  for (const stage of stages) {
    assert.deepEqual(getProjectAvailableActions(project(stage)), ["pause"], stage);
  }
});

test("legacy awaiting-approval statuses are no longer pausable", () => {
  assert.deepEqual(getProjectAvailableActions(project("awaiting_analysis_approval")), []);
  assert.deepEqual(getProjectAvailableActions(project("awaiting_architecture_approval")), []);
});

test("paused projects allow resume and delete", () => {
  const p = project("development", true);
  assert.deepEqual(getProjectAvailableActions(p), ["resume", "delete"]);
  assert.equal(canPauseProject(p), false);
  assert.equal(canDeleteProject(p), true);
});

test("paused completed projects still allow explicit deletion only", () => {
  const p = project("completed", true);
  assert.equal(canDeleteProject(p), true);
  assert.deepEqual(getProjectAvailableActions(p), ["delete"]);
});

test("draft projects allow deletion only", () => {
  assert.deepEqual(getProjectAvailableActions(project("draft")), ["delete"]);
  assert.deepEqual(getProjectAvailableActions(project("awaiting_requirements")), ["delete"]);
});

test("failed and cancelled projects retain no execution actions", () => {
  assert.deepEqual(getProjectAvailableActions(project("failed")), ["delete"]);
  assert.deepEqual(getProjectAvailableActions(project("cancelled")), ["delete"]);
});

test("terminal statuses are recognised", () => {
  assert.equal(isTerminalProjectStatus("completed"), true);
  assert.equal(isTerminalProjectStatus("failed"), true);
  assert.equal(isTerminalProjectStatus("cancelled"), true);
  assert.equal(isTerminalProjectStatus("development"), false);
});
