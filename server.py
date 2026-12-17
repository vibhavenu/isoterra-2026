"""Isoterra API + web app.   Run:  python server.py   ->  http://localhost:8000"""
import json, re, threading, time, uuid, numpy as np, ee
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from thermo import data, model as M, plan as P, ingest, siting as SI, heat as H, accounting as AC, validate as V, buildings as BLD, canyon as CY

ROOT = Path(__file__).parent
AREAS = ROOT / "data" / "areas"
CFG = json.loads((ROOT / "config.json").read_text())
ee.Initialize(project=CFG["ee_project"])
app = FastAPI(title="Isoterra")
app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")


@app.middleware("http")
async def no_stale_pages(request, call_next):
    """Browsers revalidate the app's own pages and scripts, so an update shows without a hard refresh."""
    resp = await call_next(request)
    p = request.url.path
    if p.startswith("/static") or p in ("/", "/canyon"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp
CACHE, JOBS, LOCK = {}, {}, threading.Lock()
AREA_LOCKS = {}
r2 = lambda a, d=2: np.round(np.asarray(a, float), d).tolist()


# ------------------------------------------------------------------ India-wide Earth Engine layers
SUMMER = ee.Filter.And(ee.Filter.calendarRange(2023, 2025, "year"), ee.Filter.calendarRange(3, 5, "month"))
HEAT = ["#0b1d51", "#2c5aa0", "#59a5d8", "#f6f6bd", "#fdb64e", "#f0592a", "#b3001b", "#5c0010"]
WC_CODES = [10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 100]
WC_PAL = ["006400", "ffbb22", "ffff4c", "f096ff", "fa0000", "b4b4b4", "f0f0f0", "0064c8", "0096a0", "00cf75", "fae6a0"]
WC_NAMES = ["Tree cover", "Shrubland", "Grassland", "Cropland", "Built-up", "Bare / sparse", "Snow / ice",
            "Water", "Herbaceous wetland", "Mangroves", "Moss / lichen"]
_layers = {"t": 0, "v": None}
# National layers offered in the app. The others in layer_defs() stay defined: add a key here to bring one back.
# (Landsat 30 m was dropped: ~25 s per tile at all-India zoom.)
NAT_SHOWN = ("lst_day", "lst_night", "population")


def layer_defs():
    modis = ee.ImageCollection("MODIS/061/MOD11A2").filter(SUMMER)
    ls = (ee.ImageCollection("LANDSAT/LC09/C02/T1_L2").merge(ee.ImageCollection("LANDSAT/LC08/C02/T1_L2"))
          .filter(SUMMER).filter(ee.Filter.lt("CLOUD_COVER", 20)))
    wc = ee.ImageCollection("ESA/WorldCover/v200").first().remap(WC_CODES, list(range(11)))
    ndvi = ee.ImageCollection("MODIS/061/MOD13Q1").filter(SUMMER).select("NDVI").mean().multiply(1e-4)
    pop = (ee.ImageCollection("WorldPop/GP/100m/R2025A/v1/pop").filter(ee.Filter.eq("country", "IND"))
           .filter(ee.Filter.eq("year", 2024)).mosaic().select("population"))
    return {
        "lst_day": ("Day heat (MODIS, 1 km)", modis.select("LST_Day_1km").mean().multiply(0.02).subtract(273.15),
                    {"min": 25, "max": 52, "palette": HEAT}, "°C"),
        "lst_day_30m": ("Surface heat · day (Landsat 30 m)", ls.select("ST_B10").median().multiply(0.00341802).add(149 - 273.15),
                        {"min": 28, "max": 52, "palette": HEAT}, "°C"),
        "lst_night": ("Night heat (MODIS, 1 km)", modis.select("LST_Night_1km").mean().multiply(0.02).subtract(273.15),
                      {"min": 15, "max": 32, "palette": HEAT}, "°C"),
        "landcover": ("Land cover (ESA WorldCover 10 m)", wc, {"min": 0, "max": 10, "palette": WC_PAL}, "class"),
        "ndvi": ("Vegetation (MODIS NDVI 250 m)", ndvi, {"min": 0, "max": 0.8, "palette": ["#7a4b1c", "#d9c37a", "#a8d08d", "#2e7d32", "#0b3d14"]}, "NDVI"),
        "population": ("Population (WorldPop, 100 m)", pop.updateMask(pop.gt(1)),
                       {"min": 0, "max": 150, "palette": ["#1a1a2e", "#6a3d9a", "#e7298a", "#fdd49e", "#ffffff"]}, "people / ha"),
    }


@app.get("/api/layers")
def layers():
    if time.time() - _layers["t"] > 3000:
        out = {}
        for k, (name, img, vis, unit) in layer_defs().items():
            if k not in NAT_SHOWN: continue
            mid = img.getMapId(vis)
            out[k] = {"name": name, "url": mid["tile_fetcher"].url_format, "min": vis["min"], "max": vis["max"],
                      "palette": ["#" + c.lstrip("#") for c in vis["palette"]], "unit": unit}
        if "landcover" in out: out["landcover"]["classes"] = [{"name": n, "color": "#" + c} for n, c in zip(WC_NAMES, WC_PAL)]
        _layers.update(t=time.time(), v=out)
    return _layers["v"]


# ------------------------------------------------------------------ study areas (30 m digital twin)
def area(aid):
    if not re.fullmatch(r"[a-z0-9_]+", aid) or not (AREAS / aid / "grid.csv").exists():
        raise HTTPException(404, "unknown area")
    with LOCK:
        lock = AREA_LOCKS.setdefault(aid, threading.Lock())
    with lock:
        entry = CACHE.get(aid)
        if entry is None:
            df = data.load(AREAS / aid)
            entry = CACHE[aid] = (df, M.HeatModel.cached(df, AREAS / aid / "model.pkl"), json.loads((AREAS / aid / "meta.json").read_text()))
    return entry


@app.get("/api/areas")
def areas():
    out = []
    for d in sorted(AREAS.glob("*/meta.json")):
        try: m = json.loads(d.read_text())
        except (OSError, ValueError): continue      # being written by a background job right now
        m["id"] = d.parent.name; out.append(m)
    return out


class Analyse(BaseModel):
    lat: float
    lon: float
    name: str = ""


def _run(jid, req):
    j = JOBS[jid]
    log = lambda *s: j["log"].append(" ".join(map(str, s)))
    try:
        if not (6 <= req.lat <= 37.5 and 68 <= req.lon <= 97.5):
            raise ValueError("Location is outside India")
        aid = f"a_{req.lat:.3f}_{req.lon:.3f}".replace(".", "p").replace("-", "m")
        if not ((AREAS / aid / "grid.csv").exists() and (AREAS / aid / "meta.json").exists()):   # rebuild a half-written area
            j["stage"] = "Fetching satellite, building and population layers"
            meta = ingest.build(req.lat, req.lon, AREAS / aid, log=log)
            meta["name"] = req.name or f"{req.lat:.3f}°N, {req.lon:.3f}°E"
            (AREAS / aid / "meta.json").write_text(json.dumps(meta))
            if meta.get("sites_status") == "pending": threading.Thread(target=sites_retry, args=(aid,), daemon=True).start()
        j["stage"] = "Training heat model"; log("Training physics-informed heat model…")
        area(aid)
        j.update(status="done", area=aid, stage="Ready")
        if not (AREAS / aid / "buildings.geojson").exists():
            BLD_JOBS[aid] = "running"; threading.Thread(target=_bld, args=(aid,), daemon=True).start()
    except Exception as ex:
        j.update(status="error", stage=str(ex)); log(f"ERROR: {ex}")


def refresh_sites(aid):
    """Fetch OSM sensitive sites for an existing area; returns count or None."""
    import pandas as pd
    d = AREAS / aid; meta = json.loads((d / "meta.json").read_text())
    (s, w), (n, e) = meta["bounds"]
    els = ingest.fetch_sites((s, w, n, e))
    if els is None: return None
    df = pd.read_csv(d / "grid.csv", keep_default_na=False)
    dlat, dlon = (n - s) / data.N, (e - w) / data.N
    ingest.apply_sites(df, els, s, w, dlat, dlon)
    df.to_csv(d / "grid.csv", index=False)
    meta.update(sites=int((df.site != "").sum()), sites_status="ok")
    (d / "meta.json").write_text(json.dumps(meta))
    with LOCK:
        for k in [k for k in CACHE if k.split("#")[0] == aid]: CACHE.pop(k)
    return meta["sites"]


def sites_retry(aid, tries=6):
    for k in range(tries):
        try:
            if refresh_sites(aid) is not None: return
        except Exception:
            pass
        time.sleep(30 * (k + 1))


@app.post("/api/area/{aid}/sites")
def sites_now(aid: str):
    area(aid)
    n = refresh_sites(aid)
    if n is None: raise HTTPException(503, "OpenStreetMap mirrors are busy; try again in a minute")
    return {"sites": n}


BLD_JOBS = {}


def _bld(aid):
    try:
        BLD.fetch(AREAS / aid); BLD_JOBS[aid] = "ok"
    except Exception as ex:
        BLD_JOBS[aid] = f"error: {ex}"


@app.get("/api/area/{aid}/buildings")
def buildings(aid: str):
    area(aid)
    f = AREAS / aid / "buildings.geojson"
    if f.exists():
        return FileResponse(f, media_type="application/geo+json")
    if BLD_JOBS.get(aid) != "running":
        BLD_JOBS[aid] = "running"; threading.Thread(target=_bld, args=(aid,), daemon=True).start()
    return {"status": BLD_JOBS[aid]}


CANYON = ROOT / "data" / "canyon"


@app.get("/api/canyon/{cid}")
def canyon(cid: str):
    if not re.fullmatch(r"[a-z0-9_]+", cid) or not (CANYON / cid / "canyon.json").exists(): raise HTTPException(404)
    key = "canyon#" + cid
    if key not in CACHE: CACHE[key] = CY.load(CANYON / cid)
    sv = ROOT / "data" / "canyon_survey.json"
    return {**CACHE[key], "survey": json.loads(sv.read_text()) if sv.exists() else []}


@app.get("/api/canyon/{cid}/buildings")
def canyon_buildings(cid: str):
    st = canyon(cid)
    return FileResponse(BLD.fetch(CANYON / cid, bounds=st["bounds"]) and CANYON / cid / "buildings.geojson", media_type="application/geo+json")


@app.get("/canyon")
def canyon_page():
    return FileResponse(ROOT / "web" / "canyon.html")


@app.post("/api/analyse")
def analyse(req: Analyse):
    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"status": "running", "stage": "Queued", "log": [], "t0": time.time()}
    threading.Thread(target=_run, args=(jid, req), daemon=True).start()
    return {"job": jid}


@app.get("/api/jobs/{jid}")
def job(jid: str):
    j = JOBS.get(jid) or {}
    return {**j, "elapsed": round(time.time() - j.get("t0", time.time()))}


SRC = {"obs": "Satellite observation", "user": "User-provided", "est": "Estimated", "sim": "Simulated prediction"}


def dn_cache(aid, df, hm):
    key = aid + "#dn"
    if key not in CACHE: CACHE[key] = H.daynight(df, hm)
    return CACHE[key]


def is_rural(df):
    """Under 10% paved/built ground: farmland or forest, outside what the urban heat model was built for."""
    return bool(df.impervious[~df.water].mean() < 0.10)


def risk(df, hm):
    t = hm.base["lst_day"] + 0.5 * hm.base["lst_night"]
    return (t - t.mean()) * np.log1p(df["pop"].values) * np.where(df.site != "", 2, 1)


@app.get("/api/area/{aid}")
def area_info(aid: str):
    df, hm, meta = area(aid)
    rk = risk(df, hm)
    top = np.argsort(-np.where(df.water, -1e9, rk))[:10]
    S = df[df.site != ""]
    dn = dn_cache(aid, df, hm)
    vf = AREAS / aid / "validation.json"
    val = json.loads(vf.read_text()) if vf.exists() else None
    if val: val = {k: v for k, v in val.items() if k not in ("points", "cells")}
    return {"id": aid, "meta": meta, "n": int(df.row.max()) + 1, "validation": val, "rural": is_rural(df),
            "cv": {k: {kk: round(float(vv), 3) for kk, vv in v.items()} for k, v in hm.cv.items()}, "roof": hm.roof,
            "layers": {"lst_day": r2(hm.base["lst_day"]), "lst_night": r2(hm.base["lst_night"]), "risk": r2(rk),
                       "ndvi": r2(df.ndvi), "impervious": r2(df.impervious), "building_cover": r2(df.building_cover),
                       "retention": r2(dn["retention"]), "recovery": r2(dn["recovery"]), "night_exposure": r2(dn["night_exposure"], 0)},
            "sites": [{"i": int(i), "type": r.site, "lat": r.lat, "lon": r.lon} for i, r in S.iterrows()],
            "stats": {"day_mean": round(float(hm.base["lst_day"].mean()), 2), "day_max": round(float(hm.base["lst_day"].max()), 2),
                      "night_mean": round(float(hm.base["lst_night"].mean()), 2), "pop": round(float(df["pop"].sum())),
                      "tree": round(float((df.ndvi > 0.5).mean()), 3), "built": round(float(df.building_cover.mean()), 3),
                      "night_exposure": round(float(dn["night_exposure"].sum())),
                      "slow_recovery": round(float(df["pop"].values[(dn["recovery"] < 0.85) & ~df.water.values].sum()))},
            "priority": [{"i": int(i), "landuse": df.landuse[i], "day": round(float(hm.base["lst_day"][i]), 1),
                          "night": round(float(hm.base["lst_night"][i]), 1), "pop": round(float(df["pop"][i])),
                          "site": df.site[i]} for i in top]}


FIX = {"Paved / impervious surfaces": "Permeable paving and shaded parking",
       "Missing tree canopy": "Native tree clusters along streets",
       "Heat-absorbing roofs": "Reflective cool-roof coating",
       "Dense building mass": "Shade corridors, ventilation gaps, green walls"}


@app.get("/api/area/{aid}/cell/{i}")
def cell(aid: str, i: int):
    df, hm, _ = area(aid)
    if not 0 <= i < len(df): raise HTTPException(404)
    r = df.loc[i]
    out = {"i": i, "landuse": r.landuse, "site": r.site, "lat": r.lat, "lon": r.lon,
           "day": round(float(hm.base["lst_day"][i]), 2), "night": round(float(hm.base["lst_night"][i]), 2),
           "day_anom": round(float(hm.base["lst_day"][i] - hm.base["lst_day"].mean()), 2),
           "night_anom": round(float(hm.base["lst_night"][i] - hm.base["lst_night"].mean()), 2),
           "pop": round(float(r["pop"]), 1),
           "attrs": {"NDVI": round(r.ndvi, 2), "Impervious": f"{r.impervious:.0%}", "Building cover": f"{r.building_cover:.0%}",
                     "Mean height": f"{r.height:.0f} m", "Albedo": round(r.albedo, 2), "To water": f"{r.water_dist:.0f} m"}}
    if r.water:
        out["drivers"], out["advice"] = {}, "Water body: natural heat sink. Protect it."
        return out
    dn = dn_cache(aid, df, hm)
    out["daynight"] = {"accumulation": round(float(dn["accumulation"][i]), 2), "retention": round(float(dn["retention"][i]), 2),
                       "recovery": round(float(dn["recovery"][i]), 2), "night_exposure": round(float(dn["night_exposure"][i]))}
    out["sources"] = {"Day surface temp": SRC["obs"] + " (Landsat 8/9)", "Night surface temp": SRC["est"] + " (MODIS 1 km, downscaled)",
                      "Vegetation, buildings, paving": SRC["obs"] + " (Sentinel-2, Open Buildings, WorldCover)",
                      "Population": SRC["est"] + " (WorldPop 100 m)", "Heat drivers & options": SRC["sim"],
                      "Day–night metrics": SRC["est"]}
    dr = {k: round(float(v), 2) for k, v in hm.drivers(i).items()}
    top = max(dr, key=dr.get)
    out["drivers"] = dr
    out["explain"] = H.explain(df, hm, i, dr, cell_options(aid, i), SI.CATALOG, dn)
    out["advice"] = (f"{FIX[top]} (up to −{dr[top]:.1f} °C)" if dr[top] >= 0.1 else
                     "No strong on-site driver: warmed mainly by surroundings. Cool neighbouring blocks.")
    return out


class Opt(BaseModel):
    budget: float = 5e6
    keys: list[str] = SI.KEYS
    costs: dict = {}
    mode: str = "people"
    target: float | None = None   # fixed-cooling-target mode: share of maximum achievable exposure reduction


@app.get("/api/area/{aid}/suitability")
def suitability(aid: str):
    df, _, _ = area(aid)
    cap = SI.capacity(df)
    return {"catalog": SI.CATALOG,
            "capacity": {k: v.astype(int).tolist() for k, v in cap.items()},
            "totals": {k: {"cells": int((v > 0).sum()), "units": int(v.sum())} for k, v in cap.items()}}


@app.get("/api/area/{aid}/cell/{i}/options")
def cell_options(aid: str, i: int):
    df, hm, _ = area(aid)
    if not 0 <= i < len(df): raise HTTPException(404)
    cap, w = SI.capacity(df), SI.weights(df)
    idx = P.window(df, [i], margin=4)
    out = []
    for k in SI.KEYS:
        u = cap[k][i]
        if u <= 0: continue
        dl = hm.simulate(SI.apply(df.copy(), [i], k, [u]), idx)
        out.append({"key": k, "units": int(u), "cost": round(u * SI.CATALOG[k]["cost"]),
                    "dT": round(float(dl["lst_day"][i]), 2),
                    "benefit": round(float(-(dl["lst_day"] + 0.5 * dl["lst_night"]) @ w), 1)})
    return sorted(out, key=lambda o: -o["benefit"] / max(o["cost"], 1))


def _realism(df, res, best, summary):
    """Plain, checkable measures of what the plan buys (surface temperature, at maturity)."""
    pop, dd = df["pop"].values, best["dday"]
    cooled = dd < -0.2
    n = float(pop[cooled].sum())
    base = max(res.items(), key=lambda kv: kv[1]["exposure"] if kv[0] != "Isoterra optimised" else -1e18)
    hf = base[1]["exposure"]
    cost = float(best["cost"])
    trees = sum(x["share"] for x in summary if x["key"] in ("street_trees", "tree_clusters", "miyawaki"))
    return {"avg_cool": round(float(-(dd[cooled] @ pop[cooled]) / n), 2) if n else 0.0,
            "people_05": round(float(pop[dd < -0.5].sum())),
            "area_ha": round(float(cooled.sum()) * 0.09, 1),
            "vs_simple": round(best["exposure"] / hf, 2) if hf > 0 else None, "simple_name": base[0],
            "cost_per_person": round(cost / n) if n else None,
            "tree_share": round(trees, 2)}


@app.post("/api/area/{aid}/optimise")
def optimise(aid: str, q: Opt):
    df, hm, _ = area(aid)
    # unit costs: a user may enter a lower local quote, but never above the government rate for govt-rated items
    def price(v):
        try: return float(v)
        except (TypeError, ValueError): return 0.0       # not a number: use the default rate
    uc = {k: price(v) for k, v in q.costs.items() if k in SI.CATALOG and price(v) > 0}
    uc = {k: (min(v, SI.CATALOG[k]["cost"]) if SI.CATALOG[k]["basis"] == "govt" else v) for k, v in uc.items()}
    args = (uc, q.keys, q.mode if q.mode in ("people", "vulnerable") else "people")
    cap = SI.capacity(df)
    if q.keys and not any((cap[k] > 0).any() for k in q.keys if k in cap):
        raise HTTPException(400, "None of the selected interventions fit anywhere in this area.")
    tgt = None
    if q.target:
        res, costs, tgt = SI.optimise_target(hm, df, min(max(q.target, 0.02), 0.95), *args)
    else:
        res, costs = SI.optimise(hm, df, q.budget, *args)
    best = res["Isoterra optimised"]
    p = best["picks"]
    if not len(p) and q.budget >= 1e6:
        raise HTTPException(400, "The selected interventions would not cool anything in this area. Select more under Options.")
    tot_b = max(float(p.benefit.sum()), 1e-9)
    picks = [{"i": int(r.cell), "key": r.key, "units": int(r.units), "cost": round(float(r.cost)),
              "dT": round(float(best["dday"][int(r.cell)]), 2), "benefit": round(float(r.benefit), 1),
              "lat": float(df.lat[int(r.cell)]), "lon": float(df.lon[int(r.cell)]), "landuse": df.landuse[int(r.cell)],
              "site": df.site[int(r.cell)]} for r in p.itertuples()]
    summary = [{"key": k, "name": SI.CATALOG[k]["name"], "unit": SI.CATALOG[k]["unit"], "cells": int(g.cell.nunique()),
                "units": int(g.units.sum()), "cost": round(float(g.cost.sum())), "share": round(float(g.benefit.sum()) / tot_b, 3),
                "annual": round(float(g.annual.sum())), "water_kl": round(float(g.units.sum()) * SI.CATALOG[k]["water"] / 1000, 1),
                "life": SI.CATALOG[k]["life"], "mature": SI.CATALOG[k]["mature"]}
               for k, g in p.groupby("key")]
    near_sites = df.site.values != ""
    return {"strategies": [{"name": k, "exposure": round(v["exposure"]), "cost": round(v["cost"]),
                            "per_lakh": round(v["exposure"] / max(v["cost"] / 1e5, 1e-9), 1)} for k, v in res.items()],
            "target": tgt and {"budget": round(tgt["budget"]), "goal": round(tgt["goal"]), "max": round(tgt["max_exposure"])},
            "annual": round(float(p.annual.sum())), "water_kl": round(sum(x["water_kl"] for x in summary), 1),
            "dday": r2(best["dday"], 3), "dnight": r2(best["dnight"], 3), "picks": sorted(picks, key=lambda x: -x["benefit"]),
            "summary": sorted(summary, key=lambda x: -x["cost"]), "costs": costs,
            "peak_day": round(float(-best["dday"].min()), 2), "peak_night": round(float(-best["dnight"].min()), 2),
            "people_cooled": round(float(df["pop"].values[best["dday"] < -0.2].sum())),
            **_realism(df, res, best, summary), "roof": hm.roof, "rural": is_rural(df),
            "sites_cooled": int((near_sites & (best["dday"] < -0.2)).sum())}


class Impact(BaseModel):
    center: int
    size: int = 2
    kind: str = "Commercial complex / mall"
    cover: float = 0.6
    floors: int = 6
    roof: str = "Dark (tar/metal)"
    parking: str = "Asphalt / concrete"
    paved_open: float = 0.8
    trees_cut: float | None = None       # share of the plot's trees the design cuts (0-1); default 0.75
    trees_removed: float | None = None   # or an exact number of trees
    trees_user: float | None = None      # user-provided tree inventory
    saplings: float | None = None
    species: str = "Medium (Neem, Pongamia)"
    survival: float = 0.75
    ops_eff: float = 1.0
    target: float = 0.65                 # required reduction of added heat burden (heat neutrality = 1.0)
    budget: float | None = None          # developer's mitigation budget (₹)


@app.get("/api/accounting/options")
def accounting_options():
    return {"profiles": AC.PROFILES, "roofs": list(AC.ROOFS), "parking": list(AC.PARKING), "species": AC.SPECIES,
            "zones": AC.ZONES, "lever_cost": AC.LEVER_COST}


@app.post("/api/area/{aid}/impact")
def impact(aid: str, q: Impact):
    df, hm, meta = area(aid)
    if q.roof not in AC.ROOFS or q.parking not in AC.PARKING or q.kind not in AC.PROFILES or q.species not in AC.SPECIES:
        raise HTTPException(400, "unknown option")
    if not 0 <= q.center < len(df): raise HTTPException(404)
    if not len(AC.plot_cells(df, q.center, max(1, min(q.size, 4)))):
        raise HTTPException(400, "This plot is entirely water. Place it on land.")
    spec = dict(kind=q.kind, cover=min(max(q.cover, 0.1), 0.95), floors=max(1, min(q.floors, 60)), roof=q.roof,
                parking=q.parking, paved_open=min(max(q.paved_open, 0), 1), species=q.species,
                survival=min(max(q.survival, 0.1), 1), ops_eff=min(max(q.ops_eff, 0.4), 1))
    if q.trees_user is not None: spec.update(trees_on_plot=max(q.trees_user, 0), trees_user=True)
    if q.trees_cut is not None: spec["trees_cut"] = min(max(q.trees_cut, 0), 1)
    if q.trees_removed is not None: spec["trees_removed"] = max(q.trees_removed, 0)
    if q.saplings is not None: spec["saplings"] = max(q.saplings, 0)
    r = AC.run(hm, df, q.center, max(1, min(q.size, 4)), spec, min(max(q.target, 0.1), 1.0), q.budget)
    for k in ("dday", "dnight", "after_day", "after_night", "best_dday"): r[k] = r2(r[k], 3)
    vf = AREAS / aid / "validation.json"
    val = json.loads(vf.read_text()) if vf.exists() else None
    if val: val = {k: v for k, v in val.items() if k not in ("points", "cells")}
    r.update(area_name=meta.get("name", aid), model_mae=round(hm.cv["lst_day"]["mae"], 2),
             before_day=r2(hm.base["lst_day"]), before_night=r2(hm.base["lst_night"]),
             profile=AC.PROFILES[q.kind], validation=val)
    return r


@app.get("/api/area/{aid}/validation")
def validation(aid: str):
    df, hm, _ = area(aid)
    try:
        return V.run(hm, df, AREAS / aid)
    except Exception as e:
        raise HTTPException(503, f"Validation needs Earth Engine: {e}")


@app.api_route("/", methods=["GET", "HEAD"])
def index():
    return FileResponse(ROOT / "web" / "index.html")


if __name__ == "__main__":
    import uvicorn
    def _warm():   # train (first run) or load (later runs) every area's model so opening one is instant
        for d in sorted(AREAS.glob("*/grid.csv"), key=lambda p: -p.stat().st_mtime):
            try: area(d.parent.name)
            except Exception: pass
    threading.Thread(target=_warm, daemon=True).start()
    for m in AREAS.glob("*/meta.json"):   # finish any OSM fetch that failed earlier
        if json.loads(m.read_text()).get("sites_status") == "pending" or json.loads(m.read_text()).get("sites", 1) == 0:
            threading.Thread(target=sites_retry, args=(m.parent.name, 3), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=8000)
