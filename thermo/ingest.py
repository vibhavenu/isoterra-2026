"""On-demand real-data ingestion for any location in India (Earth Engine + OpenStreetMap).

build(lat, lon, out_dir) -> writes grid.csv + meta.json for a ~1.9 km x 1.9 km, 30 m grid.
Layers: Landsat 8/9 LST (day), MODIS LST downscaled (night), Sentinel-2 NDVI + albedo, ESA WorldCover,
Google Open Buildings 2.5D (footprint + height), WorldPop, OSM schools/hospitals.
"""
import json, numpy as np, pandas as pd, requests, ee
from pathlib import Path
from scipy.ndimage import distance_transform_edt
from .data import N, CELL


def build(lat, lon, out, years="2023,2025", log=print):
    out = Path(out)
    y0, y1 = map(int, years.split(","))
    dlat = CELL / 110_574
    dlon = CELL / (111_320 * np.cos(np.radians(lat)))
    lat_top, lon_left = lat + N / 2 * dlat, lon - N / 2 * dlon
    AOI = ee.Geometry.Rectangle([lon_left, lat_top - N * dlat, lon_left + N * dlon, lat_top])
    summer = ee.Filter.And(ee.Filter.calendarRange(y0, y1, "year"), ee.Filter.calendarRange(3, 5, "month"))
    P30 = ee.Projection("EPSG:4326").atScale(30)


    def frac(img, native=10):  # fraction of fine pixels inside each 30 m cell
        return img.unmask(0).setDefaultProjection(ee.Projection("EPSG:4326").atScale(native)).reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(P30)


    def fetch(img):
        arr = ee.data.computePixels({
            "expression": img, "fileFormat": "NUMPY_NDARRAY",
            "grid": {"dimensions": {"width": N, "height": N}, "crsCode": "EPSG:4326",
                     "affineTransform": {"scaleX": dlon, "shearX": 0, "translateX": lon_left,
                                         "shearY": 0, "scaleY": -dlat, "translateY": lat_top}}})
        return {k: np.flipud(np.asarray(arr[k], float)) for k in arr.dtype.names}  # row 0 = south


    def ls_mask(i):
        qa = i.select("QA_PIXEL")
        ok = qa.bitwiseAnd(0b11000).eq(0)  # cloud + shadow
        return i.updateMask(ok)


    log("Querying Earth Engine…")
    ls = (ee.ImageCollection("LANDSAT/LC09/C02/T1_L2").merge(ee.ImageCollection("LANDSAT/LC08/C02/T1_L2"))
          .filterBounds(AOI).filter(summer).filter(ee.Filter.lt("CLOUD_COVER", 30)).map(ls_mask))
    n_ls = ls.size().getInfo(); log("  Landsat scenes:", n_ls)
    lst_day = ls.select("ST_B10").median().multiply(0.00341802).add(149 - 273.15).rename("lst_day")
    lst_night = (ee.ImageCollection("MODIS/061/MOD11A1").filter(summer).select("LST_Night_1km").mean()
                 .multiply(0.02).subtract(273.15).resample("bilinear").rename("lst_night"))
    s2 = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(AOI).filter(summer)
          .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 15)).median().divide(1e4))
    ndvi = s2.normalizedDifference(["B8", "B4"]).rename("ndvi")
    albedo = s2.expression("0.356*b2+0.130*b4+0.373*b8+0.085*b11+0.072*b12-0.0018",
                           {b: s2.select(b.upper()) for b in ["b2", "b4", "b8", "b11", "b12"]}).rename("albedo")
    wc = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map")
    ob = (ee.ImageCollection("GOOGLE/Research/open-buildings-temporal/v1").filterBounds(AOI)
          .filter(ee.Filter.calendarRange(2023, 2023, "year")).mosaic())
    bpres = ob.select("building_presence").gt(0.5)
    height = ob.select("building_height").updateMask(bpres).unmask(0).setDefaultProjection(
        ee.Projection("EPSG:4326").atScale(4)).reduceResolution(
        ee.Reducer.mean(), maxPixels=1024).reproject(P30)
    pop = worldpop()

    img = ee.Image.cat([
        lst_day, lst_night, ndvi, albedo, pop,
        frac(wc.eq(50)).rename("impervious"), frac(wc.eq(80)).rename("water_f"), frac(wc.eq(10)).rename("tree_f"),
        frac(bpres, 4).rename("building_cover"), height.rename("bh")]).toFloat()
    L = fetch(img)
    log("  fetched bands:", list(L))

    water = L["water_f"] > 0.5
    bc = np.nan_to_num(L["building_cover"])
    mean_h = np.where(bc > 0.02, np.nan_to_num(L["bh"]) / np.maximum(bc, 1e-3), 0)  # height of buildings only
    imperv = np.clip(np.maximum(np.nan_to_num(L["impervious"]), bc), 0, 1)
    wdist = distance_transform_edt(~water) * CELL if water.any() else np.full((N, N), 3000.0)


    def fill(x):  # fill gaps (clouds) with nearest valid value
        x = x.copy(); bad = ~np.isfinite(x)
        if bad.any():
            _, (r, c) = distance_transform_edt(bad, return_indices=True); x = x[r, c]
        return x


    # ---- Night LST: downscale MODIS 1 km to 30 m (TsHARP-style regression learnt city-wide at 1 km) ----
    log("Downscaling night LST…")
    CITY = ee.Geometry.Rectangle([lon - 0.15, lat - 0.15, lon + 0.15, lat + 0.15])
    k1 = ee.Projection("EPSG:4326").atScale(1000)
    def agg(i, native):  # two-stage mean: native -> 100 m -> 1 km (keeps EE reprojection small)
        m = ee.Projection("EPSG:4326").atScale(100)
        i = i.unmask(0).setDefaultProjection(ee.Projection("EPSG:4326").atScale(native))
        if native < 100:
            i = i.reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(m)
        return i.reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(k1)
    coarse = ee.Image.cat([
        ee.ImageCollection("MODIS/061/MOD11A1").filter(summer).select("LST_Night_1km").mean().multiply(0.02).subtract(273.15).rename("night"),
        agg(ee.ImageCollection("MODIS/061/MOD13Q1").filter(summer).select("NDVI").mean().multiply(1e-4), 250).rename("ndvi"),
        agg(ee.Image("MODIS/MOD44W/MOD44W_005_2000_02_24").select("water_mask"), 250).rename("wat"),
        agg(ee.Image("JRC/GHSL/P2023A/GHS_BUILT_S/2020").select("built_surface").divide(1e4), 100).rename("bc"),
        agg(ee.Image("JRC/GHSL/P2023A/GHS_BUILT_H/2018").select("built_height"), 100).rename("bh_mean")])
    smp = coarse.sample(region=CITY, projection=k1, geometries=False, tileScale=16).getInfo()["features"]
    C = pd.DataFrame([f["properties"] for f in smp]).dropna()
    from sklearn.linear_model import RidgeCV
    C["bh"] = C.bc * C.bh_mean   # height x cover, same meaning as the fine-scale 'bh' band
    FX = ["ndvi", "wat", "bc", "bh"]
    reg = RidgeCV().fit(C[FX], C.night)
    log(f"  city 1 km cells: {len(C)}, night-LST regression R² = {reg.score(C[FX], C.night):.2f}")
    from scipy.ndimage import uniform_filter
    sm = lambda x: uniform_filter(np.nan_to_num(x), 5, mode="nearest")   # ~150 m footprint
    fine = reg.predict(pd.DataFrame({"ndvi": sm(fill(L["ndvi"])).ravel(),
                                     "wat": sm(L["water_f"]).ravel(), "bc": sm(bc).ravel(),
                                     "bh": sm(np.nan_to_num(L["bh"])).ravel()})).reshape(N, N)
    night = fine + (np.nanmean(L["lst_night"]) - fine.mean())   # keep the observed MODIS mean for this area
    L["lst_night"] = night

    yy, xx = np.mgrid[0:N, 0:N]
    df = pd.DataFrame({
        "row": yy.ravel(), "col": xx.ravel(),
        "lat": (lat_top - N * dlat + (yy.ravel() + 0.5) * dlat), "lon": lon_left + (xx.ravel() + 0.5) * dlon,
        "ndvi": fill(L["ndvi"]).ravel(), "impervious": imperv.ravel(), "building_cover": bc.ravel(),
        "height": np.clip(mean_h, 0, 120).ravel(), "albedo": fill(L["albedo"]).ravel(),
        "water_dist": wdist.ravel(), "pop": np.where(np.isfinite(L["pop"]) & (L["pop"] >= 0) & (L["pop"] < 5000), L["pop"], 0).ravel(), "water": water.ravel(),
        "lst_day": fill(L["lst_day"]).ravel(), "lst_night": fill(L["lst_night"]).ravel()})
    df["landuse"] = np.select(
        [df.water, (L["tree_f"].ravel() > 0.5) | (df.ndvi > 0.5), df.building_cover > 0.45,
         (df.impervious > 0.6) & (df.building_cover < 0.2)],
        ["Lake", "Green space", "Dense built-up", "Paved / roads"], "Mixed built-up")

    # Sensitive sites from OpenStreetMap (bbox only is sent)
    s, w, n, e = lat_top - N * dlat, lon_left, lat_top, lon_left + N * dlon
    df["site"] = ""
    log("Fetching schools, hospitals & clinics from OpenStreetMap…")
    els = fetch_sites((s, w, n, e))
    if els is None:
        log("  OpenStreetMap mirrors slow right now: area saved, sites will be added in the background")
        status = "pending"
    else:
        apply_sites(df, els, s, w, dlat, dlon); status = "ok"
        log("  sensitive sites found:", int((df.site != "").sum()))

    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "grid.csv", index=False)
    meta = {"lat": lat, "lon": lon, "years": years, "night_r2": round(reg.score(C[FX], C.night), 2),
            "night_cells": len(C), "landsat_scenes": n_ls, "sites": int((df.site != "").sum()), "sites_status": status,
            "bbox": [s, w, n, e], "dlat": dlat, "dlon": dlon,
            "bounds": [[lat_top - N * dlat, lon_left], [lat_top, lon_left + N * dlon]]}
    (out / "meta.json").write_text(json.dumps(meta))
    log("Grid written")
    return meta


OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://overpass.osm.jp/api/interpreter"]
SITE_LABEL = {"school": "School", "hospital": "Hospital", "clinic": "Clinic", "doctors": "Clinic",
              "kindergarten": "Anganwadi", "nursing_home": "Elderly care"}


UA = {"User-Agent": "Isoterra/0.2 (urban heat research prototype)", "Accept": "application/json"}


def photon_sites(bbox):
    """Fallback: the same OpenStreetMap POIs via the Photon geocoder (komoot)."""
    s, w, n, e = bbox
    els = []
    for amen in SITE_LABEL:
        r = requests.get("https://photon.komoot.io/api/", params={"q": amen.replace("_", " "), "bbox": f"{w},{s},{e},{n}",
                         "limit": 100, "osm_tag": f"amenity:{amen}"}, headers=UA, timeout=25)
        r.raise_for_status()
        for f in r.json().get("features", []):
            lo, la = f["geometry"]["coordinates"]
            if s <= la <= n and w <= lo <= e:
                els.append({"lat": la, "lon": lo, "tags": {"amenity": amen}})
    return els


WORLDPOP = "WorldPop/GP/100m/R2025A/v1/pop"   # replaces the deprecated WorldPop/GP/100m/pop (2020)
WORLDPOP_YEAR = 2024


def worldpop():
    """People per 30 m cell: native 3-arcsec counts -> density (people/m², interpolated) x 900 m²."""
    img = ee.Image(ee.ImageCollection(WORLDPOP).filter(ee.Filter.eq("country", "IND"))
                   .filter(ee.Filter.eq("year", WORLDPOP_YEAR)).first()).select("population")
    area = ee.Image.pixelArea().reproject(img.projection())
    return img.resample("bilinear").divide(area.resample("bilinear")).multiply(900).rename("pop")


def refresh_pop(area_dir):
    """Re-fetch only the population layer of an analysed area (migration to the current WorldPop release)."""
    area_dir = Path(area_dir)
    meta = json.loads((area_dir / "meta.json").read_text())
    (s, w), (n, e) = meta["bounds"]
    df = pd.read_csv(area_dir / "grid.csv")
    n_ = int(round(len(df) ** 0.5))
    arr = ee.data.computePixels({
        "expression": worldpop(), "fileFormat": "NUMPY_NDARRAY",
        "grid": {"dimensions": {"width": n_, "height": n_}, "crsCode": "EPSG:4326",
                 "affineTransform": {"scaleX": (e - w) / n_, "shearX": 0, "translateX": w,
                                     "shearY": 0, "scaleY": -(n - s) / n_, "translateY": n}}})
    P = np.flipud(np.asarray(arr["pop"], float))
    pop = np.where(np.isfinite(P) & (P >= 0) & (P < 5000), P, 0)
    df["pop"] = np.round(pop[df.row.values, df.col.values], 3)
    df.loc[df.water.astype(bool), "pop"] = 0
    df.to_csv(area_dir / "grid.csv", index=False)
    meta["pop_source"] = f"WorldPop R2025A {WORLDPOP_YEAR}"
    (area_dir / "meta.json").write_text(json.dumps(meta))
    return float(df["pop"].sum())


def fetch_sites(bbox, timeout=15):
    """Query all Overpass mirrors in parallel; first valid answer wins. Returns element list or None."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    s, w, n, e = bbox
    q = f"""[out:json][timeout:40];(nwr["amenity"~"^(school|hospital|clinic|doctors|kindergarten|nursing_home)$"]({s},{w},{n},{e}););out center;"""

    def one(url):
        r = requests.post(url, data={"data": q}, timeout=timeout, headers=UA)
        r.raise_for_status()
        return r.json()["elements"]      # mirrors returning an HTML error page fail here
    ex = ThreadPoolExecutor(len(OVERPASS))
    futs = [ex.submit(one, u) for u in OVERPASS]
    try:
        for f in as_completed(futs, timeout=timeout + 5):
            try:
                res = f.result()
                ex.shutdown(wait=False, cancel_futures=True)
                return res
            except Exception:
                continue
    except Exception:
        pass
    ex.shutdown(wait=False, cancel_futures=True)
    try:
        return photon_sites(bbox)
    except Exception:
        return None


def apply_sites(df, els, s, w, dlat, dlon):
    df["site"] = ""
    for el in els:
        la, lo = (el["lat"], el["lon"]) if "lat" in el else (el["center"]["lat"], el["center"]["lon"])
        r, c = int(np.floor((la - s) / dlat)), int(np.floor((lo - w) / dlon))
        if 0 <= r < N and 0 <= c < N:
            df.loc[r * N + c, "site"] = SITE_LABEL.get(el["tags"].get("amenity"), "Clinic")
    return df
