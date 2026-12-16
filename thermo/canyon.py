"""Canyon heat study: where heat is trapped *between* buildings, at 4 m, for one small neighbourhood.

Geometry comes only from Google Open Buildings 2.5D Temporal (2023): building presence + height at 4 m.
From it we compute, for every open-ground pixel:
  * sky view factor (SVF) from horizon angles in 16 directions (how much open sky a spot "sees"),
  * canyon aspect ratio H/W and distance to the nearest wall.
Observed heat: Landsat 8/9 summer surface temperature (30 m) and Sentinel-2 tree canopy (10 m).
Trapped heat:
  * night potential (Oke 1981, clear calm nights):  dT_max = 15.27 - 13.88 * SVF   [°C above open rural ground]
  * daytime trapped heat: observed LST anomaly of open ground, kept where it is enclosed (low SVF) and unshaded by trees.
"""
import json, numpy as np
from pathlib import Path
from scipy.ndimage import distance_transform_edt, zoom as nd_zoom, uniform_filter

RES = 4.0  # m, native Open Buildings 2.5D resolution

CANDIDATES = {
    "Malleshwaram": (13.0035, 77.5700), "Basavanagudi": (12.9420, 77.5740), "Jayanagar 4th Block": (12.9250, 77.5830),
    "Indiranagar": (12.9719, 77.6412), "Koramangala 5th Block": (12.9352, 77.6245), "Sadashivanagar": (13.0068, 77.5813),
    "Frazer Town": (12.9980, 77.6150), "Rajajinagar": (12.9910, 77.5550), "JP Nagar": (12.9080, 77.5850),
    "Banashankari": (12.9255, 77.5468), "Shivajinagar": (12.9857, 77.6050), "Whitefield": (12.9698, 77.7500),
}


def _box(lat, lon, size):
    dlat = size / 2 / 110574; dlon = size / 2 / (111320 * np.cos(np.radians(lat)))
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


def _summer(y0=2023, y1=2025):
    import ee
    return ee.Filter.And(ee.Filter.calendarRange(y0, y1, "year"), ee.Filter.calendarRange(3, 5, "month"))


def survey(size=600):
    """Tree cover, building cover, height and heat for each candidate neighbourhood (one EE call each)."""
    import ee
    out = []
    for name, (lat, lon) in CANDIDATES.items():
        w, s, e, n = _box(lat, lon, size); g = ee.Geometry.Rectangle([w, s, e, n])
        ob = (ee.ImageCollection("GOOGLE/Research/open-buildings-temporal/v1").filterBounds(g)
              .filter(ee.Filter.calendarRange(2023, 2023, "year")).mosaic())
        bld = ob.select("building_presence").gt(0.5)
        hgt = ob.select("building_height").updateMask(bld)
        tree = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map").eq(10)
        lst = (ee.ImageCollection("LANDSAT/LC08/C02/T1_L2").merge(ee.ImageCollection("LANDSAT/LC09/C02/T1_L2"))
               .filterBounds(g).filter(_summer()).filter(ee.Filter.lt("CLOUD_COVER", 30))
               .select("ST_B10").median().multiply(0.00341802).add(149 - 273.15))
        r = ee.Dictionary({
            "bld": bld.unmask(0).reduceRegion(ee.Reducer.mean(), g, 4).get("building_presence"),
            "h": hgt.reduceRegion(ee.Reducer.mean(), g, 4).get("building_height"),
            "h90": hgt.reduceRegion(ee.Reducer.percentile([90]), g, 4).get("building_height"),
            "tree": tree.reduceRegion(ee.Reducer.mean(), g, 10).get("Map"),
            "lst": lst.reduceRegion(ee.Reducer.mean(), g, 30).get("ST_B10"),
            "lst_sd": lst.reduceRegion(ee.Reducer.stdDev(), g, 30).get("ST_B10")}).getInfo()
        r = {k: (round(float(v), 3) if v is not None else None) for k, v in r.items()}
        out.append({"name": name, "lat": lat, "lon": lon, **r})
    for r in out:
        t, b = r["tree"] or 0, r["bld"] or 0
        # balanced mix: both substantial, ratio near 1, buildings tall enough to form canyons
        r["ratio"] = round(t / max(b, 1e-3), 2)
        r["score"] = round((min(t, b) / max(t, b, 1e-3)) * min(1, b / 0.3) * min(1, t / 0.3) * min(1, (r["h"] or 0) / 8), 3)
    return sorted(out, key=lambda r: -r["score"])


def build(name, lat, lon, out_dir, size=600):
    """Fetch 4 m geometry + observed heat for one small area and compute canyon heat metrics."""
    import ee
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    w, s, e, n = _box(lat, lon, size)
    pad = 100 / 110574  # 100 m halo so horizons at the edge see real buildings
    W, S, E, Nn = w - pad, s - pad, e + pad, n + pad
    g = ee.Geometry.Rectangle([W, S, E, Nn])
    nx = int(round((E - W) * 111320 * np.cos(np.radians(lat)) / RES)); ny = int(round((Nn - S) * 110574 / RES))
    ob = (ee.ImageCollection("GOOGLE/Research/open-buildings-temporal/v1").filterBounds(g)
          .filter(ee.Filter.calendarRange(2023, 2023, "year")).mosaic())
    s2 = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(g).filter(_summer(2023, 2025))
          .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 15)).median())
    ndvi = s2.normalizedDifference(["B8", "B4"]).setDefaultProjection(ee.Projection("EPSG:4326").atScale(10))
    ls = (ee.ImageCollection("LANDSAT/LC08/C02/T1_L2").merge(ee.ImageCollection("LANDSAT/LC09/C02/T1_L2"))
          .filterBounds(g).filter(_summer()).filter(ee.Filter.lt("CLOUD_COVER", 30))
          .map(lambda i: i.updateMask(i.select("QA_PIXEL").bitwiseAnd(0b11000).eq(0))))
    n_scenes = ls.size().getInfo()
    lst = (ls.select("ST_B10").median().multiply(0.00341802).add(149 - 273.15)
           .setDefaultProjection(ee.Projection("EPSG:4326").atScale(30)).resample("bilinear"))
    img = ee.Image.cat([ob.select("building_presence").rename("bp"), ob.select("building_height").rename("bh"),
                        ndvi.rename("ndvi").resample("bilinear"), lst.rename("lst")]).toFloat()
    arr = ee.data.computePixels({"expression": img, "fileFormat": "NUMPY_NDARRAY",
                                 "grid": {"dimensions": {"width": nx, "height": ny}, "crsCode": "EPSG:4326",
                                          "affineTransform": {"scaleX": (E - W) / nx, "shearX": 0, "translateX": W,
                                                              "shearY": 0, "scaleY": -(Nn - S) / ny, "translateY": Nn}}})
    L = {k: np.nan_to_num(np.asarray(arr[k], float)) for k in arr.dtype.names}     # row 0 = north
    bld = L["bp"] > 0.5
    H = np.where(bld, np.clip(L["bh"], 3, 120), 0.0)
    H = np.where(bld & (H < 3), 3, H)
    tree = np.clip((L["ndvi"] - 0.2) / 0.5, 0, 1)                                 # canopy fraction from NDVI
    canopy_h = tree * 8.0                                                          # trees also block sky (~8 m crowns)
    surf = np.maximum(H, canopy_h)

    # Sky view factor from horizon elevation angles, 16 directions, 120 m search radius
    dirs = 16; steps = np.arange(1, int(120 / RES) + 1)
    svf = np.zeros_like(H)
    for k in range(dirs):
        a = 2 * np.pi * k / dirs; dy, dx = -np.cos(a), np.sin(a)
        best = np.zeros_like(H)
        for st in steps:
            oy, ox = int(round(dy * st)), int(round(dx * st))
            sh = np.zeros_like(H)
            ys = slice(max(0, -oy), ny - max(0, oy)); xs = slice(max(0, -ox), nx - max(0, ox))
            yd = slice(max(0, oy), ny - max(0, -oy)); xd = slice(max(0, ox), nx - max(0, -ox))
            sh[ys, xs] = surf[yd, xd]
            best = np.maximum(best, np.arctan2(sh - surf, st * RES))
        svf += np.cos(np.clip(best, 0, np.pi / 2)) ** 2
    svf /= dirs

    dist = distance_transform_edt(~bld) * RES                                       # m to nearest wall
    Hn = uniform_filter(H, 7)                                                       # local mean height (28 m)
    width = np.clip(2 * dist, RES, None)
    hw = np.where(bld, 0, Hn / width)                                               # canyon aspect ratio

    open_ = ~bld
    land = open_
    lst_anom = L["lst"] - np.median(L["lst"][land])
    night_pot = np.clip(15.27 - 13.88 * svf, 0, None)                              # Oke (1981) potential canyon UHI
    enclose = np.clip((1 - svf) / 0.6, 0, 1)
    day_trap = np.clip(lst_anom, 0, None) * enclose * (1 - tree)                    # observed excess heat that is enclosed & unshaded
    # combined index 0–1 on open ground: 50 % night potential, 50 % daytime trapped heat
    nz = lambda x: np.clip(x / max(np.percentile(x[land], 98), 1e-6), 0, 1)
    trap = np.where(open_, 0.5 * nz(night_pot) + 0.5 * nz(day_trap), np.nan)

    # crop the halo back to the study area
    py, px = int(round(pad * 110574 / RES)), int(round(pad * 111320 * np.cos(np.radians(lat)) / RES))
    C = lambda x: x[py:ny - py, px:nx - px]
    data = {k: C(v) for k, v in dict(H=H, bld=bld.astype(float), tree=tree, svf=svf, hw=hw, dist=dist, lst=L["lst"],
                                    night=night_pot, day_trap=day_trap, trap=trap).items()}
    o = C(open_)
    # evidence: within the area, is observed LST higher where the sky is more enclosed? (30 m aggregates)
    f = int(30 / RES)
    def agg(x): h_, w_ = (x.shape[0] // f) * f, (x.shape[1] // f) * f; return x[:h_, :w_].reshape(h_ // f, f, w_ // f, f).mean((1, 3))
    a_svf, a_lst, a_tree, a_bld = agg(np.where(o, data["svf"], np.nan)), agg(data["lst"]), agg(data["tree"]), agg(data["bld"])
    ok = np.isfinite(a_svf)
    from numpy.linalg import lstsq
    X = np.c_[np.ones(ok.sum()), a_svf[ok], a_tree[ok], a_bld[ok]]
    coef = lstsq(X, a_lst[ok], rcond=None)[0]
    stats = {
        "name": name, "lat": lat, "lon": lon, "size_m": size, "res_m": RES, "landsat_scenes": n_scenes,
        "bounds": [[s, w], [n, e]], "shape": list(data["H"].shape),
        "building_cover": round(float(data["bld"].mean()), 3), "tree_cover": round(float(data["tree"].mean()), 3),
        "mean_height": round(float(data["H"][data["bld"] > 0].mean()), 1),
        "open_svf_mean": round(float(data["svf"][o].mean()), 2),
        "trapped_share": round(float((data["trap"][o] > 0.6).mean()), 3),
        "night_pot_mean": round(float(data["night"][o].mean()), 2),
        "night_pot_p95": round(float(np.percentile(data["night"][o], 95)), 2),
        "r_svf_lst": round(float(np.corrcoef(a_svf[ok], a_lst[ok])[0, 1]), 2),
        "lst_per_svf": round(float(coef[1]), 2), "lst_per_tree": round(float(coef[2]), 2),
        "lst_range": [round(float(np.percentile(data["lst"], 2)), 1), round(float(np.percentile(data["lst"], 98)), 1)],
    }
    np.savez_compressed(out_dir / "canyon.npz", **{k: v.astype(np.float32) for k, v in data.items()})
    (out_dir / "canyon.json").write_text(json.dumps(stats))
    return stats


def load(out_dir):
    """Stats + layers + trapped-heat pockets + SVF→LST evidence curve for the web view."""
    from scipy.ndimage import label
    out_dir = Path(out_dir)
    st = json.loads((out_dir / "canyon.json").read_text())
    d = dict(np.load(out_dir / "canyon.npz"))
    ny, nx = d["H"].shape
    (s, w), (n, e) = st["bounds"]
    # burn the real footprint polygons into the grid (+1 px) so no heat is drawn on or against a building
    bf = out_dir / "buildings.geojson"
    if bf.exists():
        from PIL import Image, ImageDraw
        from scipy.ndimage import binary_dilation
        im = Image.new("L", (nx, ny), 0); dr = ImageDraw.Draw(im)
        for f in json.loads(bf.read_text())["features"]:
            ring = f["geometry"]["coordinates"][0]
            dr.polygon([((x - w) / (e - w) * nx, (n - y) / (n - s) * ny) for x, y in ring], fill=1)
        foot = np.asarray(im) > 0
        d["bld"] = np.maximum(d["bld"], foot.astype(np.float32))
        d["trap"] = np.where(d["bld"] > 0.5, np.nan, d["trap"])
    o = d["bld"] < 0.5
    # pockets: connected open-ground patches with trapped-heat index > 0.6 (≥ 5 pixels = 80 m²)
    lab, k = label(np.nan_to_num(d["trap"]) > 0.6)
    pk = []
    for j in range(1, k + 1):
        m = lab == j
        if m.sum() < 5: continue
        yy, xx = np.where(m)
        lat = n - (yy.mean() + 0.5) / ny * (n - s); lon = w + (xx.mean() + 0.5) / nx * (e - w)
        svf, hw, tr, night = d["svf"][m].mean(), d["hw"][m].mean(), d["tree"][m].mean(), d["night"][m].mean()
        lst, dist = d["lst"][m].mean(), d["dist"][m].mean()
        ring = (uniform_filter(m.astype(float), 7) > 0) & (d["bld"] > 0.5)
        wall_h = float(d["H"][ring].mean()) if ring.any() else 0.0
        fix = []
        if tr < 0.3 and dist > 3: fix.append("Plant shade trees in the open strip (cuts daytime gain; crowns must stay below eaves to keep night venting)")
        if hw > 0.8: fix.append(f"Deep canyon (H/W {hw:.1f}): light-coloured, high-albedo walls and roofs on the {wall_h:.0f} m buildings around it")
        if svf < 0.6: fix.append("Keep side gaps / setbacks open for cross-ventilation so trapped heat can escape at night")
        if lst > np.percentile(d["lst"], 75): fix.append("Replace dark paving with cool or permeable surfacing")
        pk.append({"lat": float(lat), "lon": float(lon), "area_m2": int(m.sum() * RES * RES), "svf": round(float(svf), 2),
                   "hw": round(float(hw), 2), "tree": round(float(tr), 2), "night": round(float(night), 1),
                   "lst": round(float(lst), 1), "wall_h": round(wall_h, 1), "score": round(float(d["trap"][m].mean() * m.sum()), 1),
                   "fix": fix or ["Monitor: moderate enclosure only"]})
    pk = sorted(pk, key=lambda p: -p["score"])[:12]
    # evidence: mean observed LST of open ground by SVF band (4 m pixels)
    bins = [0, .5, .6, .7, .8, .9, .95, 1.01]
    ev = []
    for a, b in zip(bins[:-1], bins[1:]):
        m = o & (d["svf"] >= a) & (d["svf"] < b) & (d["tree"] < 0.3)
        if m.sum() > 30: ev.append({"band": f"{a:.2f}–{min(b, 1):.2f}", "lst": round(float(d["lst"][m].mean()), 2), "n": int(m.sum())})
    r = lambda x, k=2: np.round(np.nan_to_num(x, nan=-1), k).ravel().tolist()
    layers = {"trap": r(d["trap"]), "night": r(d["night"], 1), "svf": r(d["svf"]), "lst": r(d["lst"], 1),
              "hw": r(np.clip(d["hw"], 0, 3)), "tree": r(d["tree"]), "bld": r(d["bld"], 0)}
    return {**st, "pockets": pk, "evidence": ev, "layers": layers}
