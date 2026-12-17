/* Canyon heat study: 4 m trapped-heat mapping between buildings, in 3D. */
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const fmt = (v, d = 1) => Number(v).toLocaleString("en-IN", {maximumFractionDigits: d, minimumFractionDigits: d});
const kpi = (k, v, d = "", c = "") => `<div class="kpi"><div class="k">${k}</div><div class="v ${c}">${v}</div>${d ? `<div class="d">${d}</div>` : ""}</div>`;
const CID = new URLSearchParams(location.search).get("id") || "basavanagudi";
const RAMP = {
  trap: {pal: ["#1b1033", "#5b1d7a", "#b8326e", "#f26b38", "#ffd23f"], lo: 0, hi: 1, unit: "index", name: "Trapped-heat index (open ground)"},
  night: {pal: ["#0b1d51", "#3b2c6b", "#8e2c8b", "#e2466f", "#ffb347"], lo: 0, hi: 10, unit: "°C", name: "Night trapping potential, Oke ΔT max"},
  svf: {pal: ["#2b0f0f", "#7a2318", "#d9622b", "#f5d491", "#e8f4ff"], lo: 0.3, hi: 1, unit: "", name: "Sky view factor (1 = open sky)"},
  lst: {pal: ["#0b1d51", "#2c5aa0", "#59a5d8", "#f6f6bd", "#fdb64e", "#f0592a", "#b3001b"], lo: null, hi: null, unit: "°C", name: "Observed day surface temp (Landsat)"},
  hw: {pal: ["#0f2027", "#2c5364", "#6a8caf", "#f1c40f", "#e67e22", "#c0392b"], lo: 0, hi: 2, unit: "H/W", name: "Canyon aspect ratio H/W"},
};
let D, m3, mode = "trap";

function interp(pal, t) {
  t = Math.max(0, Math.min(1, t)); const x = t * (pal.length - 1), i = Math.min(Math.floor(x), pal.length - 2), f = x - i;
  const h = c => [1, 3, 5].map(k => parseInt(c.slice(k, k + 2), 16)), a = h(pal[i]), b = h(pal[i + 1]);
  return a.map((v, k) => Math.round(v + (b[k] - v) * f));
}
const [NY, NX] = [() => D.shape[0], () => D.shape[1]];

function canvasFor(key) {
  const R = RAMP[key], v = D.layers[key], bld = D.layers.bld, c = document.createElement("canvas");
  c.width = NX(); c.height = NY(); const ctx = c.getContext("2d"), im = ctx.createImageData(c.width, c.height);
  for (let i = 0; i < v.length; i++) {
    const k = i * 4;
    if (bld[i] > 0.5 || v[i] < -0.5 || (key === "trap" && v[i] < 0.2)) { im.data[k + 3] = 0; continue; }
    const [r, g, b] = interp(R.pal, (v[i] - R.lo) / (R.hi - R.lo));
    im.data[k] = r; im.data[k + 1] = g; im.data[k + 2] = b; im.data[k + 3] = key === "trap" ? 150 : 205;
  }
  ctx.putImageData(im, 0, 0); return c.toDataURL();
}

function volumes() {   // 4 m columns of trapped heat standing between the buildings
  const [[s, w], [n, e]] = D.bounds, dy = (n - s) / NY(), dx = (e - w) / NX(), v = D.layers.trap, f = [];
  for (let y = 0; y < NY(); y++) for (let x = 0; x < NX(); x++) {
    const i = y * NX() + x; if (v[i] < 0.3 || D.layers.bld[i] > 0.5) continue;
    const top = n - y * dy, left = w + x * dx;
    f.push({type: "Feature", properties: {h: 1 + v[i] * 16, c: `rgb(${interp(RAMP.trap.pal, v[i]).join(",")})`},
      geometry: {type: "Polygon", coordinates: [[[left, top - dy], [left + dx, top - dy], [left + dx, top], [left, top], [left, top - dy]]]}});
  }
  return {type: "FeatureCollection", features: f};
}

function legend() {
  const R = RAMP[mode];
  $("#cleg").innerHTML = `<b>${R.name}</b><div class="ramp" style="background:linear-gradient(90deg,${R.pal.join(",")})"></div>
    <div class="ticks"><span>${fmt(R.lo, 1)}</span><span>${fmt((R.lo + R.hi) / 2, 1)}</span><span>${fmt(R.hi, 1)} ${R.unit}</span></div>
    <div class="muted" style="margin-top:5px">${mode === "trap" ? "Columns stand only on open ground between buildings (index ≥ 0.3), height ∝ trapped heat. " : ""}Buildings: Open Buildings 2.5D heights.</div>`;
}

function setMode(m) {
  if (!m3.getSource("g") || !m3.getLayer("vol")) return;   // map still loading
  mode = m; $$("#mode button").forEach(b => b.classList.toggle("on", b.dataset.m === m));
  const [[s, w], [n, e]] = D.bounds;
  m3.getSource("g").updateImage({url: canvasFor(m), coordinates: [[w, n], [e, n], [e, s], [w, s]]});
  m3.setLayoutProperty("vol", "visibility", m === "trap" ? "visible" : "none");

  legend();
}

function pick(ll) {
  const [[s, w], [n, e]] = D.bounds;
  if (ll.lat < s || ll.lat > n || ll.lng < w || ll.lng > e) return null;
  const y = Math.min(NY() - 1, Math.floor((n - ll.lat) / (n - s) * NY())), x = Math.min(NX() - 1, Math.floor((ll.lng - w) / (e - w) * NX()));
  return y * NX() + x;
}

async function main() {
  D = await fetch(`/api/canyon/${CID}`).then(r => r.json());
  RAMP.lst.lo = D.lst_range[0]; RAMP.lst.hi = D.lst_range[1];
  $("#ttl").textContent = `${D.name}, Bengaluru: heat trapped between buildings`;
  $("#sub").textContent = `${D.size_m} × ${D.size_m} m · ${D.res_m} m grid (${D.shape[0]} × ${D.shape[1]}) · ${D.landsat_scenes} Landsat summer scenes · ${D.lat.toFixed(4)}°N ${D.lon.toFixed(4)}°E`;
  const ev = D.evidence, enc = ev.filter(b => parseFloat(b.band) < 0.8), opn = ev.filter(b => parseFloat(b.band) >= 0.9);
  const mean = a => a.reduce((x, b) => x + b.lst * b.n, 0) / a.reduce((x, b) => x + b.n, 0);
  const gap = mean(enc) - mean(opn);
  const S = D.survey, me = S.find(r => r.name === D.name), shiv = S.find(r => r.name === "Shivajinagar");
  // same tree map (ESA WorldCover) as the comparison below, so the two figures agree
  $("#ck").innerHTML = kpi("Trees", `${fmt((me?.tree ?? D.tree_cover) * 100, 0)}%`, "of the ground", "good") + kpi("Buildings", `${fmt(D.building_cover * 100, 0)}%`, `avg ${fmt(D.mean_height, 0)} m tall`) +
    kpi("Enclosed spots", `+${fmt(gap, 1)}°`, "hotter than open ground", "hot") + kpi("Calm nights", `up to +${fmt(D.night_pot_p95, 0)}°`, "in the tightest gaps", "bad");
  $("#why").innerHTML = `
    <li><b>Most trees for its buildings</b> of ${S.length} Bengaluru neighbourhoods checked: ${fmt(me.tree * 100, 0)}% trees vs ${fmt(me.bld * 100, 0)}% buildings. The only one where trees win.</li>
    <li><b>Real street canyons</b>: 2–4 storey buildings (avg ${fmt(me.h, 0)} m) on narrow lanes, so some spots are open and some are boxed in.</li>
    <li><b>Biggest temperature spread</b> inside the area, so the effect of buildings shows up clearly. For contrast, ${shiv.name} (${fmt(shiv.tree * 100, 0)}% trees) is ${fmt(shiv.lst - me.lst, 1)} °C hotter.</li>`;
  $("#svy tbody").innerHTML = S.map(r => `<tr class="${r.name === D.name ? "pick" : r.name === "Shivajinagar" ? "contrast" : ""}"><td>${r.name}</td><td>${fmt(r.tree * 100, 0)}%</td><td>${fmt(r.bld * 100, 0)}%</td><td>${fmt(r.ratio, 2)}</td><td>${fmt(r.h, 1)}</td><td>${fmt(r.lst, 1)}</td></tr>`).join("");
  Chart.defaults.color = "#7c8797"; Chart.defaults.borderColor = "#242b37";
  new Chart($("#evc"), {type: "bar", data: {labels: ev.map(b => b.band), datasets: [{data: ev.map(b => b.lst),
      backgroundColor: ev.map(b => parseFloat(b.band) < 0.8 ? "#f26b38" : parseFloat(b.band) < 0.9 ? "#fdb64e" : "#59a5d8")}]},
    options: {plugins: {legend: {display: false}, tooltip: {callbacks: {afterLabel: c => `${fmt(ev[c.dataIndex].n, 0)} pixels (${fmt(ev[c.dataIndex].n * 16, 0)} m²)`}}},
      scales: {x: {title: {display: true, text: "sky view factor of the spot (low = enclosed)"}}, y: {min: Math.floor(Math.min(...ev.map(b => b.lst)) - 0.5), title: {display: true, text: "mean surface temp °C"}}}}});
  $("#evt").innerHTML = `Bare ground boxed in by buildings averages <b>${fmt(mean(enc), 1)} °C</b>, against <b>${fmt(mean(opn), 1)} °C</b> where it sees open sky (Landsat, summer).`;
  $("#pks").innerHTML = D.pockets.slice(0, 5).map((p, k) => `<div class="pk" data-k="${k}"><div class="h"><span>#${k + 1} · ${fmt(p.area_m2, 0)} m² pocket</span><span style="color:#f26b38">${fmt(p.lst, 1)} °C</span></div>
    <div class="m">${fmt(p.svf * 100, 0)}% open sky · walls ${fmt(p.wall_h, 0)} m · up to +${fmt(p.night, 0)}° on calm nights</div><ul>${p.fix.slice(0, 2).map(f => `<li>${f.split(" (")[0]}</li>`).join("")}</ul></div>`).join("");

  m3 = new maplibregl.Map({container: "cmap", center: [D.lon, D.lat], zoom: 17.1, pitch: 60, bearing: -25, antialias: true, maxPitch: 80,
    style: {version: 8, sources: {sat: {type: "raster", tileSize: 256, maxzoom: 19, attribution: "Imagery © Esri · Buildings: Google Open Buildings 2.5D",
      tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"]}},
      layers: [{id: "bg", type: "background", paint: {"background-color": "#0a0c10"}}, {id: "sat", type: "raster", source: "sat", paint: {"raster-saturation": -0.35, "raster-brightness-max": 0.8}}]}});
  m3.addControl(new maplibregl.NavigationControl({visualizePitch: true}), "top-left");
  m3.on("load", async () => {
    const [[s, w], [n, e]] = D.bounds;
    m3.addSource("g", {type: "image", url: canvasFor("trap"), coordinates: [[w, n], [e, n], [e, s], [w, s]]});
    m3.addLayer({id: "g", type: "raster", source: "g", paint: {"raster-resampling": "nearest", "raster-opacity": 0.9}});
    m3.addSource("box", {type: "geojson", data: {type: "Feature", geometry: {type: "LineString", coordinates: [[w, s], [e, s], [e, n], [w, n], [w, s]]}}});
    m3.addLayer({id: "box", type: "line", source: "box", paint: {"line-color": "#ff8a1f", "line-width": 2, "line-dasharray": [3, 2]}});
    m3.addSource("vol", {type: "geojson", data: volumes()});
    m3.addLayer({id: "vol", type: "fill-extrusion", source: "vol", paint: {"fill-extrusion-color": ["get", "c"], "fill-extrusion-height": ["get", "h"], "fill-extrusion-opacity": 0.85}});
    const B = await fetch(`/api/canyon/${CID}/buildings`).then(r => r.json());
    m3.addSource("b", {type: "geojson", data: B});
    m3.addLayer({id: "b", type: "fill-extrusion", source: "b", paint: {
      "fill-extrusion-color": ["interpolate", ["linear"], ["get", "h"], 3, "#5d6675", 10, "#7d8796", 20, "#a3acb9"],
      "fill-extrusion-height": ["get", "h"], "fill-extrusion-opacity": 1}});
    $("#sub").textContent += ` · ${B.features.length} buildings`;
    legend();
  });
  m3.on("click", e => {
    const i = pick(e.lngLat); if (i == null) return;
    const L = D.layers;
    if (L.bld[i] > 0.5) return new maplibregl.Popup().setLngLat(e.lngLat).setHTML(`<b>Building</b><div class="muted">Roof pixel. Trapping is assessed on the open ground around it.</div>`).addTo(m3);
    const t = L.trap[i], why = [];
    if (L.svf[i] < 0.7) why.push(`walls and trees hide ${fmt((1 - L.svf[i]) * 100, 0)}% of the sky`);
    if (L.hw[i] > 0.8) why.push(`deep canyon (H/W ${fmt(L.hw[i], 1)})`);
    if (L.tree[i] < 0.2) why.push("no tree shade");
    new maplibregl.Popup().setLngLat(e.lngLat).setHTML(`<b>${t > 0.6 ? "Heat trap" : t > 0.35 ? "Partly enclosed" : "Ventilated / open"}</b> · index ${fmt(t, 2)}
      <div class="pv" style="margin-top:6px"><span>Sky view factor</span><span>${fmt(L.svf[i], 2)}</span><span>Canyon H/W</span><span>${fmt(L.hw[i], 2)}</span>
      <span>Tree canopy</span><span>${fmt(L.tree[i] * 100, 0)}%</span><span>Day surface temp</span><span>${fmt(L.lst[i], 1)} °C</span>
      <span>Night trapping (Oke)</span><span>+${fmt(L.night[i], 1)} °C</span></div>${why.length ? `<div class="muted" style="margin-top:6px">Why: ${why.join(", ")}.</div>` : ""}`).addTo(m3);
  });
  $$("#mode button").forEach(b => b.onclick = () => setMode(b.dataset.m));
  $$(".pk").forEach(el => el.onclick = () => { const p = D.pockets[+el.dataset.k];
    m3.flyTo({center: [p.lon, p.lat], zoom: 18.6, pitch: 62, bearing: m3.getBearing() + 40, duration: 1500});
    new maplibregl.Popup().setLngLat([p.lon, p.lat]).setHTML(`<b>Pocket #${+el.dataset.k + 1}</b> · ${fmt(p.area_m2, 0)} m²<div class="pv" style="margin-top:6px">
      <span>Sky view</span><span>${p.svf}</span><span>H/W</span><span>${p.hw}</span><span>Surrounding walls</span><span>${p.wall_h} m</span>
      <span>Surface temp</span><span>${p.lst} °C</span><span>Night trapping</span><span>+${p.night} °C</span></div>`).addTo(m3); });
}
main().catch(e => { console.warn(e); $("#ttl").textContent = "Could not load the canyon study. Check the server and reload."; });
