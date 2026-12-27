// Possible duplicates on the review page: groups of reports that are probably the same pothole.
// Loaded after review.js (uses its $, boxStyle, state, load). Server text is written with textContent only.
const dups = { groups: [], total: 0, busy: false, seq: 0 };

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function dupItem(item) {
  const box = el("div", "dupitem");
  const shot = el("div", "dupshot");
  const img = document.createElement("img");
  img.alt = `Photo of #${item.id}`;
  const bbox = el("div", "bbox");
  bbox.hidden = true;
  const none = el("div", "nophoto", "Photo unavailable");
  none.hidden = !!item.image_url;
  if (item.image_url) {
    img.onload = () => {
      const s = boxStyle(item.bbox, img.naturalWidth, img.naturalHeight);
      if (!s) return;
      Object.assign(bbox.style, { left: `${s.left}%`, top: `${s.top}%`, width: `${s.width}%`, height: `${s.height}%` });
      bbox.hidden = false;
    };
    img.onerror = () => { img.removeAttribute("src"); none.hidden = false; };
    img.src = item.image_url;
  }
  shot.append(img, bbox, none);
  const cap = el("div", "dupcap");
  const conf = item.confidence != null ? ` · ${Math.round(item.confidence * 100)} %` : "";
  const dist = item.distance_m != null ? ` · ${Math.round(item.distance_m * 100)} cm ahead` : "";
  cap.append(el("div", null, `#${item.id}${conf}${dist}`),
             el("div", null, item.address || item.road || "no address yet"),
             el("div", null, fmt.date(item.created_at)));
  box.append(shot, cap);
  return box;
}

function dupGroup(g) {
  const card = el("div", "dupgroup");
  card.append(el("div", "duphead", `${g.items.length} reports, all within ${g.spread_m} m of one spot`));
  const row = el("div", "dupitems");
  g.items.forEach((i) => row.append(dupItem(i)));
  const actions = el("div", "dupactions");
  const total = g.items.reduce((n, i) => n + (i.reports || 1), 0);      // an item may already be a merged group
  const merge = el("button", "btn primary merge", total > g.items.length ? `Merge into one pothole (${total} reports)` : `Merge ${g.items.length} reports`);
  const dismiss = el("button", "btn dismiss", "Different potholes");
  merge.type = dismiss.type = "button";
  merge.addEventListener("click", () => dupAct(() => API.merge(g.ids)));
  dismiss.addEventListener("click", () => dupAct(() => API.dismiss(g.ids)));
  actions.append(merge, dismiss);
  card.append(row, actions);
  return card;
}

function showDupError(message) {
  $("dups-error").textContent = message;
  $("dups-error").hidden = !message;
}

function renderDups() {
  const list = $("dups-list");
  list.textContent = "";
  dups.groups.forEach((g) => list.append(dupGroup(g)));
  $("dups").hidden = dups.groups.length === 0;
  $("dups-count").textContent = dups.total ? `${fmt.num(dups.total)} to check` : "";
}

async function loadDups() {
  const seq = ++dups.seq;
  const r = await API.duplicates({ limit: 20 });
  if (seq !== dups.seq) return;                 // a newer request was started meanwhile: its answer wins, not this one
  dups.groups = r.groups;
  dups.total = r.total;
  renderDups();
}

function setDupButtons(disabled) {
  document.querySelectorAll(".dupgroup button").forEach((b) => { b.disabled = disabled; });
}

async function dupAct(action) {
  if (dups.busy) return;
  dups.busy = true;
  setDupButtons(true);
  try {
    try {
      await action();
    } catch (e) {
      // 4xx: the server refused, nothing changed (a report may have been rejected or deleted since this list was drawn).
      // No status = timeout or network error: the server may have saved it before the answer was lost.
      const refused = e.status >= 400 && e.status < 500;
      showDupError(refused ? `Could not save (${e.message}). Nothing was changed; the list was refreshed.`
                           : `No answer from the server (${e.message}). It may or may not have saved; the list was refreshed.`);
      try { await loadDups(); } catch (e2) { /* the message above already says the state is unclear */ }
      return;
    }
    showDupError("");
    try {
      await loadDups();
    } catch (e) {                                              // the action IS saved; only the refresh failed
      showDupError(`Saved. Could not refresh the list (${e.message}).`);
    }
    for (let i = 0; i < 50 && state.busy; i++) await new Promise((r) => setTimeout(r, 100));   // let a running decision finish
    load().catch(() => {});                                    // merged reports leave the review queue
  } finally {
    dups.busy = false;
    setDupButtons(false);
  }
}

loadDups().catch(() => {});
setInterval(() => { if (!dups.busy) loadDups().catch(() => {}); }, 30000);
