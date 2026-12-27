// Run with: npm test   (Node's built-in test runner; no extra dependency)
import assert from "node:assert/strict";
import { test } from "node:test";

import { visionChip } from "./visionChip.ts";

const det = (over) => ({ name: "yolo11n-ncnn", active: true, reports: 0, state: "clear", action: "cruise", reason: "clear", fps: 7.5, ...over });

test("no detector info (old car software) shows no chip", () => {
  assert.equal(visionChip(undefined), null);
});

test("detector off", () => {
  assert.deepEqual(visionChip(det({ active: false, state: "off", name: "none" })), { label: "Vision off", tone: "muted" });
});

test("clear road", () => {
  assert.deepEqual(visionChip(det()), { label: "Vision OK · 7.5 fps", tone: "ok" });
});

test("possible pothole (candidate)", () => {
  assert.deepEqual(visionChip(det({ state: "candidate", action: "slow" })), { label: "Possible pothole · 7.5 fps", tone: "warn" });
});

test("pothole confirmed", () => {
  assert.deepEqual(visionChip(det({ state: "confirmed", action: "stop" })), { label: "Pothole confirmed · 7.5 fps", tone: "danger" });
});

test("detector error", () => {
  assert.deepEqual(visionChip(det({ state: "error", action: "stop", reason: "vision error: RuntimeError: x" })),
    { label: "Vision error", tone: "danger" });
});

test("detector stalled is told apart from a plain error", () => {
  assert.deepEqual(visionChip(det({ state: "error", action: "stop", reason: "vision stalled: detector not responding for 1.0 s" })),
    { label: "Vision stalled", tone: "danger" });
});

test("active detector that has not produced a state yet is starting, not OK", () => {
  assert.deepEqual(visionChip(det({ state: "off", action: null })), { label: "Vision starting", tone: "muted" });
});

test("an unknown state never looks healthy", () => {
  assert.deepEqual(visionChip(det({ state: "weird" })), { label: "Vision starting", tone: "muted" });
});

test("the FPS is shown with one decimal, and left out when unknown or zero", () => {
  assert.equal(visionChip(det({ fps: 7.94 })).label, "Vision OK · 7.9 fps");
  assert.equal(visionChip(det({ fps: undefined })).label, "Vision OK");
  assert.equal(visionChip(det({ fps: 0 })).label, "Vision OK");
  assert.equal(visionChip(det({ fps: NaN })).label, "Vision OK");
});

test("the FPS is not shown for a detector that is off, stalled or in error", () => {
  assert.equal(visionChip(det({ active: false, state: "off" })).label, "Vision off");
  assert.equal(visionChip(det({ state: "error", reason: "vision error: x" })).label, "Vision error");
});
