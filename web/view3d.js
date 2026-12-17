/* Isoterra 3D site-planning view: Google Open Buildings footprints extruded to satellite-derived heights. */
(() => {
  let m3 = null, BLDG = null, BLDG_ID = null, on = false, ready = false, which = "proposal";
  const rgb = a => `rgb(${a[0]},${a[1]},${a[2]})`;
  const M_LAT = 110574, mLon = lat => 111320 * Math.cos(lat * Math.PI / 180);

  // deterministic pseudo-random so trees don't jump around between renders
  const rnd = seed => () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  function poly(lon, lat, rx, ry, n = 8, rot = 0) {
    const pts = [];
    for (let k = 0; k <= n; k++) { const t = rot + 2 * Math.PI * k / n; pts.push([lon + Math.cos(t) * rx / mLon(lat), lat + Math.sin(t) * ry / M_LAT]); }
    return [pts];
  }
  const rect = (w, s, e, n) => [[[w, s], [e, s], [e, n], [w, n], [w, s]]];
  const F = (coords, props) => ({type: "Feature", geometry: {type: "Polygon", coordinates: coords}, properties: props});

  function init() {
    m3 = new maplibregl.Map({
      container: "map3d", attributionControl: {compact: true},
      style: {version: 8, sources: {
          sat: {type: "raster", tileSize: 256, attribution: "Imagery © Esri · Buildings: Google Open Buildings",
                tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"]}},
        layers: [{id: "sky", type: "background", paint: {"background-color": "#0a0c10"}}, {id: "sat", type: "raster", source: "sat", paint: {"raster-brightness-max": 0.95, "raster-saturation": -0.1}}]},
      center: [77.6, 12.93], zoom: 16, pitch: 60, bearing: -20, maxPitch: 80, antialias: true});
    m3.addControl(new maplibregl.NavigationControl({visualizePitch: true}), "top-left");
    m3.on("load", () => {
      const empty = {type: "FeatureCollection", features: []};
      ["bld", "obj", "ground", "rings"].forEach(id => m3.addSource(id, {type: "geojson", data: empty}));
      m3.addLayer({id: "ground", type: "fill", source: "ground", paint: {"fill-color": ["get", "col"], "fill-opacity": ["get", "op"]}});
      m3.addLayer({id: "rings", type: "line", source: "rings", paint: {"line-color": ["get", "col"], "line-width": 2, "line-dasharray": [2, 2]}});
      m3.addLayer({id: "bld", type: "fill-extrusion", source: "bld", paint: {
        "fill-extrusion-color": ["get", "col"], "fill-extrusion-height": ["get", "h"], "fill-extrusion-base": 0,
        "fill-extrusion-opacity": 0.92, "fill-extrusion-vertical-gradient": true}});
      m3.addLayer({id: "obj", type: "fill-extrusion", source: "obj", paint: {
        "fill-extrusion-color": ["get", "col"], "fill-extrusion-height": ["get", "h"], "fill-extrusion-base": ["get", "b"],
        "fill-extrusion-opacity": 0.95}});
      m3.on("click", "bld", e => {
        const p = e.features[0].properties, i = p.cell;
        const t = A.layers.lst_day[i], nt = A.layers.lst_night[i];
        new maplibregl.Popup({maxWidth: "280px"}).setLngLat(e.lngLat).setHTML(`<b>Building</b> · ${fmt(p.h, 1)} m tall (~${Math.max(1, Math.round(p.h / 3.3))} floor${Math.round(p.h / 3.3) > 1 ? "s" : ""}) · ${fmt(p.area, 0)} m² footprint
          <div class="muted">Block surface temperature: ${fmt(t, 1)} °C day · ${fmt(nt, 1)} °C night</div>${p.note ? `<div style="margin-top:4px">${p.note}</div>` : ""}`).addTo(m3);
      });
      m3.on("mouseenter", "bld", () => m3.getCanvas().style.cursor = "pointer");
      m3.on("mouseleave", "bld", () => m3.getCanvas().style.cursor = "");
      ready = true; paint();
    });
  }

  let loading = null, loadingId = null;
  function loadBuildings() {
    if (BLDG && BLDG_ID === A.id) return Promise.resolve(true);
    const id = A.id;
    if (loadingId !== id) { loadingId = id; loading = fetchBuildings(id).finally(() => { if (loadingId === id) loadingId = null; }); }
    return loading;
  }
  async function fetchBuildings(id) {
    status("Loading 3D buildings…");
    for (let k = 0; k < 60; k++) {
      let r;
      try { r = await fetch(`/api/area/${id}/buildings`).then(x => x.json()); } catch (e) { status("3D buildings unavailable right now"); return false; }
      if (id !== A.id) return false;
      if (r.type === "FeatureCollection") { BLDG = r; BLDG_ID = id; status(""); return true; }
      if (String(r.status).startsWith("error")) { status("3D buildings unavailable: " + r.status); return false; }
      status(`Fetching building footprints & heights from Google Open Buildings via Earth Engine… (first time only, ~40 s)`);
      await new Promise(res => setTimeout(res, 3000));
      if (!on) return false;
    }
    return false;
  }
  function status(t) { const el = $("#s3d"); el.textContent = t; el.classList.toggle("hidden", !t); }

  let gridLegend = "";   // legend of whichever layer is painted on the ground
  let lastUrl = null;
  async function groundImage() {   // the 2D grid image, rebuilt as 30 m ground tiles under the extruded buildings
    if (!gridImg) return;
    const url = gridImg._url;
    if (url === lastUrl && m3.getSource("heatcells")) return;
    lastUrl = url;
    const img = new Image(); img.src = url; await img.decode();
    if (url !== lastUrl) return;
    const n = A.n, c = document.createElement("canvas"); c.width = c.height = n;
    const x = c.getContext("2d"); x.drawImage(img, 0, 0, n, n);
    const px = x.getImageData(0, 0, n, n).data, [[S, W], [N, E]] = A.meta.bounds;
    const dy = (N - S) / n, dx = (E - W) / n, feats = [];
    for (let r = 0; r < n; r++) for (let q = 0; q < n; q++) {      // canvas row 0 = north
      const k = (r * c.width + q) * 4; if (px[k + 3] < 10) continue;
      const t = N - r * dy, l = W + q * dx;
      feats.push({type: "Feature", properties: {col: `rgb(${px[k]},${px[k + 1]},${px[k + 2]})`, a: px[k + 3] / 255},
        geometry: {type: "Polygon", coordinates: [[[l, t - dy], [l + dx, t - dy], [l + dx, t], [l, t], [l, t - dy]]]}});
    }
    const fc = {type: "FeatureCollection", features: feats};
    if (m3.getSource("heatcells")) m3.getSource("heatcells").setData(fc);
    else {
      m3.addSource("heatcells", {type: "geojson", data: fc});
      m3.addLayer({id: "heatcells", type: "fill", source: "heatcells",
        paint: {"fill-color": ["get", "col"], "fill-opacity": ["*", 0.72, ["get", "a"]], "fill-antialias": false}}, "ground");
    }
  }

  function paint() {
    if (!ready || !BLDG || !A) return;
    if (BLDG_ID !== A.id) { loadBuildings().then(ok => { if (ok && on) { const c = L.latLngBounds(A.meta.bounds).getCenter(); m3.jumpTo({center: [c.lng, c.lat]}); paint(); } }); return; }
    const tab = $(".tabs button.on").dataset.tab, feats = BLDG.features, objs = [], ground = [], rings = [];
    let legendHtml = "";
    groundImage();
    let bld;
    if (tab === "cool" && OPT) {
      const C = SUIT.catalog, byCell = {};
      OPT.picks.forEach(p => (byCell[p.i] ||= {})[p.key] = p);
      bld = feats.map(f => { const c = byCell[f.properties.cell] || {};
        const k = c.cool_roofs ? "cool_roofs" : c.green_roofs ? "green_roofs" : null;
        return {...f, properties: {...f.properties, col: k ? C[k].color : "#4a5262", note: k ? `<b style="color:${C[k].color}">■</b> ${C[k].name} in plan: ${fmt(c[k].units, 0)} m² in this block` : ""}}; });
      Object.entries(byCell).forEach(([i, ps]) => {
        const [[s, w], [n, e]] = cellBounds(+i), r = rnd(+i + 7);
        for (const k of ["street_trees", "tree_clusters", "miyawaki"]) {
          if (!ps[k]) continue;
          const cnt = k === "miyawaki" ? Math.min(30, Math.round(ps[k].units / 12)) : Math.min(14, ps[k].units);
          for (let t = 0; t < cnt; t++) {
            const lon = w + (e - w) * (0.1 + 0.8 * r()), lat = s + (n - s) * (0.1 + 0.8 * r()), hgt = k === "miyawaki" ? 6 + 4 * r() : 8 + 5 * r();
            objs.push(F(poly(lon, lat, 1.4, 1.4, 6), {col: "#5b3a1e", h: hgt * 0.45, b: 0}));                       // trunk
            objs.push(F(poly(lon, lat, k === "street_trees" ? 3.2 : 3.8, k === "street_trees" ? 3.2 : 3.8, 10, r()), {col: C[k].color, h: hgt, b: hgt * 0.45})); // crown
          }
        }
        if (ps.shade) { const cx = (w + e) / 2, cy = (s + n) / 2; objs.push(F(poly(cx, cy, 7, 5, 4, Math.PI / 4), {col: C.shade.color, h: 4.2, b: 3.6})); }
        for (const k of ["cool_pavement", "permeable"]) if (ps[k]) ground.push(F(rect(w, s, e, n), {col: C[k].color, op: 0.55}));
      });
      const used = [...new Set(OPT.picks.map(p => p.key))];
      legendHtml = (optView !== "plan" || suitKey ? gridLegend : "") + `<div class="t">3D · sited interventions</div><div class="planleg">${used.map(k => `<span><i style="background:${C[k].color}"></i>${C[k].name}</span>`).join("")}<span><i style="background:#4a5262"></i>Other buildings</span></div>`;
    } else if (tab === "build" && lastImpact) {
      const r = lastImpact, q = r.body, plot = new Set(r.cells);
      bld = feats.filter(f => !plot.has(f.properties.cell)).map(f => ({...f, properties: {...f.properties, col: "#6b7482"}}));
      // plot bounding box → proposed block (footprint share of plot, centred) and the least-cost redesign beside it as a ghost
      let w = 999, s = 999, e = -999, n = -999;
      r.cells.forEach(i => { const [[a, b], [c, d]] = cellBounds(i); s = Math.min(s, a); w = Math.min(w, b); n = Math.max(n, c); e = Math.max(e, d); });
      const best = r.alternatives[r.alternatives.length - 1].spec, show = which === "redesign" ? best : q;
      const sc = Math.sqrt(show.cover), cx = (w + e) / 2, cy = (s + n) / 2, hw = (e - w) * sc / 2, hh = (n - s) * sc / 2;
      const pc = which === "redesign" ? "#19c3a6" : "#ff8a1f";
      ground.push(F(rect(w, s, e, n), {col: pc, op: 0.2}));
      objs.push(F(rect(cx - hw, cy - hh, cx + hw, cy + hh), {col: pc, h: show.floors * 3.3, b: 0}));
      const kept = r.alternatives[which === "redesign" ? r.alternatives.length - 1 : 0].trees_kept;
      const rr = rnd(r.cells[0] + 3), nT = Math.min(80, Math.round(kept));
      for (let t = 0; t < nT; t++) {   // trees kept on the open part of the plot
        let lon, lat, k = 0;
        do { lon = w + (e - w) * rr(); lat = s + (n - s) * rr(); k++; } while (k < 20 && Math.abs(lon - cx) < hw + 0.00003 && Math.abs(lat - cy) < hh + 0.00003);
        objs.push(F(poly(lon, lat, 3.5, 3.5, 10, rr()), {col: "#2e9e4f", h: 11, b: 4})); objs.push(F(poly(lon, lat, 1.2, 1.2, 6), {col: "#5b3a1e", h: 4, b: 0}));
      }
      const c0 = {lat: cy, lng: cx}, half = (q.size + 0.5) * 30;
      [[100, "#ff4d4f"], [250, "#ff8a1f"], [500, "#ffd166"]].forEach(([rad, col]) =>
        rings.push({type: "Feature", geometry: {type: "LineString", coordinates: poly(c0.lng, c0.lat, rad + half, rad + half, 72)[0]}, properties: {col}}));
      legendHtml = `<div class="t">3D · ${which === "redesign" ? "least-cost redesign" : "original proposal"}</div>
        <div class="seg small" id="which3d"><button data-w="proposal" class="${which === "proposal" ? "on" : ""}">Proposal</button><button data-w="redesign" class="${which === "redesign" ? "on" : ""}">Redesign</button></div>
        <div class="planleg"><span><i style="background:${pc}"></i>${show.floors} floors · ${Math.round(show.cover * 100)}% footprint · ${fmt(kept, 0)} trees kept</span>
        <span><i style="background:#ff4d4f"></i>100 / 250 / 500 m zones</span></div>
        <div class="muted small">Ground colour: ${RAMPS[baView === "before" || baView === "after" ? "lst_day" : "warm"].name}</div>`;
    } else {
      bld = feats.map(f => ({...f, properties: {...f.properties, col: "#6b7482"}}));
      legendHtml = gridLegend + `<div class="muted small">3D · shown on the ground between the grey buildings</div>`;
    }
    m3.getSource("bld").setData({type: "FeatureCollection", features: bld});
    m3.getSource("obj").setData({type: "FeatureCollection", features: objs});
    m3.getSource("ground").setData({type: "FeatureCollection", features: ground});
    m3.getSource("rings").setData({type: "FeatureCollection", features: rings});
    $("#legend").innerHTML = legendHtml + `<div class="muted small" style="margin-top:4px">${fmt(feats.length, 0)} buildings · Google Open Buildings footprints + 2023 satellite-derived heights (not LiDAR)</div>`;
  }

  document.addEventListener("click", e => { const b = e.target.closest("#which3d button"); if (b) { which = b.dataset.w; paint(); } });

  async function open3d() {
    if (!A) return;
    on = true; $("#map3d").classList.remove("hidden"); $("#layerCtl").classList.add("min"); $("#btn3d").classList.add("on"); $("#btn3d").textContent = "2D";
    if (!m3) init();
    const c = map.getCenter(), inside = L.latLngBounds(A.meta.bounds).contains(c);
    let ctr = inside ? c : L.latLngBounds(A.meta.bounds).getCenter();
    const tab = $(".tabs button.on").dataset.tab;
    if (tab === "build" && plotCenter != null) ctr = L.latLngBounds(cellBounds(plotCenter)).getCenter();
    m3.resize(); m3.jumpTo({center: [ctr.lng, ctr.lat], zoom: Math.max(16.3, map.getZoom() - 0.3), pitch: 58, bearing: -20});
    if (await loadBuildings()) paint();
  }
  function close3d() {
    on = false; $("#map3d").classList.add("hidden"); $("#btn3d").classList.remove("on"); $("#btn3d").textContent = "3D"; status("");
    if (m3) { const c = m3.getCenter(); map.setView([c.lat, c.lng], Math.round(m3.getZoom() + 0.5)); }
    if (typeof showTab === "function") showTab($(".tabs button.on").dataset.tab);   // restore 2D legend and overlays
  }
  $("#btn3d").onclick = () => on ? close3d() : open3d();
  // repaint when the plan / impact / grid changes
  window.refresh3d = () => on && paint();
  window.view3d = {map: () => m3, isOn: () => on};
  const _fly = map.flyTo.bind(map);   // table rows / priority lists fly the 3D camera too
  map.flyTo = (ll, z, o) => { if (on && m3) { const c = L.latLng(ll); m3.flyTo({center: [c.lng, c.lat], zoom: Math.min(18.5, (z || 17) + 0.3), pitch: 58, duration: 1400}); } return _fly(ll, z, o); };
  const _drawGrid = window.drawGrid;
  window.drawGrid = function (...a) { _drawGrid.apply(this, a); gridLegend = $("#legend").innerHTML; if (on) setTimeout(paint, 0); };
})();
