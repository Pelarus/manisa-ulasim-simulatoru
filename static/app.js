const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

function num(v) {
  const n = (typeof v === "string") ? parseFloat(v.replace(/,/g, ".")) : v;
  return Number.isFinite(n) ? n : 0;
}

function fmt(n, d) {
  const v = num(n);
  if (!Number.isFinite(v)) return "-";
  const maxD = (d == null) ? 1 : d;
  return v.toLocaleString("tr-TR", { maximumFractionDigits: maxD, minimumFractionDigits: 0 });
}

function fmt0(n) { return fmt(n, 0); }

function TR(s) { return String(s || "").toLocaleUpperCase("tr"); }

function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

function clone(v) { return JSON.parse(JSON.stringify(v)); }

function randomColor() {
  const h = Math.floor(Math.random() * 360);
  return "hsl(" + h + ", 70%, 45%)";
}

function toast(msg, type) {
  const el = document.createElement("div");
  el.className = "toast" + (type === "ok" ? " ok" : type === "warn" ? "" : " err");
  el.textContent = msg;
  $("#toastWrap").appendChild(el);
  setTimeout(() => el.remove(), 6500);
}

function overlayShow(msg) {
  $("#overlayMsg").textContent = msg || "Çalıştırılıyor...";
  $("#overlay").classList.remove("hidden");
}

function overlayHide() {
  $("#overlay").classList.add("hidden");
}

async function api(url, options) {
  let res;
  try {
    res = await fetch(url, options);
  } catch (e) {
    throw new Error("Sunucuya ulaşılamadı (" + e.message + ")");
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* gövde yok */ }
  if (!res.ok) {
    const msg = data && data.error ? data.error : "İstek başarısız (HTTP " + res.status + ")";
    throw new Error(msg);
  }
  return data;
}

function apiGet(url) { return api(url); }

function apiPost(url, body) {
  return api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

const state = {
  meta: null,
  stops: {},
  stopsArr: [],
  lines: [],
  report: null,
  scenarios: [],
  scenario: "base",
  result: null,
  prevResult: null,
  selectedLineId: null,
  optResult: null,
  editor: {
    active: false,
    editingExisting: false,
    originalId: null,
    autoReverse: false,
    dir: "G",
    line: null,
  },
  anim: { idx: 0, playing: false, timer: null, speed: 250 },
};

let map = null;
let stopLayer = null;
let lineLayer = null;
let analysisLayer = null;
let unservedLayer = null;
let busLayer = null;
let editorLayer = null;
let animQueueLayer = null;

const stopMarkers = {};
let linePolys = {};

const SOURCE_LABELS = {
  master: "Ana durak listesi",
  montaj: "Montaj listesinden eklendi",
  guzergah: "Güzergah verisinden eklendi",
  hat: "Hat verisinden oluşturuldu",
  osm: "OpenStreetMap",
};

const SHORT_PERIODS = ["Sabah erk.", "Sabah zirve", "Gün içi", "Akşam zirve", "Gece"];

function initMap() {
  const center = (state.meta && state.meta.center) || [38.614, 27.429];
  map = L.map("map", { preferCanvas: true, zoomControl: true }).setView(center, 12);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> katkıda bulunanlar',
  }).addTo(map);
  stopLayer = L.layerGroup().addTo(map);
  lineLayer = L.layerGroup().addTo(map);
  analysisLayer = L.layerGroup();
  unservedLayer = L.layerGroup();
  busLayer = L.layerGroup();
  editorLayer = L.layerGroup().addTo(map);
  animQueueLayer = L.layerGroup();
  const legend = $("#legend");
  legend.innerHTML =
    '<div class="lg-title">Ort. bekleme (dk)</div>' +
    '<div class="lg-row"><span class="lg-swatch" style="background:#16a34a"></span>&lt; 5</div>' +
    '<div class="lg-row"><span class="lg-swatch" style="background:#eab308"></span>5 – 10</div>' +
    '<div class="lg-row"><span class="lg-swatch" style="background:#ea8c00"></span>10 – 15</div>' +
    '<div class="lg-row"><span class="lg-swatch" style="background:#dc2626"></span>&gt; 15</div>';
  L.control.layers({}, {
    "Durak noktaları": stopLayer,
    "Hatlar": lineLayer,
    "Analiz katmanı": analysisLayer,
    "Karşılanamayan talep": unservedLayer,
    "Otobüsler": busLayer,
  }, { position: "topright", collapsed: false }).addTo(map);
  map.on("layeradd layerremove", (e) => {
    if (e.layer === analysisLayer) legend.classList.toggle("hidden", !map.hasLayer(analysisLayer));
  });
  map.on("click", () => {
    if (state.selectedLineId) { state.selectedLineId = null; renderLineList(); updateLineStyles(); }
  });
}

function servedStopIds() {
  const set = new Set();
  for (const l of state.lines) {
    if (!l.active || !l.directions) continue;
    for (const dir of ["G", "D"]) {
      if (!l.directions[dir]) continue;
      for (const sid of l.directions[dir]) set.add(sid);
    }
  }
  return set;
}

function linesForStop(sid) {
  const out = [];
  for (const l of state.lines) {
    if (!l.active || !l.directions) continue;
    const g = l.directions.G || [];
    const d = l.directions.D || [];
    if (g.includes(sid) || d.includes(sid)) out.push(l);
  }
  return out;
}

function stopStyle(s, served) {
  let stroke = "#ffffff";
  if (s.source === "montaj") stroke = "#22c55e";
  else if (s.source === "guzergah" || s.source === "hat") stroke = "#f97316";
  const fill = served ? "#143a8f" : "#9aa0a6";
  return { radius: s.shelter ? 5 : 3, color: stroke, weight: 1.4, stroke: true, fillColor: fill, fillOpacity: 0.92 };
}

function stopPopupHTML(sid) {
  const s = state.stops[sid];
  if (!s) return "";
  const lines = linesForStop(sid);
  const res = state.result && state.result.stops[sid];
  let h = "<b style=\"font-size:13px\">" + esc(s.name) + "</b><br>";
  h += "<span style=\"color:#6b7280\">No: " + esc(s.id) + "</span><br>";
  if (s.stop_code) h += "Durak kodu: " + esc(s.stop_code) + "<br>";
  h += "Kaynak: " + (SOURCE_LABELS[s.source] || esc(s.source)) + "<br>";
  if (s.shelter) {
    h += "Kapalı durak" +
      (s.shelter_date ? " · Tarih: " + esc(s.shelter_date) : "") +
      (s.shelter_type ? " · " + esc(s.shelter_type) : "") + "<br>";
  }
  if (lines.length) {
    h += "Hatlar: " + lines.map((l) =>
      "<span style=\"display:inline-block;width:10px;height:10px;border-radius:50%;background:" + esc(l.color || "#888") + "\"></span> " + esc(l.id)
    ).join(" · ") + "<br>";
  }
  if (res) {
    h += "<hr style=\"margin:5px 0\">";
    h += "Ort. bekleme: <b>" + fmt(res.avg_wait_min, 2) + " dk</b> · Maks. kuyruk: <b>" + fmt0(res.max_queue) + "</b><br>";
    h += "Biniş: " + fmt0(res.boardings) + (res.left_behind ? " · Binememe olayı: " + fmt0(res.left_behind) : "");
    h += "<br><i>Detay için durağa tıklayın (sağ panel).</i>";
  }
  return h;
}

function buildStops() {
  const served = servedStopIds();
  for (const s of state.stopsArr) {
    const m = L.circleMarker([s.lat, s.lon], stopStyle(s, served.has(s.id)));
    m.bindPopup(() => stopPopupHTML(s.id), { maxWidth: 320 });
    m._manulasPopup = true;
    m.on("click", () => onStopClick(s.id));
    m.addTo(stopLayer);
    stopMarkers[s.id] = m;
  }
}

function refreshStopStyles() {
  const served = servedStopIds();
  for (const s of state.stopsArr) {
    const m = stopMarkers[s.id];
    if (!m) continue;
    m.setStyle(stopStyle(s, served.has(s.id)));
  }
}

function setStopPopupsEnabled(enabled) {
  for (const s of state.stopsArr) {
    const m = stopMarkers[s.id];
    if (!m) continue;
    if (enabled) {
      if (!m._manulasPopup) {
        m.bindPopup(() => stopPopupHTML(s.id), { maxWidth: 320 });
        m._manulasPopup = true;
      }
    } else if (m._manulasPopup) {
      m.unbindPopup();
      m._manulasPopup = false;
    }
  }
}

function onStopClick(sid) {
  if (state.editor.active) {
    editorAppendStop(sid);
    return;
  }
  map.closePopup();
  const m = stopMarkers[sid];
  if (m) m.openPopup();
  openStopDetail(sid);
}

function buildLinePolys() {
  for (const lid in linePolys) {
    const pl = linePolys[lid];
    if (pl) { if (pl.G) pl.G.remove(); if (pl.D) pl.D.remove(); }
  }
  linePolys = {};
  for (const l of state.lines) {
    if (!l.active || !l.directions) continue;
    const lp = {};
    for (const dir of ["G", "D"]) {
      const ids = l.directions[dir] || [];
      const pts = ids.map((id) => state.stops[id]).filter(Boolean).map((s) => [s.lat, s.lon]);
      if (pts.length < 2) continue;
      const shape = l.geometry && l.geometry[dir] && l.geometry[dir].length
        ? l.geometry[dir] : pts;
      const pl = L.polyline(shape, { color: l.color || "#888", weight: 3, opacity: 0.8 });
      pl.on("click", () => { selectLine(l.id); });
      pl.addTo(lineLayer);
      lp[dir] = pl;
    }
    linePolys[l.id] = lp;
  }
  updateLineStyles();
}

function updateLineStyles() {
  const hasSel = !!state.selectedLineId;
  for (const l of state.lines) {
    const lp = linePolys[l.id];
    if (!lp) continue;
    const sel = l.id === state.selectedLineId;
    for (const dir of ["G", "D"]) {
      const p = lp[dir];
      if (!p) continue;
      if (hasSel) p.setStyle({ weight: sel ? 6 : 1.6, opacity: sel ? 0.95 : 0.22 });
      else p.setStyle({ weight: 3, opacity: 0.8 });
    }
  }
}

function updateLineColors() {
  for (const l of state.lines) {
    const lp = linePolys[l.id];
    if (!lp) continue;
    for (const dir of ["G", "D"]) {
      if (lp[dir]) lp[dir].setStyle({ color: l.color || "#888" });
    }
  }
}

function analysisColor(w) {
  if (w < 5) return "#16a34a";
  if (w < 10) return "#eab308";
  if (w < 15) return "#ea8c00";
  return "#dc2626";
}

function buildAnalysis() {
  analysisLayer.clearLayers();
  if (!state.result) return;
  let maxQ = 1;
  for (const sid in state.result.stops) maxQ = Math.max(maxQ, state.result.stops[sid].max_queue);
  for (const sid in state.result.stops) {
    const r = state.result.stops[sid];
    const s = state.stops[sid];
    if (!s) continue;
    const ratio = maxQ > 0 ? Math.sqrt(r.max_queue) / Math.sqrt(maxQ) : 0;
    const radius = 5 + ratio * 22;
    const c = L.circleMarker([s.lat, s.lon], {
      radius: radius,
      color: "rgba(0,0,0,.4)",
      weight: 1,
      fillColor: analysisColor(r.avg_wait_min),
      fillOpacity: 0.55,
    });
    c.bindTooltip(esc(s.name) + "<br>Ort. bekleme: " + fmt(r.avg_wait_min, 2) + " dk · Maks. kuyruk: " + fmt0(r.max_queue), { direction: "top" });
    c.on("click", () => openStopDetail(sid));
    c.addTo(analysisLayer);
  }
  if (!map.hasLayer(analysisLayer)) analysisLayer.addTo(map);
}

function buildUnserved() {
  unservedLayer.clearLayers();
  if (!state.result) return;
  const list = state.result.unserved || [];
  if (!list.length) return;
  let maxC = 1;
  for (const u of list) maxC = Math.max(maxC, u.count);
  for (const u of list) {
    const s = state.stops[u.stop_id];
    if (!s) continue;
    const radius = 6 + (u.count / maxC) * 18;
    const c = L.circleMarker([s.lat, s.lon], {
      radius: radius,
      color: "#581c87",
      weight: 1.5,
      fillColor: "#a855f7",
      fillOpacity: 0.6,
    });
    c.bindTooltip(esc(s.name) + "<br>Karşılanamayan talep: " + fmt0(u.count), { direction: "top" });
    c.addTo(unservedLayer);
  }
  if (!map.hasLayer(unservedLayer)) unservedLayer.addTo(map);
}

const busMarkers = new Map();
function renderBuses(idx) {
  if (!state.result || !state.result.buses) {
    for (const m of busMarkers.values()) m.remove();
    busMarkers.clear();
    return;
  }
  const snap = state.result.buses[idx];
  if (!snap) {
    for (const m of busMarkers.values()) m.remove();
    busMarkers.clear();
    return;
  }
  const colors = {};
  for (const l of state.lines) colors[l.id] = l.color;
  const seen = new Set();
  for (let i = 0; i < snap.length; i++) {
    const b = snap[i];
    const key = b.vehicle_id || ("i:" + i);
    seen.add(key);
    const col = colors[b.line] || "#374151";
    const tip = "Hat " + esc(b.line) + " – yük " + fmt0(b.load);
    let m = busMarkers.get(key);
    if (m) {
      m.setLatLng([b.lat, b.lon]);
      if (m._busCol !== col) {
        m.setStyle({ fillColor: col });
        m._busCol = col;
      }
      if (m._busTip !== tip) {
        m.setTooltipContent(tip);
        m._busTip = tip;
      }
    } else {
      m = L.circleMarker([b.lat, b.lon], {
        radius: 5,
        color: "#111827",
        weight: 1,
        fillColor: col,
        fillOpacity: 0.95,
      });
      m._busCol = col;
      m._busTip = tip;
      m.bindTooltip(tip, { direction: "top" });
      m.addTo(busLayer);
      busMarkers.set(key, m);
    }
  }
  for (const [key, m] of busMarkers) {
    if (!seen.has(key)) {
      m.remove();
      busMarkers.delete(key);
    }
  }
}

let queueMarkers = {};
function renderAnimQueue(idx) {
  if (!state.result) {
    for (const sid in queueMarkers) queueMarkers[sid].remove();
    queueMarkers = {};
    return;
  }
  const active = new Set();
  for (const sid in state.result.stops) {
    const r = state.result.stops[sid];
    const s = state.stops[sid];
    if (!s) continue;
    const q = r.queue ? Number(r.queue[idx] || 0) : 0;
    if (q <= 0) continue;
    active.add(sid);
    const rad = Math.min(3 + Math.sqrt(q) * 1.8, 24);
    let m = queueMarkers[sid];
    if (m) {
      if (m._qRad !== rad) {
        m.setRadius(rad);
        m._qRad = rad;
      }
    } else {
      m = L.circleMarker([s.lat, s.lon], {
        radius: rad,
        color: "rgba(0,0,0,.35)",
        weight: 1,
        fillColor: "#dc2626",
        fillOpacity: 0.5,
      });
      m._qRad = rad;
      m.addTo(animQueueLayer);
      queueMarkers[sid] = m;
    }
  }
  for (const sid in queueMarkers) {
    if (!active.has(sid)) {
      queueMarkers[sid].remove();
      delete queueMarkers[sid];
    }
  }
}

function renderEditorPreview() {
  editorLayer.clearLayers();
  const ed = state.editor;
  if (!ed || !ed.line) return;
  const pts = (ids) => ids.map((id) => state.stops[id]).filter(Boolean).map((s) => [s.lat, s.lon]);
  const gPts = pts(ed.line.directions.G || []);
  if (gPts.length >= 1) {
    if (gPts.length >= 2) {
      const pl = L.polyline(gPts, { color: ed.dir === "G" && !ed.autoReverse ? "#2563eb" : "#2563eb", weight: 3, dashArray: "6 6", opacity: 0.9 });
      pl.addTo(editorLayer);
    }
    L.circleMarker(gPts[0], { radius: 5, color: "#166534", weight: 1.5, fillColor: "#22c55e", fillOpacity: 1 }).addTo(editorLayer);
    L.circleMarker(gPts[gPts.length - 1], { radius: 5, color: "#7f1d1d", weight: 1.5, fillColor: "#ef4444", fillOpacity: 1 }).addTo(editorLayer);
  }
  const showD = !ed.autoReverse && ed.line.directions.D && ed.line.directions.D.length;
  const dBuild = ed.autoReverse ? (ed.line.directions.G || []).slice().reverse() : (ed.line.directions.D || []);
  const dPts = pts(dBuild);
  if (dPts.length >= 2 && (showD || ed.autoReverse)) {
    const pl = L.polyline(dPts, { color: ed.autoReverse ? "#9333ea" : (ed.dir === "D" ? "#9333ea" : "#818cf8"), weight: 3, dashArray: "4 7", opacity: 0.85 });
    pl.addTo(editorLayer);
  }
}

function editorAppendStop(sid) {
  const ed = state.editor;
  if (!ed || !ed.line) return;
  const dir = ed.autoReverse ? "G" : ed.dir;
  ed.line.directions[dir].push(sid);
  if (ed.autoReverse) ed.line.directions.D = (ed.line.directions.G || []).slice().reverse();
  renderEditorForm();
  renderEditorPreview();
  updateEditorCycle();
}

function switchTab(name) {
  $$(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
  if (name === "hatekle" && !state.editor.active) startEditorEmpty();
}

function selectLine(id) {
  state.selectedLineId = id;
  renderLineList();
  renderLineDetail();
  updateLineStyles();
}

function unselectLine() {
  state.selectedLineId = null;
  renderLineList();
  $("#lineDetail").innerHTML = "";
  updateLineStyles();
}

function getLineById(id) {
  return state.lines.find((l) => String(l.id) === String(id)) || null;
}

function toggleLineActive(id, active) {
  const l = getLineById(id);
  if (!l) return;
  l.active = active;
  buildLinePolys();
  refreshStopStyles();
  renderLineList();
}

function setAllActive(active) {
  for (const l of state.lines) l.active = active;
  buildLinePolys();
  refreshStopStyles();
  renderLineList();
  renderLineDetail();
}

function renderLineList() {
  const box = $("#lineList");
  if (!state.lines.length) {
    box.innerHTML = '<div class="card" style="color:var(--muted)">Henüz hat yok. &quot;Hat Ekle&quot; sekmesinden hat ekleyebilirsiniz.</div>';
    return;
  }
  box.innerHTML = state.lines.map((l) => {
    const peak = l.headways && l.headways[1] != null ? l.headways[1] : "-";
    const gc = (l.directions && l.directions.G) ? l.directions.G.length : 0;
    const dc = (l.directions && l.directions.D) ? l.directions.D.length : 0;
    const sel = l.id === state.selectedLineId;
    return '<div class="line-item' + (sel ? " selected" : "") + '" data-id="' + esc(l.id) + '">' +
      '<input type="checkbox" data-role="act" ' + (l.active ? "checked" : "") + ' title="Hat aktif">' +
      '<span class="color-swatch" style="background:' + esc(l.color || "#888") + '"></span>' +
      '<div class="li-info">' +
      '<div class="li-title">' + esc(l.id) + " · " + esc(l.name) + "</div>" +
      '<div class="li-meta">Filo: ' + fmt0(l.fleet) + " · Tepe aralığı: " + fmt0(peak) + " dk · G: " + fmt0(gc) + " / D: " + fmt0(dc) + " durak</div>" +
      "</div>" +
      '<span class="mode-badge ' + (l.custom ? "green" : "warn") + '">' + (l.custom ? "Özel" : "Temel") + "</span>" +
      "</div>";
  }).join("");
  if (!box._delegated) {
    box._delegated = true;
    box.addEventListener("click", (e) => {
      if (e.target.dataset && e.target.dataset.role === "act") return;
      const it = e.target.closest(".line-item");
      if (!it) return;
      const id = it.dataset.id;
      if (state.selectedLineId === id) unselectLine();
      else selectLine(id);
    });
    box.addEventListener("change", (e) => {
      if (!e.target.matches || !e.target.matches("input[data-role=act]")) return;
      const it = e.target.closest(".line-item");
      if (it) toggleLineActive(it.dataset.id, e.target.checked);
    });
  }
}

function renderLineDetail() {
  const box = $("#lineDetail");
  const l = getLineById(state.selectedLineId);
  if (!l) { box.innerHTML = ""; return; }
  const periods = state.meta ? state.meta.periods : [];
  const hwInputs = l.headways.map((v, i) => {
    const p = periods[i] || { label: "P" + i };
    return '<div class="fld">' +
      '<label class="fld" for="ldetail-hw-' + i + '">' + esc(p.label) + " (" + esc(p.start) + "–" + esc(p.end) + ")</label>" +
      '<input type="number" min="1" id="ldetail-hw-' + i + '" data-p="' + i + '" value="' + esc(v) + '">' +
      "</div>";
  }).join("");
  const stopList = (dir) => {
    const ids = l.directions && l.directions[dir] ? l.directions[dir] : [];
    if (!ids.length) return '<div class="hint">' + (dir === "D" ? "Tek yönlü hat (D yönü yok)." : "Durak listesi boş.") + "</div>";
    return '<table class="small"><tbody>' + ids.map((id, i) => {
      const s = state.stops[id];
      return "<tr><td class=\"num\">" + (i + 1) + "</td><td>" + (s ? esc(s.name) : '<span style="color:var(--red)">' + esc(id) + " (bulunamadı)</span>") + "</td></tr>";
    }).join("") + "</tbody></table>";
  };
  box.innerHTML =
    '<div class="card">' +
    '<div class="fld-row">' +
    '<div class="fld wide"><label class="fld">Hat adı</label><input type="text" id="ldetail-name" value="' + esc(l.name) + '"></div>' +
    '<div class="fld"><label class="fld">Renk</label><input type="color" id="ldetail-color" value="' + esc(l.color || "#888888") + '"></div>' +
    "</div>" +
    '<div class="fld-row">' +
    '<div class="fld"><label class="fld">Filo</label><input type="number" min="1" id="ldetail-fleet" value="' + esc(l.fleet) + '"></div>' +
    '<div class="fld"><label class="fld">Kapasite</label><input type="number" min="1" id="ldetail-capacity" value="' + esc(l.capacity) + '"></div>' +
    '<div class="fld"><label class="fld">Mola (dk)</label><input type="number" min="0" id="ldetail-layover" value="' + esc(l.layover_min) + '"></div>' +
    "</div>" +
    '<div class="fld-row">' +
    '<div class="fld"><label class="fld">Servis başlangıcı</label><input type="time" id="ldetail-start" value="' + esc(l.service_start || "06:00") + '"></div>' +
    '<div class="fld"><label class="fld">Servis bitişi</label><input type="time" id="ldetail-end" value="' + esc(l.service_end || "23:30") + '"></div>' +
    "</div>" +
    (l.osm_opening_hours
      ? '<div class="hint">OSM çalışma saatleri · G: ' + esc(l.osm_opening_hours.G || "-") +
        ' · D: ' + esc(l.osm_opening_hours.D || "-") +
        '. Yukarıdaki saatler simülasyon ayarıdır.</div>'
      : "") +
    '<div class="fld-row">' + hwInputs + "</div>" +
    '<div class="btn-row">' +
    '<button class="btn btn-sm" id="ldetail-show">Haritada göster</button>' +
    '<button class="btn btn-sm btn-ghost" id="ldetail-route">Güzergahı düzenle</button>' +
    (l.custom ? '<button class="btn btn-sm btn-danger" id="ldetail-delete">Sil</button>' : "") +
    "</div>" +
    "</div>" +
    '<div class="card" id="ldetail-cycle" style="display:none"></div>' +
    '<div class="card"><h4>Güzergah (G – ' + fmt0((l.directions && l.directions.G || []).length) + " durak)</h4>" + stopList("G") + "</div>" +
    (l.directions && l.directions.D && l.directions.D.length
      ? '<div class="card"><h4>Dönüş (D – ' + fmt0(l.directions.D.length) + " durak)</h4>" + stopList("D") + "</div>"
      : "");
  wireLineDetail(l);
  updateLineCycle();
}

function wireLineDetail(l) {
  const chg = (ev) => {
    const id = ev.target.id;
    const v = ev.target.value;
    if (id === "ldetail-name") { l.name = v; renderLineList(); }
    else if (id === "ldetail-color") { l.color = v; updateLineColors(); renderLineList(); }
    else if (id === "ldetail-fleet") { l.fleet = Math.max(1, Math.round(num(v))); renderLineList(); updateLineCycle(); }
    else if (id === "ldetail-capacity") { l.capacity = Math.max(1, num(v)); updateLineCycle(); }
    else if (id === "ldetail-layover") { l.layover_min = Math.max(0, num(v)); updateLineCycle(); }
    else if (id === "ldetail-start") { l.service_start = v || "06:00"; updateLineCycle(); }
    else if (id === "ldetail-end") { l.service_end = v || "23:30"; updateLineCycle(); }
    else if (id && id.indexOf("ldetail-hw-") === 0) {
      const p = Number(id.replace("ldetail-hw-", ""));
      l.headways[p] = Math.max(1, Math.round(num(v)));
      renderLineList();
      updateLineCycle();
    }
    schedule.original = null;
  };
  const wireInput = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", fn);
  };
  wireInput("ldetail-name", chg);
  wireInput("ldetail-color", chg);
  wireInput("ldetail-fleet", chg);
  wireInput("ldetail-capacity", chg);
  wireInput("ldetail-layover", chg);
  wireInput("ldetail-start", chg);
  wireInput("ldetail-end", chg);
  for (let i = 0; i < 5; i++) wireInput("ldetail-hw-" + i, chg);

  const showBtn = document.getElementById("ldetail-show");
  if (showBtn) showBtn.addEventListener("click", () => fitToLine(l.id));
  const delBtn = document.getElementById("ldetail-delete");
  if (delBtn) delBtn.addEventListener("click", () => {
    if (!confirm("Hat " + l.id + " silinsin mi?")) return;
    state.lines = state.lines.filter((x) => x !== l);
    state.selectedLineId = null;
    buildLinePolys();
    refreshStopStyles();
    renderLineList();
    $("#lineDetail").innerHTML = "";
    toast("Hat silindi.", "ok");
  });
  const routeBtn = document.getElementById("ldetail-route");
  if (routeBtn) routeBtn.addEventListener("click", () => {
    startEditorWithLine(l.id);
    switchTab("hatekle");
  });
}

function fitToLine(id) {
  const l = getLineById(id);
  if (!l) return;
  const pts = [];
  for (const dir of ["G", "D"]) {
    if (!l.directions || !l.directions[dir]) continue;
    for (const sid of l.directions[dir]) {
      const s = state.stops[sid];
      if (s) pts.push([s.lat, s.lon]);
    }
  }
  if (!pts.length) { toast("Bu hattın haritada gösterilebilecek durağı yok."); return; }
  map.fitBounds(L.latLngBounds(pts), { padding: [30, 30] });
}

function updateLineCycle() {
  const l = getLineById(state.selectedLineId);
  if (!l) return;
  apiPost("/api/cycle", { line: l }).then((data) => {
    renderCycleTable(l, data);
  }).catch((e) => {
    renderCycleTable(null, null);
    if (e.message.indexOf("ulaşılamadı") === -1) toast(e.message);
  });
}

function renderCycleTable(l, data) {
  const box = $("#ldetail-cycle");
  if (!box) return;
  if (!data) { box.style.display = "none"; box.innerHTML = ""; return; }
  const periods = state.meta ? state.meta.periods : [];
  let rows = "";
  for (let i = 0; i < 5; i++) {
    const p = periods[i] || { label: "P" + i };
    const cyc = num(data.cycle_min[i]);
    const minHw = num(data.min_headway[i]);
    const fleetNeeded = data.fleet_needed ? data.fleet_needed[i] : null;
    const hw = l.headways && l.headways[i] != null ? num(l.headways[i]) : null;
    const warn = hw != null && minHw > 0 && hw < minHw;
    rows += '<tr' + (warn ? ' style="background:#fef2f2"' : "") + ">" +
      "<td>" + esc(p.label) + (p.start ? " (" + esc(p.start) + "–" + esc(p.end) + ")" : "") + "</td>" +
      '<td class="num">' + fmt(cyc, 1) + "</td>" +
      '<td class="num">' + (fleetNeeded != null ? fmt0(fleetNeeded) : "-") + "</td>" +
      '<td class="num">' + fmt(minHw, 1) + "</td>" +
      '<td class="num">' + (hw != null ? fmt(hw, 0) : "-") + "</td>" +
      "</tr>" +
      (warn ? '<tr style="background:#fef2f2"><td colspan="5" style="color:#b91c1c;font-weight:600">Bu filo ile bu sefer aralığı sağlanamaz</td></tr>' : "");
  }
  box.innerHTML =
    '<h4>Varsayımsal devir / filo hesabı</h4>' +
    '<div class="hint">' + esc(data.note || "") + ' Mesafe yöntemi: ' + esc(JSON.stringify(data.distance_methods || {})) + "</div>" +
    '<div class="hint">Uzunluk: G ' + fmt(data.length_km ? data.length_km.G : 0, 2) + " km · D " + fmt(data.length_km ? data.length_km.D : 0, 2) + " km</div>" +
    '<table class="small"><thead><tr>' +
    "<th>Dönem</th><th class=\"num\">Devir (dk)</th><th class=\"num\">Gerekli filo</th><th class=\"num\">Min. aralık (dk)</th><th class=\"num\">Seçili aralık</th>" +
    "</tr></thead><tbody>" + rows + "</tbody></table>";
  box.style.display = "block";
}

function nextLineId() {
  let max = 0;
  for (const l of state.lines) {
    const n = Number(l.id);
    if (Number.isFinite(n)) max = Math.max(max, n);
  }
  return String(max + 1);
}

function startEditorEmpty() {
  state.editor = {
    active: true,
    editingExisting: false,
    originalId: null,
    autoReverse: false,
    dir: "G",
    line: {
      id: nextLineId(),
      name: "",
      color: randomColor(),
      fleet: 4,
      capacity: 90,
      layover_min: 5,
      service_start: "06:00",
      service_end: "23:30",
      headways: [15, 10, 15, 10, 20],
      directions: { G: [], D: [] },
      active: true,
      custom: true,
    },
  };
  renderEditorForm();
  renderEditorPreview();
  updateEditorBanner();
  setStopPopupsEnabled(false);
}

function startEditorWithLine(id) {
  const l = getLineById(id);
  if (!l) return;
  const copy = clone(l);
  copy.custom = true;
  state.editor = {
    active: true,
    editingExisting: true,
    originalId: String(l.id),
    autoReverse: false,
    dir: "G",
    line: copy,
  };
  renderEditorForm();
  renderEditorPreview();
  updateEditorBanner();
  setStopPopupsEnabled(false);
}

function exitEditor() {
  state.editor.active = false;
  editorLayer.clearLayers();
  updateEditorBanner();
  setStopPopupsEnabled(true);
}

function updateEditorBanner() {
  const b = $("#editorBanner");
  if (state.editor.active) {
    b.textContent = "Durak seç modu aktif — haritada bir durağa tıklayın";
    b.classList.remove("hidden");
  } else {
    b.classList.add("hidden");
  }
}

function editorDirections() {
  const ed = state.editor;
  if (!ed || !ed.line) return { G: [], D: [] };
  const G = ed.line.directions.G || [];
  const D = ed.autoReverse ? G.slice().reverse() : (ed.line.directions.D || []);
  return { G: G, D: D };
}

function renderEditorForm() {
  const box = $("#routeEditor");
  const ed = state.editor;
  if (!ed || !ed.active || !ed.line) { box.innerHTML = ""; return; }
  const l = ed.line;
  const periods = state.meta ? state.meta.periods : [];
  const hwInputs = l.headways.map((v, i) => {
    const p = periods[i] || { label: "P" + i };
    return '<div class="fld"><label class="fld">' + esc(p.label) + "</label>" +
      '<input type="number" min="1" id="edit-hw-' + i + '" value="' + esc(v) + '"></div>';
  }).join("");
  const dirs = editorDirections();

  const seqList = (dir) => {
    const ids = dirs[dir];
    const isEditing = ed.autoReverse ? dir === "G" : ed.dir === dir;
    if (!ids.length) return '<div class="hint">Henüz durak yok. Haritada durağa tıklayarak ekleyin veya arama sonucuna tıklayın.</div>';
    return '<div class="stop-seq-list">' + ids.map((id, i) => {
      const s = state.stops[id];
      const canUp = i > 0, canDown = i < ids.length - 1;
      return '<div class="stop-seq-row">' +
        '<span class="idx">' + (i + 1) + "</span>" +
        '<span class="name">' + (s ? esc(s.name) : '<span style="color:var(--red)">' + esc(id) + "</span>") + "</span>" +
        '<button class="btn btn-xs btn-ghost" data-act="del" data-dir="' + dir + '" data-i="' + i + '" title="Kaldır">✕</button>' +
        '<button class="btn btn-xs btn-ghost" data-act="up" data-dir="' + dir + '" data-i="' + i + '" ' + (canUp ? "" : "disabled") + ' title="Yukarı">▲</button>' +
        '<button class="btn btn-xs btn-ghost" data-act="down" data-dir="' + dir + '" data-i="' + i + '" ' + (canDown ? "" : "disabled") + ' title="Aşağı">▼</button>' +
        "</div>";
    }).join("") + "</div>";
  };

  box.innerHTML =
    '<div class="card">' +
    '<div class="fld-row">' +
    '<div class="fld"><label class="fld">Hat no (benzersiz)</label><input type="text" id="edit-id" value="' + esc(l.id) + '"></div>' +
    '<div class="fld wide"><label class="fld">Hat adı</label><input type="text" id="edit-name" placeholder="Örn: TERMİNAL - ŞEHİR HASTANESİ" value="' + esc(l.name) + '"></div>' +
    '<div class="fld"><label class="fld">Renk</label><input type="color" id="edit-color" value="' + esc(l.color || "#888888") + '"></div>' +
    "</div>" +
    '<div class="fld-row">' +
    '<div class="fld"><label class="fld">Filo</label><input type="number" min="1" id="edit-fleet" value="' + esc(l.fleet) + '"></div>' +
    '<div class="fld"><label class="fld">Kapasite</label><input type="number" min="1" id="edit-capacity" value="' + esc(l.capacity) + '"></div>' +
    "</div>" +
    '<div class="fld-row">' + hwInputs + "</div>" +
    '<label style="display:flex;align-items:center;gap:6px;font-size:13px;margin:4px 0">' +
    '<input type="checkbox" id="edit-autorev" disabled ' + (ed.autoReverse ? "checked" : "") + "> " +
    "Otomatik dönüş kapalı; doğrulanmış dönüş duraklarını elle girin</label>" +
    '</div><div class="card">' +
    '<div class="btn-row" style="margin-bottom:8px">' +
    '<button class="btn btn-sm ' + (ed.dir === "G" ? "" : "btn-ghost") + '" id="edit-dir-G"' + (ed.autoReverse ? " disabled" : "") + ">G yönü</button>" +
    '<button class="btn btn-sm ' + (ed.dir === "D" ? "" : "btn-ghost") + '" id="edit-dir-D"' + (ed.autoReverse ? " disabled" : "") + ">D yönü</button>" +
    '<button class="btn btn-sm btn-ghost" id="edit-undo">Son durağı geri al</button>' +
    "</div>" +
    "<h4>G yönü</h4>" + seqList("G") +
    (ed.autoReverse
      ? '<h4>D yönü (otomatik, G\'nin tersi)</h4>' + (dirs.D.length ? '<div class="hint">' + dirs.D.map((id, i) => (i + 1) + ". " + esc(state.stops[id] ? state.stops[id].name : id)).join(" · ") + "</div>" : '<div class="hint">G yönüne durak ekleyin.</div>')
      : "<h4>D yönü</h4>" + seqList("D")) +
    '<div id="edit-cycle" class="hint" style="margin-top:8px">Yükleniyor...</div>' +
    "</div>" +
    '<div class="card">' +
    '<label class="fld">Durak ara (isim)</label>' +
    '<input type="text" id="edit-search" placeholder="Durak adı yazın..." autocomplete="off">' +
    '<div id="edit-searchres"></div>' +
    "</div>" +
    '<div class="btn-row">' +
    '<button class="btn btn-success" id="edit-save">Kaydet</button>' +
    '<button class="btn btn-ghost" id="edit-cancel">İptal</button>' +
    "</div>";
  wireEditorForm();
  updateEditorCycle();
}

function wireEditorForm() {
  const ed = state.editor;
  const l = ed.line;
  const readMeta = ()=> {
    l.id = document.getElementById("edit-id").value.trim();
    l.name = document.getElementById("edit-name").value.trim();
    l.color = document.getElementById("edit-color").value || "#888888";
    l.fleet = Math.max(1, Math.round(num(document.getElementById("edit-fleet").value)));
    l.capacity = Math.max(1, Math.round(num(document.getElementById("edit-capacity").value)));
    for (let i = 0; i < 5; i++) {
      l.headways[i] = Math.max(1, Math.round(num(document.getElementById("edit-hw-" + i).value)));
    }
  };
  const refresh = (rebuild) => {
    readMeta();
    if (rebuild) { renderEditorForm(); }
    renderEditorPreview();
    updateEditorCycle();
  };
  ["edit-id", "edit-name"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", () => { readMeta(); });
  });
  const colorEl = document.getElementById("edit-color");
  if (colorEl) colorEl.addEventListener("input", () => { readMeta(); renderEditorPreview(); });
  ["edit-fleet", "edit-capacity"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", debounce(() => refresh(false), 400));
  });
  for (let i = 0; i < 5; i++) {
    const el = document.getElementById("edit-hw-" + i);
    if (el) el.addEventListener("input", debounce(() => refresh(false), 400));
  }

  const autoRev = document.getElementById("edit-autorev");
  if (autoRev) autoRev.addEventListener("change", () => {
    ed.autoReverse = autoRev.checked;
    if (ed.autoReverse) {
      l.directions.G = l.directions.G || [];
      l.directions.D = l.directions.G.slice().reverse();
    }
    renderEditorForm();
    renderEditorPreview();
  });
  const dirG = document.getElementById("edit-dir-G");
  if (dirG) dirG.addEventListener("click", () => { ed.dir = "G"; renderEditorForm(); renderEditorPreview(); });
  const dirD = document.getElementById("edit-dir-D");
  if (dirD) dirD.addEventListener("click", () => { ed.dir = "D"; renderEditorForm(); renderEditorPreview(); });

  const undo = document.getElementById("edit-undo");
  if (undo) undo.addEventListener("click", () => {
    const dir = ed.autoReverse ? "G" : ed.dir;
    if (!l.directions[dir].length) { toast("Geri alınacak durak yok."); return; }
    l.directions[dir].pop();
    if (ed.autoReverse) l.directions.D = l.directions.G.slice().reverse();
    renderEditorForm();
    renderEditorPreview();
  });

  boxButtons(".stop-seq-row button[data-act]");
  wireEditorSearch();
  const save = document.getElementById("edit-save");
  if (save) save.addEventListener("click", saveEditorLine);
  const cancel = document.getElementById("edit-cancel");
  if (cancel) cancel.addEventListener("click", () => {
    exitEditor();
    renderEditorForm();
    toast("Düzenleme iptal edildi.", "warn");
    switchTab("hatlar");
  });
}

function boxButtons(sel) {
  const btns = $$(sel);
  btns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = btn.dataset.act;
      const dir = btn.dataset.dir;
      const i = Number(btn.dataset.i);
      const ed = state.editor;
      const l = ed.line;
      const isG = ed.autoReverse ? true : dir === "G";
      const list = isG ? l.directions.G : l.directions.D;
      if (act === "del") {
        list.splice(i, 1);
        if (ed.autoReverse) l.directions.D = l.directions.G.slice().reverse();
      } else if (act === "up" && i > 0) {
        const t = list[i - 1]; list[i - 1] = list[i]; list[i] = t;
        if (ed.autoReverse) l.directions.D = l.directions.G.slice().reverse();
      } else if (act === "down" && i < list.length - 1) {
        const t = list[i + 1]; list[i + 1] = list[i]; list[i] = t;
        if (ed.autoReverse) l.directions.D = l.directions.G.slice().reverse();
      } else { return; }
      renderEditorForm();
      renderEditorPreview();
    });
  });
}

function wireEditorSearch() {
  const input = document.getElementById("edit-search");
  const box = document.getElementById("edit-searchres");
  if (!input || !box) return;
  input.addEventListener("input", debounce(() => {
    const q = TR(input.value.trim());
    if (!q) { box.innerHTML = ""; return; }
    const res = [];
    for (let i = 0; i < state.stopsArr.length && res.length < 15; i++) {
      const s = state.stopsArr[i];
      if (!s._trName) s._trName = TR(s.name);
      if (s._trName.indexOf(q) !== -1) res.push(s);
    }
    box.innerHTML = res.length
      ? '<table class="small"><tbody>' + res.map((s) =>
        '<tr class="clickable" data-id="' + esc(s.id) + '"><td>' + esc(s.name) + '</td><td class="num" style="color:var(--muted)">' + esc(s.id) + "</td></tr>"
      ).join("") + "</tbody></table>"
      : '<div class="hint">Sonuç bulunamadı.</div>';
    box.querySelectorAll("tr[data-id]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const sid = tr.dataset.id;
        editorAppendStop(sid);
        panToStop(sid, 16);
      });
    });
  }, 200));
}

function editorDraftLine() {
  const l = state.editor.line;
  const dirs = editorDirections();
  return {
    ...clone(l),
    id: l.id || "YENİ",
    name: l.name || l.id || "YENİ HAT",
    color: l.color || "#888888",
    fleet: Math.max(1, l.fleet || 1),
    capacity: Math.max(1, l.capacity || 90),
    layover_min: l.layover_min != null ? l.layover_min : 5,
    service_start: l.service_start || "06:00",
    service_end: l.service_end || "23:30",
    headways: l.headways.slice(),
    directions: { G: dirs.G.slice(), D: dirs.D.slice() },
    active: true,
    custom: true,
  };
}

let editorCycleTimer = null;
function updateEditorCycle() {
  clearTimeout(editorCycleTimer);
  editorCycleTimer = setTimeout(() => {
    const box = document.getElementById("edit-cycle");
    if (!box) return;
    const ed = state.editor;
    if (!ed || !ed.line) return;
    const gLen = (ed.line.directions.G || []).length;
    if (gLen < 2) {
      box.innerHTML = '<span style="color:var(--muted)">Devir hesabı için gidiş yönünde en az 2 durak gerekir.</span>';
      return;
    }
    box.innerHTML = "Hesaplanıyor...";
    apiPost("/api/cycle", { line: editorDraftLine() }).then((data) => {
      const periods = state.meta ? state.meta.periods : [];
      let rows = "";
      for (let i = 0; i < 5; i++) {
        const p = periods[i] || { label: "P" + i };
        const cyc = num(data.cycle_min[i]);
        const minHw = num(data.min_headway[i]);
        const fleetNeeded = data.fleet_needed ? data.fleet_needed[i] : null;
        const hw = num(ed.line.headways[i]);
        const warn = minHw > 0 && hw < minHw;
        rows += '<tr' + (warn ? ' style="background:#fef2f2"' : "") + ">" +
          "<td>" + esc(p.label) + "</td>" +
          '<td class="num">' + fmt(cyc, 1) + "</td>" +
          '<td class="num">' + (fleetNeeded != null ? fmt0(fleetNeeded) : "-") + "</td>" +
          '<td class="num">' + fmt(minHw, 1) + "</td>" +
          "</tr>" +
          (warn ? '<tr style="background:#fef2f2"><td colspan="4" style="color:#b91c1c;font-weight:600">Bu filo ile bu sefer aralığı sağlanamaz</td></tr>' : "");
      }
      box.innerHTML =
        '<table class="small"><thead><tr>' +
        "<th>Dönem</th><th class=\"num\">Devir (dk)</th><th class=\"num\">Gerekli filo</th><th class=\"num\">Min. aralık (dk)</th>" +
        "</tr></thead><tbody>" + rows + "</tbody></table>" +
        '<div class="hint">Uzunluk: G ' + fmt(data.length_km ? data.length_km.G : 0, 2) + " km · D " + fmt(data.length_km ? data.length_km.D : 0, 2) + " km</div>";
    }).catch((e) => {
      box.innerHTML = '<span style="color:var(--red)">' + esc(e.message) + "</span>";
    });
  }, 350);
}

function saveEditorLine() {
  const ed = state.editor;
  const l = ed.line;
  const id = String(l.id || "").trim();
  if (!id) { toast("Hat no boş olamaz."); return; }
  if (ed.editingExisting) {
    const dup = state.lines.find((x) => String(x.id) === id && String(x.id) !== String(ed.originalId));
    if (dup) { toast("Bu hat no zaten kullanılıyor: " + id); return; }
  }
  if (String(id).toLowerCase() === "base") { toast("Bu hat no ayrılmış."); return; }
  const gLen = (l.directions.G || []).length;
  if (gLen < 2) { toast("Gidiş (G) yönünde en az 2 durak seçmelisiniz."); return; }
  const line = editorDraftLine();
  if (ed.editingExisting) {
    const idx = state.lines.findIndex((x) => String(x.id) === String(ed.originalId));
    line.id = id;
    if (idx >= 0) state.lines[idx] = line;
    else state.lines.push(line);
    toast("Hat güncellendi: " + id, "ok");
  } else {
    if (state.lines.some((x) => String(x.id) === id)) { toast("Bu hat no zaten kullanılıyor: " + id); return; }
    state.lines.push(line);
    toast("Hat eklendi: " + id, "ok");
  }
  exitEditor();
  renderEditorForm();
  buildLinePolys();
  refreshStopStyles();
  renderLineList();
  switchTab("hatlar");
  selectLine(id);
}

function renderSimForm() {
  const box = $("#simFormPanel");
  const dp = state.params || (state.meta ? state.meta.default_params : {});
  box.innerHTML =
    '<div class="card">' +
    '<div class="fld-row">' +
    '<div class="fld"><label class="fld">Günlük yolculuk sayısı</label><input type="number" min="0" step="100" id="sim-daily" value="' + esc(dp.daily_trips != null ? dp.daily_trips : 40000) + '"></div>' +
    '<div class="fld"><label class="fld">Yürüme mesafesi (m)</label><input type="number" min="0" step="50" id="sim-walk" value="' + esc(dp.walk_radius_m != null ? dp.walk_radius_m : 400) + '"></div>' +
    '<div class="fld"><label class="fld">Maks. bekleme (dk)</label><input type="number" min="1" step="5" id="sim-maxwait" value="' + esc(dp.max_wait_min != null ? dp.max_wait_min : 60) + '"></div>' +
    '<div class="fld"><label class="fld">Rastgele tohum (seed)</label><input type="number" id="sim-seed" value="' + esc(dp.seed != null ? dp.seed : 42) + '"></div>' +
    "</div>" +
    '<div class="fld" style="margin-bottom:4px"><label class="fld">Talep çarpanı: <b id="sim-scale-val">' + fmt(dp.demand_scale != null ? dp.demand_scale : 1, 2) + "</b></label>" +
    '<input type="range" id="sim-scale" min="0.5" max="2" step="0.05" value="' + esc(dp.demand_scale != null ? dp.demand_scale : 1) + '">' +
    '<div class="range-label"><span>0.5</span><span>2.0</span></div></div>' +
    modelFormFields(dp) +
    '<button class="btn" id="sim-run">Simülasyonu Çalıştır</button>' +
    "</div>";
  $("#sim-date").addEventListener("change", () => { const d = new Date($("#sim-date").value + "T12:00:00"); $("#sim-day").value = [0,6].includes(d.getDay()) ? "weekend" : "weekday"; });
  const scale = $("#sim-scale");
  if (scale) scale.addEventListener("input", () => { $("#sim-scale-val").textContent = fmt(scale.value, 2); });
  const run = $("#sim-run");
  if (run) run.addEventListener("click", runSimulate);
}

function readSimParams() {
  return {
    ...readModelParams(),
    daily_trips: Number($("#sim-daily").value),
    demand_scale: num($("#sim-scale").value),
    walk_radius_m: Math.max(0, Math.round(num($("#sim-walk").value))),
    max_wait_min: Math.max(1, Math.round(num($("#sim-maxwait").value))),
    seed: Math.round(num($("#sim-seed").value)),
  };
}

async function runSimulate() {
  if (state.simRunning) return;
  state.simRunning = true;
  overlayShow("Hatlar ve model hazırlanıyor...");
  try {
    const params = readSimParams();
    state.params = params;
    const job = await apiPost("/api/jobs", { lines: clone(state.lines), params, scenario_range: $("#sim-range").checked });
    let status;
    do {
      await new Promise(resolve => setTimeout(resolve, 1000));
      status = await apiGet("/api/jobs/" + job.job_id);
      overlayShow(status.message);
      if (status.status === "error") throw new Error(status.message);
    } while (status.status !== "done");
    const res = status.result;
    if (state.result) state.prevResult = state.result;
    else state.prevResult = null;
    state.result = res;
    renderResults();
    buildAnalysis();
    buildUnserved();
    refreshStopStyles();
    if (state.selectedStopId) updateStopDetail(state.selectedStopId);
    toast("Simülasyon tamamlandı (" + fmt(res.elapsed_s, 1) + " saniye).", "ok");
  } catch (e) {
    toast("Simülasyon hatası: " + e.message);
  } finally {
    state.simRunning = false;
    overlayHide();
  }
}

const KPI_DEFS = [
  { key: "trips_total", label: "Toplam yolculuk", val: (k) => fmt0(k.trips_total), dir: "none" },
  { key: "trips_served", label: "Tamamlanan yolculuk", val: (k) => fmt0(k.trips_served), dir: "high" },
  { key: "trips_unserved", label: "Erişim/rota bulunamayan", val: (k) => fmt0(k.trips_unserved), dir: "low" },
  { key: "trips_abandoned", label: "Vazgeçen", val: (k) => fmt0(k.trips_abandoned), dir: "low" },
  { key: "avg_wait_min", label: "Binenlerin ort. beklemesi (dk)", val: (k) => fmt(k.avg_wait_min, 2), dir: "low" },
  { key: "p90_wait_min", label: "P90 bekleme", val: (k) => fmt(k.p90_wait_min, 1), dir: "low" },
  { key: "max_queue", label: "Maks. kuyruk", val: (k) => fmt0(k.max_queue), dir: "low" },
  { key: "left_behind", label: "Binememe olayı", val: (k) => fmt0(k.left_behind), dir: "low" },
  { key: "denied_unique_passengers", label: "En az bir kez binemeyen kişi", val: (k) => fmt0(k.denied_unique_passengers), dir: "low" },
  { key: "boardings", label: "Toplam biniş", val: (k) => fmt0(k.boardings), dir: "none" },
  { key: "alightings", label: "Toplam iniş", val: (k) => fmt0(k.alightings), dir: "none" },
  { key: "trips_waiting", label: "Bitişte bekleyen", val: (k) => fmt0(k.trips_waiting), dir: "low" },
  { key: "trips_onboard", label: "Bitişte araçta", val: (k) => fmt0(k.trips_onboard), dir: "none" },
  { key: "trips_transferring", label: "Bitişte aktarma yürüyüşünde", val: (k) => fmt0(k.trips_transferring), dir: "none" },
  { key: "transfers", label: "Aktarma", val: (k) => fmt0(k.transfers), dir: "low" },
  { key: "bus_km", label: "Sefer araç-km (boş dönüş hariç)", val: (k) => fmt0(k.bus_km), dir: "none" },
  { key: "avg_load_factor", label: "Ort. doluluk %", val: (k) => fmt(k.avg_load_factor * 100, 2), dir: "none" },
  { key: "fleet_total", label: "Filo", val: (k) => fmt0(k.fleet_total), dir: "none" },
  { key: "departures", label: "Sefer yapılan/planlanan", val: (k) => fmt0(k.departures_made) + " / " + fmt0(k.departures_planned), dir: "none" },
  { key: "avg_dispatch_delay_min", label: "Ort. kalkış gecikmesi (dk)", val: (k) => fmt(k.avg_dispatch_delay_min, 2), dir: "low" },
  { key: "total_wait_hours", label: "Toplam bekleme (saat)", val: (k) => fmt(k.total_wait_hours, 1), dir: "low" },
];

function deltaChip(def, cur) {
  const prev = state.prevResult && state.prevResult.kpi ? state.prevResult.kpi : null;
  if (!prev) return "";
  const cv = num(cur[def.key]);
  const pv = num(prev[def.key]);
  if (!Number.isFinite(cv) || !Number.isFinite(pv)) return "";
  let diff = cv - pv;
  if (def.key === "departures") diff = (cur.departures_made / Math.max(1, cur.departures_planned)) - (prev.departures_made / Math.max(1, prev.departures_planned));
  let cls;
  if (def.dir === "low") cls = diff < 0 ? "better" : diff > 0 ? "worse" : "neutral";
  else if (def.dir === "high") cls = diff > 0 ? "better" : diff < 0 ? "worse" : "neutral";
  else cls = "neutral";
  let txt;
  if (cls === "neutral") txt = "±0";
  else {
    const pct = pv !== 0 ? Math.round(Math.abs(diff / pv) * 100) : null;
    const arrow = cls === "better" ? "▼" : "▲";
    txt = arrow + (pct != null ? " %" + pct : " " + fmt(Math.abs(diff), def.key === "avg_wait_min" ? 2 : 0));
  }
  return '<div class="kpi-delta ' + cls + '">' + txt + "</div>";
}

let hourlyChart = null;
function renderResults() {
  if (state.anim.timer) {
    clearInterval(state.anim.timer);
    state.anim.timer = null;
    state.anim.playing = false;
  }
  if (hourlyChart) {
    hourlyChart.destroy();
    hourlyChart = null;
  }
  const box = $("#simResults");
  if (!state.result) { box.innerHTML = ""; return; }
  const k = state.result.kpi;
  const maxStop = k.max_queue_stop ? state.stops[k.max_queue_stop] : null;
  const maxStopName = maxStop ? esc(maxStop.name) : (k.max_queue_stop ? esc(k.max_queue_stop) : "");
  const kpiCards = KPI_DEFS.map((def) => {
    let val = def.val(k);
    if (def.key === "max_queue") val += maxStopName ? "<br><span style=\"font-size:10px;font-weight:400;color:var(--muted)\">" + maxStopName + " · " + esc(k.max_queue_time || "") + "</span>" : "";
    return '<div class="kpi-card"><div class="kpi-val">' + val + '</div><div class="kpi-label">' + def.label + "</div>" + deltaChip(def, k) + "</div>";
  }).join("");
  box.innerHTML =
    scenarioResultHTML() +
    '<div class="kpi-grid">' + kpiCards + "</div>" +
    (state.prevResult ? '<div class="hint">Yeşil/sarı oklar önceki simülasyona göre değişimi gösterir (▼ iyi, ▲ kötü).</div>' : "") +
    '<div class="card"><h3>Saate göre bekleme</h3><div class="chart-box"><canvas id="hourlyChart"></canvas></div></div>' +
    '<div class="card"><div class="btn-row" style="margin-bottom:8px">' +
    '<h3 style="margin:0">En çok bekleme olan duraklar (ilk 20)</h3>' +
    '<button class="btn btn-sm btn-ghost" id="stopSortBtn">Kuyruğa göre sırala</button></div>' +
    '<table class="small"><thead><tr><th>Durak</th><th class="num">Maks. kuyruk</th><th class="num">Ort. bekleme</th><th class="num">Biniş</th><th class="num">Binememe olayı</th></tr></thead>' +
    '<tbody id="stopSortBody"></tbody></table></div>' +
    '<div class="card"><h3>Hat performansı</h3>' +
    '<table class="small"><thead><tr>' +
    '<th>Hat</th><th class="num">Biniş</th><th class="num">Tepe yük</th><th class="num">Doluluk %</th><th class="num">Sefer yap./plan.</th><th class="num">Ort. gecikme</th><th class="num">Filo</th><th class="num">Min. aralık (tepe)</th>' +
    "</tr></thead><tbody id='linePerfBody'></tbody></table></div>" +
    '<div class="card"><h3>Karşılanamayan talep (ilk 15)</h3>' +
    '<div class="hint">Bu duraklara hat eklemeyi düşünün.</div>' +
    '<table class="small"><thead><tr><th>Durak</th><th class="num">Yolculuk</th></tr></thead><tbody id="unservedBody"></tbody></table></div>' +
    '<div class="card"><h3>Zaman animasyonu</h3>' + renderAnimHTML() + "</div>";
  renderHourlyChart();
  renderStopTable("max_queue");
  renderLinePerfTable();
  renderUnservedTable();
  wireAnim();
}

function renderHourlyChart() {
  const canvas = $("#hourlyChart");
  if (!canvas) return;
  const h = state.result.hourly || [];
  if (!h.length) return;
  if (typeof Chart === "undefined") {
    canvas.parentElement.innerHTML = '<div class="hint">Chart.js yüklenemedi (internet bağlantısı gerekli).</div>';
    return;
  }
  if (hourlyChart) { hourlyChart.destroy(); hourlyChart = null; }
  hourlyChart = new Chart(canvas, {
    type: "bar",
    data: {
      labels: h.map((x) => x.hour + ":00"),
      datasets: [
        {
          type: "bar",
          label: "Bekleyen ortalaması (kişi)",
          data: h.map((x) => x.waiting_avg),
          backgroundColor: "rgba(234,140,0,.35)",
          borderColor: "#ea8c00",
          borderWidth: 1,
          yAxisID: "y2",
        },
        {
          type: "line",
          label: "Binenlerin ort. beklemesi (dk)",
          data: h.map((x) => x.avg_wait_min),
          borderColor: "#1d4ed8",
          backgroundColor: "rgba(29,78,216,.12)",
          tension: 0.3,
          pointRadius: 2,
          fill: true,
          yAxisID: "y",
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      scales: {
        y: { position: "left", title: { display: true, text: "dk" } },
        y2: { position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "kişi" } },
      },
    },
  });
}

let stopSortMode = "max_queue";
function renderStopTable(mode) {
  stopSortMode = mode || stopSortMode;
  const body = $("#stopSortBody");
  if (!body) return;
  const entries = Object.keys(state.result.stops).map((sid) => ({
    sid: sid,
    s: state.stops[sid],
    r: state.result.stops[sid],
  })).filter((e) => e.s);
  const primary = stopSortMode === "avg_wait_min" ? "avg_wait_min" : "max_queue";
  const secondary = primary === "avg_wait_min" ? "max_queue" : "avg_wait_min";
  entries.sort((a, b) => (num(b.r[primary]) - num(a.r[primary])) || (num(b.r[secondary]) - num(a.r[secondary])));
  const top = entries.slice(0, 20);
  body.innerHTML = top.map((e) =>
    '<tr class="clickable" data-id="' + esc(e.sid) + '">' +
    "<td>" + esc(e.s.name) + "</td>" +
    '<td class="num">' + fmt0(e.r.max_queue) + "</td>" +
    '<td class="num">' + fmt(e.r.avg_wait_min, 2) + "</td>" +
    '<td class="num">' + fmt0(e.r.boardings) + "</td>" +
    '<td class="num">' + fmt0(e.r.left_behind) + "</td>" +
    "</tr>"
  ).join("");
  body.querySelectorAll("tr[data-id]").forEach((tr) => {
    tr.addEventListener("click", () => {
      panToStop(tr.dataset.id, 16);
      openStopDetail(tr.dataset.id);
    });
  });
  const btn = $("#stopSortBtn");
  if (btn) {
    btn.textContent = stopSortMode === "avg_wait_min" ? "Kuyruğa göre sırala" : "Ort. bekleme süresine göre sırala";
    // onclick (not addEventListener): the table re-renders on every toggle and stacked listeners cancelled each other.
    btn.onclick = () => renderStopTable(stopSortMode === "avg_wait_min" ? "max_queue" : "avg_wait_min");
  }
}

function renderLinePerfTable() {
  const body = $("#linePerfBody");
  if (!body) return;
  body.innerHTML = (state.result.lines || []).map((r) =>
    '<tr class="clickable" data-id="' + esc(r.id) + '">' +
    "<td><span class=\"color-swatch\" style=\"background:" + esc((getLineById(r.id) || {}).color || "#888") + "\"></span> " + esc(r.id) + " · " + esc(r.name) + "</td>" +
    '<td class="num">' + fmt0(r.boardings) + "</td>" +
    '<td class="num">' + fmt0(r.peak_load) + "</td>" +
    '<td class="num">' + fmt(r.avg_load_factor * 100, 0) + "</td>" +
    '<td class="num">' + fmt0(r.departures_made) + " / " + fmt0(r.departures_planned) + "</td>" +
    '<td class="num">' + fmt(r.avg_dispatch_delay_min, 1) + "</td>" +
    '<td class="num">' + fmt0(r.fleet) + "</td>" +
    '<td class="num">' + fmt(r.min_feasible_headway[1], 1) + "</td>" +
    "</tr>"
  ).join("");
  body.querySelectorAll("tr[data-id]").forEach((tr) => {
    tr.addEventListener("click", () => {
      const id = tr.dataset.id;
      if (!getLineById(id)) { toast("Hat listede yok: " + id); return; }
      selectLine(id);
      switchTab("hatlar");
    });
  });
}

function renderUnservedTable() {
  const body = $("#unservedBody");
  if (!body) return;
  const list = (state.result.unserved || []).slice(0, 15);
  body.innerHTML = list.length ? list.map((u) => {
    const s = state.stops[u.stop_id];
    return '<tr class="clickable" data-id="' + esc(u.stop_id) + '"><td>' + (s ? esc(s.name) : esc(u.stop_id)) + "</td>" +
      '<td class="num">' + fmt0(u.count) + "</td></tr>";
  }).join("") : '<tr><td colspan="2" class="hint">Karşılanamayan talep yok.</td></tr>';
  body.querySelectorAll("tr[data-id]").forEach((tr) => {
    tr.addEventListener("click", () => {
      panToStop(tr.dataset.id, 16);
      openStopDetail(tr.dataset.id);
    });
  });
}

function renderAnimHTML() {
  const times = state.result ? state.result.times || [] : [];
  if (!times.length) return '<div class="hint">Animasyon için zaman verisi yok.</div>';
  return '<div class="anim-row">' +
    '<span id="animTime" class="anim-time">' + esc(times[0] || "") + "</span>" +
    '<input type="range" id="animRange" min="0" max="' + (times.length - 1) + '" step="1" value="0">' +
    "</div>" +
    '<div class="anim-row">' +
    '<button class="btn btn-sm" id="animPlay">▶ Oynat</button>' +
    '<button class="btn btn-sm btn-ghost" id="animStop">Durdur</button>' +
    '<button class="btn btn-sm btn-ghost" id="animReset">Başa dön</button>' +
    '<select id="animSpeed" style="margin-left:auto">' +
    "<option value=\"500\">0.5x</option>" +
    '<option value="250" selected>1x</option>' +
    '<option value="125">2x</option>' +
    '<option value="65">4x</option>' +
    "</select>" +
    "</div>";
}

function wireAnim() {
  if (state.anim.timer) {
    clearInterval(state.anim.timer);
    state.anim.timer = null;
  }
  state.anim.playing = false;
  const times = state.result ? state.result.times || [] : [];
  if (!times.length) return;
  const range = $("#animRange");
  const timeEl = $("#animTime");
  const playBtn = $("#animPlay");
  const stopBtn = $("#animStop");
  const resetBtn = $("#animReset");
  const speedSel = $("#animSpeed");

  const renderIdx = (idx) => {
    if (idx < 0) idx = 0;
    if (idx >= times.length) idx = times.length - 1;
    state.anim.idx = idx;
    if (range) range.value = idx;
    if (timeEl) timeEl.textContent = times[idx] || "";
    renderBuses(idx);
    renderAnimQueue(idx);
    if (!map.hasLayer(busLayer)) busLayer.addTo(map);
    if (!map.hasLayer(animQueueLayer)) animQueueLayer.addTo(map);
  };
  const stopAnim = () => {
    clearInterval(state.anim.timer);
    state.anim.timer = null;
    state.anim.playing = false;
    if (playBtn) playBtn.textContent = "▶ Oynat";
  };
  if (range) range.addEventListener("input", () => {
    stopAnim();
    renderIdx(Number(range.value));
  });
  if (speedSel) speedSel.addEventListener("change", () => {
    state.anim.speed = Number(speedSel.value);
    if (state.anim.playing) { stopAnim(); startAnim(); }
  });
  const startAnim = () => {
    if (state.anim.timer) clearInterval(state.anim.timer);
    state.anim.playing = true;
    if (playBtn) playBtn.textContent = "⏸ Duraklat";
    state.anim.timer = setInterval(() => {
      let nxt = state.anim.idx + 1;
      if (nxt >= times.length) { stopAnim(); renderIdx(times.length - 1); return; }
      renderIdx(nxt);
    }, state.anim.speed);
  };
  if (playBtn) playBtn.addEventListener("click", () => {
    if (state.anim.playing) stopAnim();
    else {
      if (state.anim.idx >= times.length - 1) state.anim.idx = 0;
      startAnim();
    }
  });
  if (stopBtn) stopBtn.addEventListener("click", stopAnim);
  if (resetBtn) resetBtn.addEventListener("click", () => {
    stopAnim();
    renderIdx(0);
  });
  renderIdx(Math.min(state.anim.idx, times.length - 1));
}

const OPT_EXPLAIN =
  "Amaç: toplam filo değiştirilmeden (mevcut otobüs sayısı sabit) yolcuların durakta bekleme sürelerini azaltmak. " +
  "Optimizasyon, sefer aralıklarını ve filo dağılımını yeniden dengeleyerek bekleme süresini minimize etmeye çalışır.";

function renderOptPanel() {
  const box = $("#optPanel");
  box.innerHTML =
    '<div class="card"><p style="font-size:12.5px;margin:0">' + OPT_EXPLAIN + "</p></div>" +
    '<div class="card"><h3>Mod</h3>' +
    '<label style="display:flex;gap:6px;align-items:flex-start;margin:6px 0;font-size:13px">' +
    '<input type="radio" name="optmode" value="global" checked> <span><b>global</b> — Toplam filo sabit, otobüsler hatlar arasında serbestçe yeniden dağıtılır.</span></label>' +
    '<label style="display:flex;gap:6px;align-items:flex-start;margin:6px 0;font-size:13px">' +
    '<input type="radio" name="optmode" value="limited"> <span><b>limited</b> — Toplam filo sabit, hat başına filo en fazla ±<span id="mlabel"></span> otobüs değişebilir.</span></label>' +
    '<div style="padding-left:22px;margin:4px 0 8px 0"><label class="fld">Hat başına maks. filo değişimi (k)</label>' +
    '<input type="number" min="0" max="20" id="opt-k" value="2" style="width:90px"></div>' +
    '<label style="display:flex;gap:6px;align-items:flex-start;margin:6px 0;font-size:13px">' +
    '<input type="radio" name="optmode" value="line"> <span><b>line</b> — Her hattın filosu sabit tutulur, yalnızca sefer aralıkları ayarlanır.</span></label>' +
    "</div>" +
    '<div class="card">' +
    '<button class="btn" id="opt-run">Optimize Et</button>' +
    '<div class="hint">Optimizasyon 10-30 saniye sürebilir; öncesinde &quot;Simülasyon&quot; sekmesindeki parametreler kullanılır.</div>' +
    "</div>" +
    '<div id="optResultBox"></div>';
  const k = $("#opt-k");
  const ml = $("#mlabel");
  const upd = () => { if (k && ml) ml.textContent = k.value; };
  if (k) { k.addEventListener("input", upd); upd(); }
  const run = $("#opt-run");
  if (run) run.addEventListener("click", runOptimize);
}

function readOptK() {
  const el = $("#opt-k");
  return el ? Math.max(0, Math.round(num(el.value))) : 2;
}

async function runOptimize() {
  const modeEl = document.querySelector('input[name="optmode"]:checked');
  const mode = modeEl ? modeEl.value : "global";
  const params = $("#simFormPanel") && $("#sim-daily") ? readSimParams() : (state.meta ? state.meta.default_params : {});
  overlayShow("Optimizasyon çalıştırılıyor... Bu işlem 10-30 saniye sürebilir.");
  try {
    const res = await apiPost("/api/optimize", {
      lines: clone(state.lines),
      params: params,
      mode: mode,
      max_change: readOptK(),
    });
    state.optResult = res;
    renderOptResult(res);
    toast("Optimizasyon tamamlandı.", "ok");
  } catch (e) {
    toast("Optimizasyon hatası: " + e.message);
  } finally {
    overlayHide();
  }
}

function renderOptResult(res) {
  const box = $("#optResultBox");
  if (!res) { box.innerHTML = ""; return; }
  const b = res.before;
  const a = res.after;
  const rows = [
    ["Ort. bekleme (dk)", "avg_wait_min", b.avg_wait_min, a.avg_wait_min, 2],
    ["P90 bekleme", "p90_wait_min", b.p90_wait_min, a.p90_wait_min, 1],
    ["Maks. kuyruk", "max_queue", b.max_queue, a.max_queue, 0],
    ["Binememe olayı", "left_behind", b.left_behind, a.left_behind, 0],
    ["Vazgeçen", "trips_abandoned", b.trips_abandoned, a.trips_abandoned, 0],
    ["Toplam bekleme (saat)", "total_wait_hours", b.total_wait_hours, a.total_wait_hours, 1],
    ["Toplam filo", "fleet_total", b.fleet_total, a.fleet_total, 0],
  ];
  const cmpRows = rows.map((r) => {
    const bv = num(r[2]), av = num(r[3]);
    const pct = bv !== 0 ? ((av - bv) / bv) * 100 : 0;
    let cls = "same", arrow = "—";
    if (Math.abs(pct) < 0.05) { cls = "same"; arrow = "—"; }
    else if (r[0] === "Toplam filo") { cls = pct < 0 ? "down" : "up"; arrow = pct < 0 ? "▼" : "▲"; }
    else { cls = pct < 0 ? "down" : "up"; arrow = pct < 0 ? "▼" : "▲"; }
    return "<div class=\"row\"><span>" + r[0] + "</span>" +
      '<span class="num">' + fmt(bv, r[4]) + "</span><span></span>" +
      '<span class="num">' + fmt(av, r[4]) + "</span>" +
      '<span class="prop-change ' + (Math.abs(pct) < 0.05 ? "same" : pct < 0 ? "down" : "up") + '">' + (Math.abs(pct) < 0.05 ? "—" : arrow + " %" + Math.round(Math.abs(pct))) + "</span></div>";
  }).join("");
  // Headways can be fractional (timetable-derived); compare what is shown, rounded to whole minutes.
  const hwRound = (v) => Math.round(num(v));
  const hwChanged = (p) => p.headways_after.some((hv, i) => hwRound(hv) !== hwRound(p.headways_before[i]));
  const proposal = (res.proposal || []).slice().sort((x, y) =>
    (hwChanged(y) || y.fleet_after !== y.fleet_before) - (hwChanged(x) || x.fleet_after !== x.fleet_before));
  const changes = [];
  proposal.forEach((p) => {
    p.headways_after.forEach((hv, i) => {
      const hb = hwRound(p.headways_before[i]);
      if (hwRound(hv) !== hb) changes.push({ p: p, period: SHORT_PERIODS[i], hb: hb, hv: hwRound(hv) });
    });
  });
  const summaryItems = changes.map((c) =>
    "<li><b>" + esc(c.p.id) + " · " + esc(c.p.name) + "</b> — " + esc(c.period) + ": " +
    fmt0(c.hb) + " dk → <span class=\"prop-change " + (c.hv < c.hb ? "down" : "up") + "\">" + fmt0(c.hv) + " dk</span>" +
    " <span class=\"muted\">(" + (c.hv < c.hb ? "daha sık" : "daha seyrek") + ")</span></li>").join("");
  const changedLines = proposal.filter(hwChanged).length;
  const summary = changes.length
    ? '<div class="card"><h3>Önerilen sefer aralığı değişiklikleri</h3>' +
      '<div class="hint" style="margin-top:0">' + changedLines + " hatta " + changes.length + " dönemde sefer aralığı değişiyor.</div>" +
      '<ul class="opt-changes">' + summaryItems + "</ul></div>"
    : '<div class="card"><h3>Önerilen sefer aralığı değişiklikleri</h3><div class="hint" style="margin-top:0">Sefer aralıklarında değişiklik önerilmedi.</div></div>';
  const propRows = proposal.map((p) => {
    const fChg = p.fleet_after - p.fleet_before;
    const fCls = fChg > 0 ? "up" : fChg < 0 ? "down" : "same";
    const hws = p.headways_after.map((hv, i) => {
      const hb = hwRound(p.headways_before[i]);
      hv = hwRound(hv);
      if (hv === hb) return '<td class="num" style="color:var(--muted)">' + fmt0(hv) + "</td>";
      return '<td class="num" style="white-space:nowrap">' + fmt0(hb) + ' → <span class="prop-change ' + (hv < hb ? "down" : "up") + '">' + fmt0(hv) + "</span></td>";
    }).join("");
    return "<tr>" +
      "<td><span class=\"color-swatch\" style=\"background:" + esc((getLineById(p.id) || {}).color || "#888") + "\"></span> " + esc(p.id) + " · " + esc(p.name) + "</td>" +
      '<td class="num">' + fmt0(p.fleet_before) + " → <span class=\"prop-change " + fCls + "\">" + fmt0(p.fleet_after) + "</span></td>" +
      hws +
      "</tr>";
  }).join("");
  box.innerHTML =
    '<div class="card opt-compare"><h3>Önce / Sonra karşılaştırması</h3>' +
    '<div class="row head"><span>Gösterge</span><span class="num">Önce</span><span></span><span class="num">Sonra</span><span class="num">Değişim</span></div>' +
    cmpRows + "</div>" +
    summary +
    '<div class="card"><h3>Öneri (hat bazında)</h3>' +
    '<table class="small"><thead><tr>' +
    "<th>Hat</th><th class=\"num\">Filo önce → sonra</th>" +
    SHORT_PERIODS.map((p) => '<th class="num">' + p + " (dk)</th>").join("") +
    "</tr></thead><tbody>" + propRows + "</tbody></table>" +
    '<div class="hint">Sefer aralıkları dakika cinsinden; değişen dönemler "önce → sonra" gösterilir. Yeşil: daha sık sefer, kırmızı: daha seyrek sefer. Değişen hatlar üstte.</div></div>' +
    '<div class="btn-row">' +
    '<button class="btn btn-success" id="opt-apply">Öneriyi uygula</button>' +
    '<button class="btn btn-ghost" id="opt-discard">Yoksay</button>' +
    "</div>";
  const apply = $("#opt-apply");
  if (apply) apply.addEventListener("click", () => {
    state.lines = clone(res.lines_after);
    state.prevResult = { kpi: res.before };
    state.result = res.result_after;
    state.optResult = null;
    buildLinePolys();
    refreshStopStyles();
    renderLineList();
    renderResults();
    buildAnalysis();
    buildUnserved();
    renderOptResult(null);
    toast("Öneri uygulandı. Hatlar ve simülasyon sonucu güncellendi.", "ok");
    switchTab("sim");
  });
  const disc = $("#opt-discard");
  if (disc) disc.addEventListener("click", () => {
    state.optResult = null;
    renderOptResult(null);
    toast("Öneri yoksayıldı.", "warn");
  });
}

function renderScenPanel() {
  const box = $("#scenPanel");
  box.innerHTML =
    '<div class="card"><h3>Kaydet</h3>' +
    '<div class="fld-row">' +
    '<div class="fld" style="flex:2"><label class="fld">Senaryo adı</label><input type="text" id="scen-name" placeholder="örn: deneme_1"></div>' +
    '<div style="align-self:flex-end"><button class="btn" id="scen-save">Kaydet</button></div>' +
    "</div>" +
    '<div class="hint">Ad yalnızca harf, rakam, tire ve alt çizgi içerebilir.</div></div>' +
    '<div class="card"><h3>Mevcut senaryolar</h3><div id="scen-list"></div>' +
    '<div style="margin-top:10px"><button class="btn btn-ghost" id="scen-base">Temel senaryoya dön</button></div></div>';
  const saveBtn = $("#scen-save");
  if (saveBtn) saveBtn.addEventListener("click", saveScenario);
  const baseBtn = $("#scen-base");
  if (baseBtn) baseBtn.addEventListener("click", loadBaseScenario);
  renderScenList();
}

function renderScenList() {
  const box = $("#scen-list");
  if (!box) return;
  box.innerHTML = (state.scenarios || []).map((n) =>
    '<div class="line-item" style="margin-bottom:5px" data-name="' + esc(n) + '">' +
    '<div class="li-info"><div class="li-title">' + esc(n) + (n === state.scenario ? ' <span class="mode-badge green">aktif</span>' : "") + "</div></div>" +
    '<button class="btn btn-sm" data-act="load">Yükle</button>' +
    "</div>"
  ).join("");
  box.querySelectorAll(".line-item").forEach((it) => {
    it.addEventListener("click", (e) => {
      if (e.target.dataset.act === "load") loadScenario(it.dataset.name);
    });
  });
}

async function loadScenario(name) {
  try {
    const res = await apiGet("/api/scenarios/" + encodeURIComponent(name));
    state.lines = (res.lines || []).map(clone);
    state.params = {...state.meta.default_params, ...(res.params || {})};
    state.result = null; state.prevResult = null; renderResults(); renderSimForm();
    state.scenario = name;
    $("#scenarioName").textContent = name;
    buildLinePolys();
    refreshStopStyles();
    renderLineList();
    renderScenList();
    toast("Senaryo yüklendi: " + name, "ok");
  } catch (e) {
    toast("Senaryo yüklenemedi: " + e.message);
  }
}

async function loadBaseScenario() {
  try {
    const res = await apiGet("/api/lines");
    state.lines = res.map(clone);
    state.params = clone(state.meta.default_params);
    state.result = null; state.prevResult = null; renderResults(); renderSimForm();
    state.scenario = "base";
    $("#scenarioName").textContent = "base";
    buildLinePolys();
    refreshStopStyles();
    renderLineList();
    renderScenList();
    toast("Temel senaryoya dönüldü.", "ok");
  } catch (e) {
    toast("Temel senaryo yüklenemedi: " + e.message);
  }
}

async function saveScenario() {
  const name = $("#scen-name").value.trim();
  if (!name) { toast("Senaryo adı boş olamaz."); return; }
  try {
    await apiPost("/api/scenarios", { name: name, lines: state.lines, params: readSimParams() });
    toast("Senaryo kaydedildi: " + name, "ok");
    const list = await apiGet("/api/scenarios");
    state.scenarios = list;
    renderScenList();
    $("#scen-name").value = "";
  } catch (e) {
    toast("Senaryo kaydedilemedi: " + e.message);
  }
}

function renderDataPanel() {
  if (state.report && state.report.model_v2) { renderModelData(); return; }
  if (state.report && state.report.manulas) {
    const m = state.report.manulas;
    const box = $("#dataPanel");
    box.innerHTML =
      '<div class="notice red"><b>Simülasyon varsayımları:</b> Yolcu talebi, durak ağırlıkları, filo, kapasite, hizmet saatleri ve sefer aralıkları işletme verisi olarak doğrulanmadı.</div>' +
      '<div class="card"><h3>MANULAŞ varsayılan ağı</h3><div class="meta-grid">' +
      '<span class="mg-k">Hat kaydı</span><span class="mg-v">' + fmt0(m.route_count) + '</span>' +
      '<span class="mg-k">Durak</span><span class="mg-v">' + fmt0(m.stop_count) + '</span>' +
      '<span class="mg-k">Yol geometrisi olmayan hat</span><span class="mg-v">' + fmt0(m.routes_without_shape.length) + '</span>' +
      '<span class="mg-k">Simülasyona uygun durak dizisi olmayan hat</span><span class="mg-v">' + fmt0(m.routes_without_enough_stops.length) + '</span>' +
      '</div><div class="hint">Durak sırası ve mevcut yol çizgileri MANULAŞ hat detaylarından alınmıştır. En az iki durağı bulunmayan hatlar listelenir fakat simülasyonda pasiftir. Tek yönün durak sırası yayımlandığından dönüş yönü eklenmemiştir.</div></div>' +
      '<div class="card"><h3>Kaynak</h3><a href="' + esc(m.source) + '" target="_blank" rel="noopener">MANULAŞ otobüs hatları</a>' +
      '<div class="hint">Son aktarım: ' + esc(m.imported_at) + '</div></div>';
    return;
  }
  const box = $("#dataPanel");
  const r = state.report;
  if (!r) { box.innerHTML = '<div id="loadingNote">Veriler yükleniyor...</div>'; return; }
  const distTable = (obj, fields) => {
    const dists = Object.keys(obj || {});
    if (!dists.length) return '<div class="hint">Veri yok.</div>';
    const heads = fields.map((f) => "<th class=\"num\">" + f.label + "</th>").join("");
    const rows = dists.map((d) =>
      "<tr><td>" + esc(d) + "</td>" + fields.map((f) => '<td class="num">' + fmt0(obj[d][f.key]) + "</td>").join("") + "</tr>"
    ).join("");
    let totRow = "<tr><td><b>Toplam</b></td>";
    for (const f of fields) {
      const tot = dists.reduce((acc, d) => acc + num(obj[d][f.key]), 0);
      totRow += '<td class="num"><b>' + fmt0(tot) + "</b></td>";
    }
    totRow += "</tr>";
    return '<table class="small"><thead><tr><th>İlçe</th>' + heads + "</tr></thead><tbody>" + rows + totRow + "</tbody></table>";
  };
  const newStopsHTML = (r.new_stops || []).length
    ? '<div class="stop-seq-list">' + r.new_stops.map((s) =>
      '<div class="stop-seq-row clickable" data-id="' + esc(s.id) + '"><span class="idx"></span>' +
      '<span class="name">' + esc(s.name) + ' <span style="color:var(--muted)">(' + (SOURCE_LABELS[s.source] || esc(s.source)) + ")</span></span></div>"
    ).join("") + "</div>"
    : '<div class="hint">Yeni durak yok.</div>';
  box.innerHTML =
    '<div class="notice red"><b>Uydurulmuş (sentetik) veriler:</b> ' +
    (r.fabricated || []).map(esc).join(" · ") + "</div>" +
    '<p style="font-size:12.5px;color:var(--muted)">Durak konumları gerçektir (Manisa Büyükşehir Belediyesi Açık Veri); yolcu talebi ve talep ağırlıkları sentetik (uydurulmuş) veridir.</p>' +
    '<div class="card"><h3>Özet</h3><div class="meta-grid">' +
    '<span class="mg-k">Ana durak listesi (toplam)</span><span class="mg-v">' + fmt0(r.master_total) + "</span>" +
    '<span class="mg-k">Kapsamdaki ana durak</span><span class="mg-v">' + fmt0(r.master_in_scope) + "</span>" +
    '<span class="mg-k">Toplam durak</span><span class="mg-v">' + fmt0(r.stops_total) + "</span>" +
    "</div></div>" +
    '<div class="card"><h3>Montaj listesi (kapalı durak)</h3>' + distTable(r.montaj, [
      { key: "rows", label: "Satır" },
      { key: "parsed", label: "Çözümlenen" },
      { key: "matched_master", label: "Ana listede eşleşen" },
      { key: "added_new", label: "Yeni eklenen" },
    ]) + "</div>" +
    '<div class="card"><h3>Güzergah verisi</h3>' + distTable(r.guzergah, [
      { key: "points", label: "Nokta" },
      { key: "matched", label: "Eşleşen" },
      { key: "added_new", label: "Yeni eklenen" },
    ]) + "</div>" +
    '<div class="card"><h3>Hatlar</h3><div class="meta-grid">' +
    '<span class="mg-k">Hat sayısı</span><span class="mg-v">' + fmt0(r.lines.count) + "</span>" +
    '<span class="mg-k">Güzergah noktası</span><span class="mg-v">' + fmt0(r.lines.route_points) + "</span>" +
    '<span class="mg-k">Eşlenen nokta</span><span class="mg-v">' + fmt0(r.lines.snapped) + "</span>" +
    '<span class="mg-k">Oluşturulan durak</span><span class="mg-v">' + fmt0(r.lines.created) + "</span>" +
    "</div>" +
    (r.lines.skipped && r.lines.skipped.length
      ? '<div class="hint">Atlanan hatlar: ' + r.lines.skipped.map(esc).join(", ") + "</div>" : "") +
    "</div>" +
    (r.osm_line_21
      ? '<div class="card"><h3>OSM · 21 numaralı hat</h3><div class="meta-grid">' +
        '<span class="mg-k">Gidiş / dönüş durakları</span><span class="mg-v">' +
        fmt0(r.osm_line_21.platforms_per_direction.G) + " / " +
        fmt0(r.osm_line_21.platforms_per_direction.D) + "</span>" +
        '<span class="mg-k">Yeni OSM durakları</span><span class="mg-v">' +
        fmt0(r.osm_line_21.new_stops) + "</span>" +
        '<span class="mg-k">Kodla eşleşenler</span><span class="mg-v">' +
        fmt0(r.osm_line_21.matched_stop_codes) + "</span>" +
        '</div><div class="hint">' + esc(r.osm_line_21.note) + "</div></div>"
      : "") +
    '<div class="card"><h3>Yeni duraklar (' + (r.new_stops || []).length + ")</h3><div class=\"hint\">Durağa gitmek için satıra tıklayın.</div>" + newStopsHTML + "</div>" +
    '<div class="card"><h3>Kaynaklar</h3><ul class="links">' +
    (r.sources || []).map((s) => '<li><a href="' + esc(s.url) + '" target="_blank" rel="noopener">' + esc(s.name) + "</a></li>").join("") +
    "</ul></div>";
  box.querySelectorAll(".stop-seq-row.clickable").forEach((el) => {
    el.addEventListener("click", () => {
      const sid = el.dataset.id;
      if (!state.stops[sid]) { toast("Durak bulunamadı: " + sid); return; }
      panToStop(sid, 15);
    });
  });
}

function panToStop(sid, zoom) {
  const s = state.stops[sid];
  if (!s) { toast("Durak bulunamadı: " + sid); return; }
  map.setView([s.lat, s.lon], Math.max(map.getZoom() + 0, zoom || 15));
  map.closePopup();
  const m = stopMarkers[sid];
  if (m) m.openPopup();
}

let stopQueueChart = null;
function openStopDetail(sid) {
  state.selectedStopId = sid;
  const panel = $("#stopDetail");
  panel.classList.remove("hidden");
  updateStopDetail(sid);
}

function updateStopDetail(sid) {
  const body = $("#stopDetailBody");
  const s = state.stops[sid];
  if (!s) { body.innerHTML = '<div class="hint">Durak bulunamadı.</div>'; return; }
  const lines = linesForStop(sid);
  const res = state.result && state.result.stops[sid];
  let html =
    "<h4 style=\"margin:0 0 4px 0\">" + esc(s.name) + "</h4>" +
    '<div class="meta-grid">' +
    '<span class="mg-k">Durak no</span><span class="mg-v">' + esc(s.id) + "</span>" +
    '<span class="mg-k">Kaynak</span><span class="mg-v">' + (SOURCE_LABELS[s.source] || esc(s.source)) + "</span>" +
    '<span class="mg-k">Kapalı durak</span><span class="mg-v">' + (s.shelter ? "Evet" : "Hayır") + "</span>" +
    (s.shelter_date ? '<span class="mg-k">Montaj tarihi</span><span class="mg-v">' + esc(s.shelter_date) + "</span>" : "") +
    (s.shelter_type ? '<span class="mg-k">Tipi</span><span class="mg-v">' + esc(s.shelter_type) + "</span>" : "") +
    "</div>";
  if (lines.length) {
    html += '<div style="margin-top:8px;font-size:12px"><b>Hizmet veren hatlar:</b> ' +
      lines.map((l) => '<span class="color-swatch" style="background:' + esc(l.color || "#888") + '"></span> ' + esc(l.id)).join(" · ") + "</div>";
  }
  if (res) {
    html += '<div class="meta-grid" style="margin-top:8px">' +
      '<span class="mg-k">Ort. bekleme</span><span class="mg-v">' + fmt(res.avg_wait_min, 2) + " dk</span>" +
      '<span class="mg-k">Maks. kuyruk</span><span class="mg-v">' + fmt0(res.max_queue) + "</span>" +
      '<span class="mg-k">Biniş</span><span class="mg-v">' + fmt0(res.boardings) + "</span>" +
      '<span class="mg-k">İniş</span><span class="mg-v">' + fmt0(res.alightings) + "</span>" +
      '<span class="mg-k">Binememe olayı</span><span class="mg-v">' + fmt0(res.denied_events) + "</span>" +
      '<span class="mg-k">Binemeyen benzersiz kişi</span><span class="mg-v">' + fmt0(res.denied_unique_passengers) + "</span>" +
      '<span class="mg-k">Vazgeçen / bitişte bekleyen</span><span class="mg-v">' + fmt0(res.abandoned) + " / " + fmt0(res.waiting_end) + "</span>" +
      "</div>";
    html += '<div class="chart-box" style="height:150px"><canvas id="stopQueueChart"></canvas></div>';
  } else {
    html += '<div class="hint" style="margin-top:8px">Bu durak için simülasyon sonucu yok (önce simülasyon çalıştırın).</div>';
  }
  html += '<div id="stop-context" class="notice">Çevre verisi yükleniyor...</div>';
  body.innerHTML = html;
  apiGet("/api/model/context/" + encodeURIComponent(sid)).then(c => { if (state.selectedStopId === sid && $("#stop-context")) $("#stop-context").textContent = "Çevre verisi: " + (c.status === "derived_osm" ? "OSM nesnelerinden türetilmiş" : "Veri yok; varsayım") + ". Nüfus: " + (c.population == null ? "bilinmiyor" : c.population) + ". 600 m özellik sayımları: " + JSON.stringify(c.features || {}); }).catch(e => toast(e.message));
  if (res) {
    renderStopQueueChart(res);
  } else if (stopQueueChart) {
    stopQueueChart.destroy();
    stopQueueChart = null;
  }
}

function renderStopQueueChart(res) {
  const canvas = $("#stopQueueChart");
  if (!canvas) return;
  if (typeof Chart === "undefined") {
    canvas.parentElement.innerHTML = '<div class="hint">Chart.js yüklenemedi.</div>';
    return;
  }
  if (stopQueueChart) stopQueueChart.destroy();
  const times = state.result ? state.result.times || [] : [];
  stopQueueChart = new Chart(canvas, {
    type: "line",
    data: {
      labels: times,
      datasets: [{
        label: "Kuyruk",
        data: res.queue || [],
        borderColor: "#dc2626",
        backgroundColor: "rgba(220,38,38,.12)",
        tension: 0.3,
        pointRadius: 0,
        fill: true,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { maxTicksLimit: 6, font: { size: 9 } } },
        y: { title: { display: true, text: "kişi" }, ticks: { font: { size: 9 } } },
      },
    },
  });
}

function closeStopDetail() {
  $("#stopDetail").classList.add("hidden");
  state.selectedStopId = null;
  if (stopQueueChart) { stopQueueChart.destroy(); stopQueueChart = null; }
  map.closePopup();
}

async function loadAll() {
  const p = [
    apiGet("/api/meta"),
    apiGet("/api/stops"),
    apiGet("/api/lines"),
    apiGet("/api/datareport"),
    apiGet("/api/scenarios"),
  ];
  let loaded = 0;
  try {
    const results = await Promise.all(p);
    state.meta = results[0];
    state.stopsArr = results[1];
    results[1].forEach((s) => { state.stops[s.id] = s; });
    state.lines = results[2].map(clone);
    state.report = results[3];
    state.scenarios = results[4];
    $("#scenarioName").textContent = "base";
    loaded = 5;
  } catch (e) {
    toast(e.message);
  }
  if (loaded === 0 || !state.meta) {
    toast("Veriler yüklenemedi. Backend (app.py) çalışıyor mu?");
    return;
  }
  initMap();
  buildStops();
  buildLinePolys();
  renderLineList();
  renderSimForm();
  renderOptPanel();
  renderScenPanel();
  renderDataPanel();
  if (state.meta && state.meta.center) map.setView(state.meta.center, 13);
}

function initEvents() {
  $$(".tab-btn").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });
  $("#btnSelectAll") && $("#btnSelectAll").addEventListener("click", () => setAllActive(true));
  $("#btnSelectNone") && $("#btnSelectNone").addEventListener("click", () => setAllActive(false));
  $("#closeStopDetail").addEventListener("click", closeStopDetail);
  $("#observation-compare").addEventListener("click", compareObservations);
  initSidebarResize();
}

const SIDEBAR_MIN_W = 300;
const SIDEBAR_KEY = "sidebarWidth";
let mapResizeRaf = 0;

function scheduleMapResize() {
  if (!map || mapResizeRaf) return;
  mapResizeRaf = requestAnimationFrame(() => {
    mapResizeRaf = 0;
    if (map) map.invalidateSize();
  });
}

function setSidebarWidth(px, save) {
  const max = Math.max(SIDEBAR_MIN_W, window.innerWidth - 320);
  const w = Math.round(Math.min(max, Math.max(SIDEBAR_MIN_W, px)));
  document.documentElement.style.setProperty("--sidebar-w", w + "px");
  if (save) {
    try { localStorage.setItem(SIDEBAR_KEY, String(w)); } catch (e) { /* depolama kapalı */ }
  }
  scheduleMapResize();
}

function initSidebarResize() {
  const handle = $("#sidebarResizer");
  const sidebar = $("#sidebar");
  let saved = null;
  try { saved = parseInt(localStorage.getItem(SIDEBAR_KEY), 10); } catch (e) { /* depolama kapalı */ }
  if (Number.isFinite(saved)) setSidebarWidth(saved, false);

  handle.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    handle.classList.add("dragging");
    document.body.classList.add("resizing");
    const left = sidebar.getBoundingClientRect().left;
    const move = (ev) => setSidebarWidth(ev.clientX - left, false);
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      handle.classList.remove("dragging");
      document.body.classList.remove("resizing");
      setSidebarWidth(sidebar.getBoundingClientRect().width, true);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
  });
  handle.addEventListener("dblclick", () => {
    document.documentElement.style.removeProperty("--sidebar-w");
    try { localStorage.removeItem(SIDEBAR_KEY); } catch (e) { /* depolama kapalı */ }
    scheduleMapResize();
  });
  handle.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 80 : 20;
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    setSidebarWidth(sidebar.getBoundingClientRect().width + (e.key === "ArrowRight" ? step : -step), true);
  });
  let winResizeRaf = 0;
  window.addEventListener("resize", () => {
    if (winResizeRaf) return;
    winResizeRaf = requestAnimationFrame(() => {
      winResizeRaf = 0;
      setSidebarWidth(sidebar.getBoundingClientRect().width, false);
    });
  });
}

window.addEventListener("DOMContentLoaded", () => {
  initEvents();
  loadAll();
});
