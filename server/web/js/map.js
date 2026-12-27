// Interactive pothole map: detections, critical zones, live car marker.
const DEFAULT_CENTER = [37.2744, 9.8739];   // Bizerte

const state = { days: 30, firstFit: true, markers: new Map(), focusId: null };

const map = L.map("map", { zoomControl: true }).setView(DEFAULT_CENTER, 14);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
}).addTo(map);

const cluster = L.markerClusterGroup({ showCoverageOnHover: false, maxClusterRadius: 45 }).addTo(map);
const zonesLayer = L.layerGroup().addTo(map);
// Live car: a separate layer, never part of the pothole data.
const carLayer = L.layerGroup();
let carMarker = null;
let carAccuracy = null;

// ---------------------------------------------------------------- filters
const $ = (id) => document.getElementById(id);
document.querySelectorAll("#period button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("#period button").forEach((x) => x.classList.toggle("active", x === b));
    state.days = Number(b.dataset.days);
    state.firstFit = true;
    refresh();
  }));
["f-car", "f-phone", "f-fixed", "f-rejected"].forEach((id) => $(id).addEventListener("change", refresh));
$("l-zones").addEventListener("change", () => toggleLayer(zonesLayer, $("l-zones").checked));
$("l-car").addEventListener("change", () => toggleLayer(carLayer, $("l-car").checked));
toggleLayer(carLayer, $("l-car").checked);

function updateHalos() {
  document.getElementById("map").classList.toggle("zoomed-in", map.getZoom() >= 17);
}
map.on("zoomend", updateHalos);
updateHalos();

function toggleLayer(layer, on) {
  if (on) layer.addTo(map); else map.removeLayer(layer);
}

function query() {
  const q = {};
  if (state.days) q.since = Date.now() / 1000 - state.days * 86400;
  const car = $("f-car").checked, phone = $("f-phone").checked;
  if (car !== phone) q.source = car ? "car_gps" : "phone_gps";
  return { q, none: !car && !phone };
}

// ---------------------------------------------------------------- popups
function popupHtml(d) {
  const rows = [
    ["Detected", `${fmt.date(d.created_at)} <span style="color:var(--muted)">(${fmt.ago(d.created_at)})</span>`],
    ["Address", esc(d.address) || '<span style="color:var(--muted)">looking up…</span>'],
    ["Position", `${d.lat.toFixed(6)}, ${d.lon.toFixed(6)}`],
    ["Source", fmt.source(d.source) + (d.accuracy_m ? ` · ±${d.accuracy_m} m` : "")],
  ];
  if (d.sats != null) rows.push(["Satellites", `${d.sats}${d.hdop ? ` · HDOP ${d.hdop}` : ""}`]);
  rows.push(["Trigger", d.trigger === "model"
    ? `Model${d.confidence != null ? ` (${Math.round(d.confidence * 100)} %)` : ""}` : "Manual"]);
  if (d.distance_m != null) rows.push(["Seen at", `${Math.round(d.distance_m * 100)} cm ahead of the car`]);
  if (d.reports > 1) rows.push(["Reports", `Reported ${d.reports} times · last ${fmt.ago(d.last_seen_at)}`]);
  rows.push(["Status", `<span class="badge ${d.status}">${d.status}</span>`]);
  const actions = ["new", "confirmed", "fixed", "rejected"]
    .filter((s) => s !== d.status)
    .map((s) => `<button class="btn${s === "fixed" ? " primary" : s === "rejected" ? " danger" : ""}" data-id="${d.id}" data-status="${s}">${s === "rejected" ? "Not a pothole" : `Mark ${s}`}</button>`)
    .join("") + (d.reports > 1 ? `<button class="btn" data-id="${d.id}" data-unmerge="${d.reports}" title="Undo the merge: every report becomes its own pothole again">Split into ${d.reports} reports</button>` : "");
  return `<div class="pop">
    <h4>Pothole #${d.id}</h4>
    ${d.image_url ? `<a href="${d.image_url}" target="_blank" rel="noopener"><img src="${d.image_url}" alt="pothole #${d.id}"></a>` : ""}
    <table>${rows.map(([k, v]) => `<tr><td>${k}</td><td>${v}</td></tr>`).join("")}</table>
    <div class="actions">${actions}</div>
  </div>`;
}

map.on("popupopen", (e) => {
  e.popup.getElement().querySelectorAll("button[data-unmerge]").forEach((b) =>
    b.addEventListener("click", async () => {
      // one click undoes the whole group and the same suggestion will not come back, so ask first
      if (!confirm(`Split these ${b.dataset.unmerge} reports into separate potholes?\nThey will not be suggested as duplicates again.`)) return;
      b.disabled = true;
      try {
        await API.unmerge(b.dataset.id);
      } catch (err) {
        b.disabled = false;
        console.error(err);
        return;
      }
      map.closePopup();
      refresh();
    }));
  e.popup.getElement().querySelectorAll("button[data-status]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        await API.setStatus(b.dataset.id, b.dataset.status);
      } catch (err) {
        b.disabled = false;                                     // let the admin try again
        console.error(err);
        return;
      }
      map.closePopup();
      refresh();
    }));
});

// ---------------------------------------------------------------- data
async function refresh() {
  const { q, none } = query();
  try {
    const [dets, zones, rejected] = await Promise.all([
      none ? [] : API.detections(q),
      none ? [] : API.hotspots(q),
      none || !$("f-rejected").checked ? [] : API.detections({ ...q, status: "rejected" }),   // hidden by default
    ]);
    const shown = ($("f-fixed").checked ? dets : dets.filter((d) => d.status !== "fixed")).concat(rejected);
    drawDetections(shown);
    drawZones(zones);
    $("s-shown").textContent = fmt.num(shown.length);
    $("s-critical").textContent = fmt.num(zones.filter((z) => z.level === "critical").length);
    if (state.firstFit && shown.length) {
      map.fitBounds(L.latLngBounds(shown.map((d) => [d.lat, d.lon])).pad(0.15), { maxZoom: 16 });
      state.firstFit = false;
    }
    if (state.focusId && state.markers.has(state.focusId)) {
      const m = state.markers.get(state.focusId);
      cluster.zoomToShowLayer(m, () => m.openPopup());
      state.focusId = null;
    }
  } catch (e) {
    console.error(e);
  }
}

function drawDetections(dets) {
  const open = map._popup && map._popup.isOpen && map._popup.isOpen();
  if (open) return;   // don't yank a popup away while the user reads it
  cluster.clearLayers();
  state.markers.clear();
  for (const d of dets) {
    const icon = L.divIcon({ className: "", html: `<div class="pin ${d.status}"></div>`, iconSize: [16, 16] });
    const m = L.marker([d.lat, d.lon], { icon, title: `Pothole #${d.id}` }).bindPopup(popupHtml(d));
    state.markers.set(d.id, m);
    cluster.addLayer(m);
  }
}

function drawZones(zones) {
  zonesLayer.clearLayers();
  const list = $("zones");
  if (!zones.length) {
    list.innerHTML = '<div class="empty">No zone yet.</div>';
    return;
  }
  list.innerHTML = "";
  zones.forEach((z, i) => {
    const color = z.level === "critical" ? cssVar("--critical") : cssVar("--warning");
    const tip = `<b>${z.level === "critical" ? "Critical" : "Warning"} zone</b><br>
        ${z.count} potholes${z.road ? ` · ${esc(z.road)}` : ""}<br>
        ${fmt.date(z.first_at)} → ${fmt.date(z.last_at)}`;
    // Real-size circle when zoomed in, fixed-size halo when zoomed out (so zones stay visible).
    L.circle([z.lat, z.lon], {
      radius: z.radius_m, color, weight: 3, fillColor: color, fillOpacity: 0.15,
    }).bindTooltip(tip, { sticky: true }).addTo(zonesLayer);
    L.circleMarker([z.lat, z.lon], {
      radius: Math.min(16 + z.count * 1.5, 34), color, weight: 3, fillColor: color, fillOpacity: 0.12,
      className: "zone-halo", interactive: true,
    }).bindTooltip(tip, { sticky: true }).addTo(zonesLayer);

    const item = document.createElement("div");
    item.className = "zone-item";
    item.innerHTML = `<div class="count" style="background:${color}">${z.count}</div>
      <div><div>${esc(z.road || `Zone ${i + 1}`)}</div>
      <div class="meta">${z.level} · last ${fmt.ago(z.last_at)}</div></div>`;
    item.addEventListener("click", () => map.setView([z.lat, z.lon], 18));
    list.appendChild(item);
  });
}

// ---------------------------------------------------------------- live car
// Position comes from the car GPS, or from the driver's phone when the car has
// no fix (source = "phone_gps"). It is only shown, never stored as a pothole.
const CAR_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M5 11l1.5-4.5A2 2 0 0 1 8.4 5h7.2a2 2 0 0 1 1.9 1.5L19 11h.5a1.5 1.5 0 0 1 1.5 1.5V17a1 1 0 0 1-1 1h-1a2 2 0 0 1-4 0H9a2 2 0 0 1-4 0H4a1 1 0 0 1-1-1v-4.5A1.5 1.5 0 0 1 4.5 11zm2.1 0h9.8l-1.2-3.6a.6.6 0 0 0-.6-.4H8.9a.6.6 0 0 0-.6.4z"/></svg>';
const PHONE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M8 2h8a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm0 3v13h8V5zm4 14.2a.9.9 0 1 0 0 1.8.9.9 0 0 0 0-1.8z"/></svg>';

function carIcon(state, viaPhone) {
  const badge = viaPhone ? `<span class="car-src">${PHONE_SVG}</span>` : "";
  return L.divIcon({
    className: "",
    html: `<div class="car-icon ${state}">${CAR_SVG}${badge}</div>`,
    iconSize: [38, 38],
    iconAnchor: [19, 19],
  });
}

async function refreshCar() {
  try {
    const t = await API.telemetry();
    const online = !!t.online;
    const hasPos = t.lat != null && t.lon != null;
    const viaPhone = t.source === "phone_gps";
    const acc = t.accuracy_m ? ` ±${Math.round(t.accuracy_m)} m` : "";

    $("car-dot").classList.toggle("on", online);
    $("car-label").textContent = !online ? "Car offline"
      : !hasPos ? "Car online · no position"
      : viaPhone ? `Car online · phone GPS${acc}`
      : `Car online · car GPS · ${t.sats ?? 0} sats`;

    if (!hasPos) {                       // keep the last position, greyed out
      carMarker?.setIcon(carIcon("offline", false));
      if (carAccuracy) { carLayer.removeLayer(carAccuracy); carAccuracy = null; }
      return;
    }
    const pos = [t.lat, t.lon];
    const icon = carIcon(online ? (viaPhone ? "phone" : "live") : "offline", viaPhone);
    if (!carMarker) {
      carMarker = L.marker(pos, { icon, zIndexOffset: 1000, keyboard: false }).addTo(carLayer);
    } else {
      carMarker.setLatLng(pos).setIcon(icon);
    }
    carMarker.bindTooltip(
      `<b>Pothole Pi car</b><br>${viaPhone ? `Position from the phone GPS${acc}` : `Car GPS · ${t.speed_kmh ?? 0} km/h`}` +
      `<br>Updated ${t.age_s}s ago`);

    // phone positions are less precise: show the accuracy radius
    if (viaPhone && t.accuracy_m) {
      if (!carAccuracy) {
        carAccuracy = L.circle(pos, {
          radius: t.accuracy_m, color: cssVar("--info"), weight: 1, dashArray: "4 4",
          fillOpacity: 0.08, interactive: false,
        }).addTo(carLayer);
      } else {
        carAccuracy.setLatLng(pos).setRadius(t.accuracy_m);
      }
    } else if (carAccuracy) {
      carLayer.removeLayer(carAccuracy);
      carAccuracy = null;
    }
  } catch (e) {
    console.error(e);
  }
}

// ---------------------------------------------------------------- start
(async () => {
  try {
    const st = await API.stats();
    $("legend-critical").textContent = `Critical zone (≥ ${st.config.critical_min} within ${st.config.hotspot_radius_m} m)`;
    $("legend-warning").textContent = `Warning zone (≥ ${st.config.warning_min})`;
  } catch (e) { /* legend keeps its default text */ }
  const focus = new URLSearchParams(location.search).get("focus");
  if (focus) { state.focusId = Number(focus); state.days = 0; document.querySelector('#period [data-days="0"]').click(); }
  else refresh();
  refreshCar();
  setInterval(refresh, 10000);
  setInterval(refreshCar, 2000);
})();
