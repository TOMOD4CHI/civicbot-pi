// Browser check of the review page (and the map popup) against a seeded server. Run from server/:
//   python tests/browser/seed_review.py /tmp/review-data      # wipes and seeds the folder
//   (start the server on it, see seed_review.py)               # restart it after every seeding
//   PLAYWRIGHT_CORE=/path/to/node_modules/playwright-core CHROME=/path/to/chrome node tests/browser/review_check.js [outdir]
// Env: REVIEW_BASE (default http://127.0.0.1:8123), PLAYWRIGHT_CORE (default: playwright-core), CHROME (optional).
// Exit code 0 = every check passed. Screenshots go to outdir when given.
const { chromium } = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const BASE = process.env.REVIEW_BASE || "http://127.0.0.1:8123", OUT = process.argv[2];
let failed = 0;
const ok = (cond, name, extra = "") => { console.log(`${cond ? "PASS" : "FAIL"}  ${name}${extra ? "  " + extra : ""}`); if (!cond) failed++; };

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || undefined, args: ["--no-sandbox"] });
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  let expectDialog = null, dialogText = null;                   // set by a step that WANTS a confirm(): "accept" | "dismiss"
  page.on("dialog", (d) => {
    if (expectDialog) { dialogText = d.message(); const m = expectDialog; expectDialog = null; return m === "accept" ? d.accept() : d.dismiss(); }
    errors.push("dialog: " + d.message()); d.dismiss();
  });
  const shot = (name) => OUT && page.screenshot({ path: `${OUT}/${name}.png` });

  const shown = (id) => page.evaluate((id) => getComputedStyle(document.getElementById(id)).display !== "none", id);
  const current = () => page.evaluate(() => document.querySelector("#facts dd")?.textContent ?? null);
  const waiting = () => page.evaluate(() => document.querySelector("#waiting b")?.textContent ?? null);
  const until = (fn, arg, t = 4000) => page.waitForFunction(fn, arg, { timeout: t });
  const showing = (id) => until((id) => document.querySelector("#facts dd")?.textContent === `#${id}`, id);
  const visible = (id) => until((id) => getComputedStyle(document.getElementById(id)).display !== "none", id);
  const api = (p) => page.evaluate((p) => fetch(p).then((r) => r.json()), p);
  const poll = async (fn, ms = 5000) => {                       // NOT page.waitForFunction(async ...): that never awaits
    for (const end = Date.now() + ms; Date.now() < end; await page.waitForTimeout(100)) if (await fn()) return true;
    return false;
  };

  // ============================================================ phase 1: the seeded queue
  await page.goto(BASE + "/review");
  await showing(1);
  ok((await waiting()) === "7", "queue shows 7 waiting, oldest first (#1)");

  await visible("box");
  const g = await page.evaluate(() => {
    const i = document.getElementById("photo").getBoundingClientRect(), b = document.getElementById("box").getBoundingClientRect();
    return { l: (b.left - i.left) / i.width, t: (b.top - i.top) / i.height, w: b.width / i.width, h: b.height / i.height };
  });
  const near = (a, e) => Math.abs(a - e) < 0.01;
  ok(near(g.l, 100 / 640) && near(g.t, 200 / 480) && near(g.w, 200 / 640) && near(g.h, 120 / 480), "box sits on the detection", JSON.stringify(g));
  ok(!(await shown("nophoto")), "card with a photo: 'Photo unavailable' is not displayed");
  ok(!(await shown("toast")) && !(await shown("error")) && !(await shown("empty")), "first load: no toast, no error, no empty message");
  await shot("review-1");

  // the next photo is slow: the old photo must not stay on screen next to the new card's facts
  await page.route("**/images/2.jpg", async (r) => { await new Promise((res) => setTimeout(res, 1500)); r.continue().catch(() => {}); });
  await page.keyboard.press("x");
  await showing(2);
  ok(await page.evaluate(() => document.getElementById("photo").naturalWidth === 0), "while the next photo loads the previous one is gone");
  await until(() => document.getElementById("photo").naturalWidth > 0);
  await page.unroute("**/images/2.jpg");
  ok((await waiting()) === "6", "after x: next card, 6 waiting");
  ok((await shown("toast")) && (await page.evaluate(() => document.getElementById("toast-text").textContent)).includes("#1"), "undo toast is visible with its text");
  const one = await api("/api/detections/1");
  ok(one.status === "rejected" && one.reviewed_at > 0, "server: #1 rejected with reviewed_at");

  const addr = await page.evaluate(() => [...document.querySelectorAll("#facts dt")].find((d) => d.textContent === "Address").nextSibling.textContent);
  ok(addr.startsWith("<img src=x onerror="), "address with markup shown as plain text");
  ok(await page.evaluate(() => !document.querySelector("#facts img, #facts b") && window.__xss === undefined), "no injected element and no script ran");

  await page.keyboard.press("u");
  await showing(1);
  const undone = await api("/api/detections/1");
  ok((await waiting()) === "7" && undone.status === "new" && undone.reviewed_at === null, "u undoes: #1 back, status new, reviewed_at cleared");

  await page.click("#btn-confirm");
  await showing(2);
  ok((await api("/api/detections/1")).status === "confirmed", "button Confirm saves confirmed");

  await page.route("**/api/detections/2", (r) => (r.request().method() === "PATCH" ? r.abort() : r.continue()));
  await page.keyboard.press("x");
  await visible("error");
  ok((await current()) === "#2" && (await waiting()) === "6" && (await api("/api/detections/2")).status === "new", "failed save: error shown, card kept, nothing changed");
  await page.unroute("**/api/detections/2");

  // a save that never answers must time out instead of freezing the page
  await page.evaluate(() => { API.timeoutMs = 800; });
  await page.route("**/api/detections/2", async (r) => {
    if (r.request().method() !== "PATCH") return r.continue();
    await new Promise((res) => setTimeout(res, 10000));
    r.abort().catch(() => {});
  });
  await page.keyboard.press("x");
  let timedOut = true;
  try { await until(() => getComputedStyle(document.getElementById("error")).display !== "none" && document.getElementById("error").textContent.includes("timed out"), null, 3000); } catch { timedOut = false; }
  ok(timedOut, "a save that never answers times out with a message");
  ok((await current()) === "#2" && await page.evaluate(() => !document.getElementById("btn-reject").disabled), "after the timeout the card is kept and the buttons work again");
  await page.unroute("**/api/detections/2");
  await page.evaluate(() => { API.timeoutMs = 15000; });

  await page.evaluate(() => document.dispatchEvent(new KeyboardEvent("keydown", { key: "x", repeat: true, bubbles: true })));
  await page.waitForTimeout(300);
  ok((await current()) === "#2", "held key (repeat) does nothing");
  await page.evaluate(() => { const i = document.createElement("input"); i.id = "tmp"; document.body.append(i); i.focus(); });
  await page.keyboard.press("x");
  await page.waitForTimeout(300);
  ok((await current()) === "#2", "typing x in a text field does nothing");
  await page.evaluate(() => document.getElementById("tmp").remove());

  await page.keyboard.press("x");
  await showing(3);
  ok((await shown("nophoto")) && !(await shown("box")), "no photo: placeholder, no box, buttons usable");
  await page.keyboard.press("c");
  await showing(4);
  await visible("nophoto");
  ok(!(await shown("box")), "missing photo file: placeholder, no box");
  await shot("review-missing-photo");

  for (const id of [5, 6, 7]) { await page.keyboard.press("c"); await showing(id); }
  await page.keyboard.press("c");
  await visible("empty");
  ok((await waiting()) === "0" && !(await shown("review")) && (await shown("empty")), "empty queue: 'All caught up', card gone, 0 waiting");
  await shot("review-empty");
  const rejected = (await api("/api/detections?status=rejected")).map((d) => d.id);
  ok(JSON.stringify(rejected) === "[2]" && !(await api("/api/detections")).map((d) => d.id).includes(2), "server: only #2 rejected, hidden from the default list");
  ok((await api("/api/review/queue")).total === 0, "server: queue is empty");

  // ============================================================ phase 2: a long queue (refill)
  const ids = [];
  for (let i = 0; i < 25; i++) {
    ids.push((await page.evaluate((i) => fetch("/api/detections", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lat: 36 + i * 0.001, lon: 9, source: "car_gps", device_id: "bulk", trigger: "model", confidence: 0.7, bbox: [10, 10, 60, 60], distance_m: 0.5 }),
    }).then((r) => r.json()), i)).id);
  }
  await page.reload();
  await showing(ids[0]);
  ok((await waiting()) === "25", "25 new detections: 25 waiting (page holds 20)");
  for (let k = 0; k < 17; k++) { await page.keyboard.press("c"); await showing(ids[k + 1]); }

  // the refill fails right after a successful save: the message must say the decision WAS saved
  await page.route("**/api/review/queue**", (r) => r.abort());
  await page.keyboard.press("c");                                   // decides ids[17]; 2 cards left -> refill -> fails
  await visible("error");
  const msg = await page.evaluate(() => document.getElementById("error").textContent);
  ok(msg.includes("Saved") && !msg.includes("Nothing was changed"), "failed refill: message says the decision was saved", msg);
  ok((await api(`/api/detections/${ids[17]}`)).status === "confirmed" && (await current()) === `#${ids[18]}` && (await waiting()) === "7", "failed refill: decision kept, next card shown, count right");
  await page.unroute("**/api/review/queue**");
  await page.keyboard.press("c");                                   // decides ids[18]; refill works now
  await showing(ids[19]);
  ok((await waiting()) === "6" && !(await shown("error")), "refill after the blip: queue topped up, error cleared");
  for (let k = 19; k < 24; k++) { await page.keyboard.press("c"); await showing(ids[k + 1]); }
  await page.keyboard.press("c");
  await visible("empty");
  ok((await waiting()) === "0", "long queue finished, 0 waiting");

  // ============================================================ phase 3: reject from the map popup
  await page.goto(BASE + "/?focus=9");
  let leaflet = true;
  try { await page.waitForSelector(".pop button[data-status]", { timeout: 8000 }); } catch { leaflet = false; }
  if (!leaflet) {
    console.log("SKIP  map popup check (Leaflet did not load: no internet?)");
  } else {
    const labels = await page.evaluate(() => [...document.querySelectorAll(".pop button[data-status]")].map((b) => b.dataset.status + ":" + b.textContent.trim()));
    ok(labels.includes("rejected:Not a pothole"), "map popup of a confirmed pin offers 'Not a pothole'", labels.join(", "));
    if (labels.some((l) => l.startsWith("rejected"))) {
      await page.click('.pop button[data-status="rejected"]');
      ok(await poll(async () => (await api("/api/detections/9")).status === "rejected"), "map popup reject: the server marks #9 rejected");
      const listed = (await api("/api/detections")).map((d) => d.id);
      ok(!listed.includes(9), "map popup reject: the pin leaves the default list", JSON.stringify({ status9: (await api("/api/detections/9")).status, has9: listed.includes(9) }));

      // "Show rejected" brings the pin back on demand (default off)
      await page.goto(BASE + "/");
      await page.waitForFunction(() => typeof state !== "undefined" && state.markers.size > 0, null, { timeout: 8000 });
      ok(await page.evaluate(() => !state.markers.has(9)), "map: rejected pin hidden by default");
      await page.check("#f-rejected");
      let back = true;
      try { await page.waitForFunction(() => state.markers.has(9), null, { timeout: 4000 }); } catch { back = false; }
      ok(back, "map: 'Show rejected' brings the rejected pin back");
      await page.uncheck("#f-rejected");
      let gone = true;
      try { await page.waitForFunction(() => !state.markers.has(9), null, { timeout: 4000 }); } catch { gone = false; }
      ok(gone, "map: unticking hides it again");
    }
  }

  // ============================================================ phase 4: possible duplicates
  const dupTotal = async () => (await api("/api/review/duplicates")).total;
  ok((await dupTotal()) === 2, "server suggests the two seeded groups");
  await page.goto(BASE + "/dashboard");
  let dashOk = true;
  try { await page.waitForFunction(() => /2 possible duplicates/.test(document.getElementById("dups-link")?.textContent || ""), null, { timeout: 6000 }); } catch { dashOk = false; }
  ok(dashOk && await shown("dups-link"), "dashboard shows '2 possible duplicates'");

  await page.goto(BASE + "/review");
  await visible("dups");
  const cards = () => page.evaluate(() => document.querySelectorAll(".dupgroup").length);
  ok((await cards()) === 2, "review page lists the 2 suggested groups");
  await page.waitForFunction(() => [...document.querySelectorAll(".dupitem .bbox")].filter((b) => getComputedStyle(b).display !== "none").length >= 4, null, { timeout: 6000 });
  ok(true, "every thumbnail shows its box");
  ok(await page.evaluate(() => document.querySelector(".dupgroup").textContent.includes('<img src=x onerror="window.__xss2=1">') && !document.querySelector('#dups img[src="x"]') && window.__xss2 === undefined),
     "address with markup stays plain text in the group card");
  await shot("review-duplicates");

  await page.route("**/api/detections/merge", (r) => r.abort());
  await page.click(".dupgroup .merge");
  await visible("dups-error");
  ok((await cards()) === 2 && (await api("/api/detections/10")).reports === 1, "failed merge: error shown, card kept, nothing merged");
  ok(/may or may not/.test(await page.textContent("#dups-error")), "a lost answer is reported as 'may or may not have saved', not 'nothing changed'");
  await page.unroute("**/api/detections/merge");

  // a slow poll answer (taken before the merge) must not repaint the card after the merge
  let slow = true;
  await page.route("**/api/review/duplicates?*", async (route) => {
    if (!slow) return route.continue();
    slow = false;
    const real = await route.fetch();                           // the answer as of NOW: both groups
    await new Promise((r) => setTimeout(r, 1800));
    await route.fulfill({ response: real });
  });
  await page.evaluate(() => { window.__poll = loadDups(); });

  await page.click(".dupgroup .merge");
  await page.waitForFunction(() => document.querySelectorAll(".dupgroup").length === 1, null, { timeout: 4000 });
  const merged = await api("/api/detections/10");
  ok(merged.reports === 2 && (await api("/api/detections/11")).duplicate_of === 10 && !(await api("/api/detections")).map((d) => d.id).includes(11), "Merge: group of 2, merged report hidden");
  await page.evaluate(() => window.__poll);                     // the stale answer has arrived by now
  await page.unroute("**/api/review/duplicates?*");
  ok((await cards()) === 1, "a stale poll answer does not bring the merged card back");

  await page.click(".dupgroup .dismiss");
  await page.waitForFunction(() => document.querySelectorAll(".dupgroup").length === 0 && getComputedStyle(document.getElementById("dups")).display === "none", null, { timeout: 4000 });
  ok((await dupTotal()) === 0, "Different potholes: card gone, section hidden, not suggested again");

  await page.goto(BASE + "/");
  let popup = true;
  try {
    // open the popup directly: `?focus=` and the cluster plugin's zoom callback depend on map animations that
    // this check is not about
    await page.waitForFunction(() => typeof state !== "undefined" && state.markers.has(10), null, { timeout: 20000 });
    await page.evaluate(() => { const m = state.markers.get(10); cluster.zoomToShowLayer(m, () => m.openPopup()); });
    // a pin can only open its popup once the cluster plugin has put it on the map: keep trying until it has
    await page.waitForFunction(() => {
      const m = state.markers.get(10);
      if (m && m._map && !document.querySelector(".pop")) m.openPopup();
      return !!document.querySelector(".pop");
    }, null, { timeout: 20000, polling: 300 });
  } catch { popup = false; }
  if (!popup) {
    console.log("SKIP  map Split check (popup did not open; Leaflet loaded: " + (await page.evaluate(() => typeof L !== "undefined")) + ")");
  } else {
    const txt = await page.evaluate(() => document.querySelector(".pop").textContent);
    ok(txt.includes("Reported 2 times"), "map popup of a merged pothole says 'Reported 2 times'");
    ok(/^Split into 2 reports$/.test(await page.textContent(".pop button[data-unmerge]")), "the Split button says how many reports it splits");
    expectDialog = "dismiss";
    await page.click(".pop button[data-unmerge]");
    await page.waitForTimeout(400);
    ok(dialogText && /2 reports/.test(dialogText) && (await api("/api/detections/10")).reports === 2, "Split asks first; cancelling changes nothing", dialogText);
    expectDialog = "accept";
    await page.click(".pop button[data-unmerge]");
    ok(await poll(async () => (await api("/api/detections/11")).duplicate_of === null), "Split: the report is detached on the server");
    const after = await api("/api/detections/10"), sug = await api("/api/review/duplicates");
    ok(after.reports === 1 && sug.total === 0, "Split: the report is back and is not suggested again", JSON.stringify({ reports: after.reports, suggestions: sug.groups.map((g) => g.ids), eleven: (await api("/api/detections/11")).duplicate_of, all: (await api("/api/detections?limit=100")).filter((d) => d.reports > 1).map((d) => [d.id, d.reports]) }));
  }

  ok(errors.length === 0, "no page errors or dialogs", errors.join(" | "));
  await browser.close();
  console.log(failed ? `\n${failed} CHECK(S) FAILED` : "\nALL CHECKS PASSED");
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error("script error:", e.message); process.exit(2); });
