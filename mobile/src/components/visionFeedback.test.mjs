// Run with: npm test
import assert from "node:assert/strict";
import { test } from "node:test";

import { limitBanner, overlayToSend, reportDelta } from "./visionFeedback.ts";

// ---- a confirmed pothole = the car's report counter went up
test("the first status only sets the baseline", () => {
  assert.deepEqual(reportDelta(null, 5), { next: 5, fresh: false });
});

test("a higher count is a new confirmation, once", () => {
  assert.deepEqual(reportDelta(5, 6), { next: 6, fresh: true });
  assert.deepEqual(reportDelta(6, 6), { next: 6, fresh: false });
});

test("several reports between two polls are still one event", () => {
  assert.deepEqual(reportDelta(2, 5), { next: 5, fresh: true });
});

test("a lower count (the car restarted) resets the baseline without an event", () => {
  assert.deepEqual(reportDelta(9, 0), { next: 0, fresh: false });
  assert.deepEqual(reportDelta(0, 1), { next: 1, fresh: true });
});

test("a status without a count (old car software, or the car is gone) keeps the baseline and never fires", () => {
  assert.deepEqual(reportDelta(4, undefined), { next: 4, fresh: false });
  assert.deepEqual(reportDelta(null, undefined), { next: null, fresh: false });
  assert.deepEqual(reportDelta(4, NaN), { next: 4, fresh: false });
});

// ---- why is the car slow?
const drive = (over) => ({ left: 0, right: 0, moving: false, clients: 1, limit: 1, limit_reason: "", ...over });

test("full speed shows no banner", () => {
  assert.equal(limitBanner(drive()), null);
  assert.equal(limitBanner(drive({ limit: 1.0, limit_reason: "left over" })), null);
});

test("stopped by vision", () => {
  assert.deepEqual(limitBanner(drive({ limit: 0, limit_reason: "pothole ahead 0.4 m" })),
    { text: "Stopped by vision: pothole ahead 0.4 m", tone: "danger" });
});

test("slowed by vision, with the speed", () => {
  assert.deepEqual(limitBanner(drive({ limit: 0.5, limit_reason: "possible pothole" })),
    { text: "Slowed by vision to 50 %: possible pothole", tone: "warn" });
});

test("a missing reason does not leave a dangling colon", () => {
  assert.equal(limitBanner(drive({ limit: 0, limit_reason: "" })).text, "Stopped by vision");
  assert.equal(limitBanner(drive({ limit: 0.25 })).text, "Slowed by vision to 25 %");
});

test("old car software, or nonsense, shows nothing", () => {
  assert.equal(limitBanner(undefined), null);
  assert.equal(limitBanner({ left: 0, right: 0, moving: false, clients: 0 }), null);
  assert.equal(limitBanner(drive({ limit: NaN })), null);
  assert.equal(limitBanner(drive({ limit: 2 })), null);
});

test("the standing speed cap while cruising on a clear road is not a slowdown", () => {
  // calibrated car: SPEED_CAP / full-stick speed = 0.4 all the time; the detector says "cruise"
  assert.equal(limitBanner(drive({ limit: 0.4, limit_reason: "clear" }), "cruise"), null);
});

test("a real slowdown or stop still shows, whatever the cap", () => {
  assert.equal(limitBanner(drive({ limit: 0.2, limit_reason: "candidate in view" }), "slow").text,
    "Slowed by vision to 20 %: candidate in view");
  assert.equal(limitBanner(drive({ limit: 0, limit_reason: "vision error: x" }), "stop").tone, "danger");
});

test("without the detector's action (old car software) the limit alone decides", () => {
  assert.equal(limitBanner(drive({ limit: 0.5, limit_reason: "x" }), undefined).tone, "warn");
  assert.equal(limitBanner(drive({ limit: 0.5, limit_reason: "x" }), null).tone, "warn");
});

test("a negative limit counts as stopped", () => {
  assert.equal(limitBanner(drive({ limit: -1, limit_reason: "x" })).tone, "danger");
});

// ---- overlay switch: send only when the car differs from what the operator wants
test("nothing to send when the car already matches", () => {
  assert.equal(overlayToSend(true, { available: true, enabled: true }), null);
  assert.equal(overlayToSend(false, { available: true, enabled: false }), null);
});

test("send the wish when the car differs", () => {
  assert.equal(overlayToSend(false, { available: true, enabled: true }), false);
  assert.equal(overlayToSend(true, { available: true, enabled: false }), true);
});

test("never send to a car without an overlay or with old software", () => {
  assert.equal(overlayToSend(true, { available: false, enabled: false }), null);
  assert.equal(overlayToSend(false, undefined), null);
});
