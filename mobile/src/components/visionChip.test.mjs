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
  assert.deepEqual(visionChip(det()), { label: "Vision OK", tone: "ok" });
});

test("possible pothole (candidate)", () => {
  assert.deepEqual(visionChip(det({ state: "candidate", action: "slow" })), { label: "Possible pothole", tone: "warn" });
});

test("pothole confirmed", () => {
  assert.deepEqual(visionChip(det({ state: "confirmed", action: "stop" })), { label: "Pothole confirmed", tone: "danger" });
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
