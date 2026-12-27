// Review queue: confirm / reject the model's detections one at a time.
// Everything that comes from the server is written with textContent, never as HTML.
const $ = (id) => document.getElementById(id);

const PAGE = 20;
// version counts local changes (decide / undo): an older queue answer must never overwrite a newer state
const state = { items: [], total: 0, busy: false, last: null, toastTimer: null, version: 0 };

/** Position of a full-frame pixel box on the image, as CSS percentages (bbox is x1,y1,x2,y2 in image pixels). */
function boxStyle(bbox, w, h) {
  if (!bbox || bbox.length !== 4 || !w || !h) return null;
  const pct = (v, total) => Math.min(100, Math.max(0, (v / total) * 100));
  const x1 = pct(bbox[0], w), y1 = pct(bbox[1], h), x2 = pct(bbox[2], w), y2 = pct(bbox[3], h);
  return { left: x1, top: y1, width: Math.max(0, x2 - x1), height: Math.max(0, y2 - y1) };
}

function showError(message) {
  $("error").textContent = message;
  $("error").hidden = !message;
}

function renderCount() {
  const el = $("waiting");
  el.textContent = "";
  const b = document.createElement("b");
  b.textContent = fmt.num(state.total);
  el.append(b, " waiting for review");
}

function fact(dl, label, value) {
  const dt = document.createElement("dt");
  dt.textContent = label;
  const dd = document.createElement("dd");
  dd.textContent = value;
  dl.append(dt, dd);
}

function render() {
  renderCount();
  const item = state.items[0];
  $("empty").hidden = !!item;
  $("review").hidden = !item;
  if (!item) {
    // nothing on the page: either truly done, or more are waiting and could not be loaded (yet)
    $("empty").textContent = state.total > 0
      ? "More detections are waiting. Loading them…"
      : "All caught up. Nothing is waiting for review.";
    return;
  }

  const dl = $("facts");
  dl.textContent = "";
  fact(dl, "Detection", `#${item.id}`);
  fact(dl, "Confidence", item.confidence != null ? `${Math.round(item.confidence * 100)} %` : "–");
  fact(dl, "Distance", item.distance_m != null ? `${Math.round(item.distance_m * 100)} cm ahead` : "–");
  fact(dl, "Address", item.address || item.road || "–");
  fact(dl, "Detected", fmt.date(item.created_at));
  fact(dl, "Device", item.device_id || "–");

  const img = $("photo"), box = $("box"), nophoto = $("nophoto");
  box.hidden = true;
  nophoto.hidden = true;
  img.onload = img.onerror = null;
  if (!item.image_url) {
    img.removeAttribute("src");
    nophoto.hidden = false;
  } else {
    img.onload = () => {
      if (state.items[0] !== item) return;                      // a newer card replaced this one
      const s = boxStyle(item.bbox, img.naturalWidth, img.naturalHeight);
      if (!s) return;
      Object.assign(box.style, { left: `${s.left}%`, top: `${s.top}%`, width: `${s.width}%`, height: `${s.height}%` });
      box.hidden = false;
    };
    img.onerror = () => {
      if (state.items[0] !== item) return;
      img.removeAttribute("src");
      nophoto.hidden = false;
    };
    img.src = item.image_url;
  }
  const next = state.items[1];
  if (next && next.image_url) new Image().src = next.image_url;  // warm the cache for the next card
}

async function load() {
  const version = state.version;
  const r = await API.reviewQueue({ limit: PAGE });
  if (version !== state.version) return;                         // a decision or undo happened meanwhile
  state.items = r.items;
  state.total = r.total;
  showError("");
  render();
}

function setBusy(busy) {
  state.busy = busy;
  $("btn-confirm").disabled = busy;
  $("btn-reject").disabled = busy;
}

function showToast(text) {
  $("toast-text").textContent = text;
  $("toast").hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    $("toast").hidden = true;
    state.last = null;                                          // undo only works while it is visible
  }, 8000);
}

async function decide(status) {
  const item = state.items[0];
  if (!item || state.busy) return;
  setBusy(true);
  try {
    try {
      await API.setStatus(item.id, status);
    } catch (e) {
      if (e.status !== 404) {                                   // 404: deleted meanwhile, just move on
        showError(`Could not save the decision (${e.message}). Nothing was changed; try again.`);
        return;
      }
    }
    state.version++;
    state.items.shift();
    state.total = Math.max(0, state.total - 1);
    state.last = { item, status };
    showToast(status === "confirmed" ? `#${item.id} confirmed` : `#${item.id} marked as not a pothole`);
    showError("");
    render();
    if (state.items.length < 3 && state.total > state.items.length) {   // top the queue up
      try {
        await load();
      } catch (e) {                                             // the decision above IS saved; only the refill failed
        showError(`Saved. Could not load more cards (${e.message}); it will retry on the next decision.`);
      }
    }
  } finally {
    setBusy(false);
  }
}

async function undo() {
  const last = state.last;
  if (!last || state.busy) return;
  setBusy(true);
  try {
    await API.setStatus(last.item.id, "new");
    state.version++;
    state.items = [last.item, ...state.items.filter((i) => i.id !== last.item.id)];
    state.total += 1;
    state.last = null;
    $("toast").hidden = true;
    showError("");
    render();
  } catch (e) {
    showError(`Could not undo (${e.message}). Nothing was changed.`);
  } finally {
    setBusy(false);
  }
}

$("btn-confirm").addEventListener("click", () => decide("confirmed"));
$("btn-reject").addEventListener("click", () => decide("rejected"));
$("btn-undo").addEventListener("click", undo);

document.addEventListener("keydown", (e) => {
  if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target;
  if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
  const key = e.key.toLowerCase();
  if (key === "c") decide("confirmed");
  else if (key === "x") decide("rejected");
  else if (key === "u") undo();
});

load().catch((e) => {
  $("waiting").textContent = "";
  showError(`Cannot reach the server: ${e.message}`);
});
setInterval(() => {                                             // pick up new detections while the page sits empty
  if (!state.busy && state.items.length === 0) load().catch(() => {});
}, 30000);
