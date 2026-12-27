// Possible duplicates on the review page: groups of reports that are probably the same pothole.
// Loaded after review.js (uses its $, boxStyle, state, load). Server text is written with textContent only.
const dups = { groups: [], total: 0, busy: false };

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
  card.append(el("div", "duphead", `${g.items.length} reports within ${g.spread_m} m of each other`));
  const row = el("div", "dupitems");
  g.items.forEach((i) => row.append(dupItem(i)));
  const actions = el("div", "dupactions");
  const merge = el("button", "btn primary merge", `Merge ${g.items.length} reports`);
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
  const r = await API.duplicates({ limit: 20 });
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
      showDupError(`Could not save (${e.message}). Nothing was changed; try again.`);
      return;
    }
    showDupError("");
    try {
      await loadDups();
    } catch (e) {                                              // the action IS saved; only the refresh failed
      showDupError(`Saved. Could not refresh the list (${e.message}).`);
    }
    if (!state.busy) load().catch(() => {});                   // merged reports leave the review queue
  } finally {
    dups.busy = false;
    setDupButtons(false);
  }
}

loadDups().catch(() => {});
setInterval(() => { if (!dups.busy) loadDups().catch(() => {}); }, 30000);
