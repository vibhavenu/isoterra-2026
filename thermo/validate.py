"""Historical validation: did the model predict the heat change of places that were actually built up?

Before (summers 2016–2018) vs after (summers 2023–2025) for the same 30 m grid:
  observed effect  = ΔLST(developed cell) − median ΔLST(unchanged control cells)   (difference-in-differences,
                     so background warming and year-to-year weather are not mistaken for a development effect)
  predicted effect = model(after surfaces) − model(before surfaces), using only the observed surface changes.
"""
import json, numpy as np
from pathlib import Path
from .data import N, CELL


def _fetch(lat, lon):
    import ee
    dlat = CELL / 110_574
    dlon = CELL / (111_320 * np.cos(np.radians(lat)))
    top, left = lat + N / 2 * dlat, lon - N / 2 * dlon
    aoi = ee.Geometry.Rectangle([left, top - N * dlat, left + N * dlon, top])
    P30 = ee.Projection("EPSG:4326").atScale(30)

    def period(y0, y1):
        f = ee.Filter.And(ee.Filter.calendarRange(y0, y1, "year"), ee.Filter.calendarRange(3, 5, "month"))
        ls = (ee.ImageCollection("LANDSAT/LC08/C02/T1_L2").merge(ee.ImageCollection("LANDSAT/LC09/C02/T1_L2"))
              .filterBounds(aoi).filter(f).filter(ee.Filter.lt("CLOUD_COVER", 30))
              .map(lambda i: i.updateMask(i.select("QA_PIXEL").bitwiseAnd(0b11000).eq(0))))
        lst = ls.select("ST_B10").median().multiply(0.00341802).add(149 - 273.15)
        sr = ls.select(["SR_B4", "SR_B5"]).median().multiply(0.0000275).add(-0.2)
        return lst, sr.normalizedDifference(["SR_B5", "SR_B4"]), ls.size()

    def bc(year):
        ob = (ee.ImageCollection("GOOGLE/Research/open-buildings-temporal/v1").filterBounds(aoi)
              .filter(ee.Filter.calendarRange(year, year, "year")).mosaic())
        return (ob.select("building_presence").gt(0.5).unmask(0)
                .setDefaultProjection(ee.Projection("EPSG:4326").atScale(4))
                .reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(P30))

    l0, n0, c0 = period(2016, 2018)
    l1, n1, c1 = period(2023, 2025)
    img = ee.Image.cat([l0.rename("lst0"), l1.rename("lst1"), n0.rename("ndvi0"), n1.rename("ndvi1"),
                        bc(2016).rename("bc0"), bc(2023).rename("bc1")]).toFloat()
    arr = ee.data.computePixels({"expression": img, "fileFormat": "NUMPY_NDARRAY",
                                 "grid": {"dimensions": {"width": N, "height": N}, "crsCode": "EPSG:4326",
                                          "affineTransform": {"scaleX": dlon, "shearX": 0, "translateX": left,
                                                              "shearY": 0, "scaleY": -dlat, "translateY": top}}})
    out = {k: np.flipud(np.asarray(arr[k], float)).ravel() for k in arr.dtype.names}
    out["scenes"] = (c0.getInfo(), c1.getInfo())
    return out


def run(hm, df, area_dir):
    p = Path(area_dir) / "validation.json"
    if p.exists():
        return json.loads(p.read_text())
    meta = json.loads((Path(area_dir) / "meta.json").read_text())
    F = _fetch(meta["lat"], meta["lon"])
    ok = np.isfinite(F["lst0"]) & np.isfinite(F["lst1"]) & np.isfinite(F["ndvi0"]) & np.isfinite(F["ndvi1"]) & ~df.water.values
    dl, dn, db = F["lst1"] - F["lst0"], F["ndvi1"] - F["ndvi0"], np.nan_to_num(F["bc1"] - F["bc0"])
    dev = ok & (((db > 0.15) & (dn < -0.03)) | (dn < -0.15))       # built up or cleared
    green = ok & (dn > 0.12) & (db < 0.05)                          # greened (trees grew / parks)
    ctrl = ok & (np.abs(db) < 0.03) & (np.abs(dn) < 0.03)
    if ctrl.sum() < 30 or (dev.sum() + green.sum()) < 8:
        res = {"status": "insufficient", "developed": int(dev.sum()), "greened": int(green.sum()), "controls": int(ctrl.sum()),
               "note": "Too few cells changed between 2016–18 and 2023–25 in this area for a meaningful test."}
        p.write_text(json.dumps(res)); return res
    background = float(np.median(dl[ctrl]))
    obs = dl - background
    # model: present-day grid (after) vs reconstructed before-state using only the observed surface change
    before = df.copy()
    before["ndvi"] = np.clip(df.ndvi.values - np.where(ok, dn, 0), -0.2, 0.9)
    before["building_cover"] = np.clip(df.building_cover.values - np.where(ok, db, 0), 0, 1)
    before["impervious"] = np.clip(df.impervious.values - np.where(ok, np.maximum(db, 0), 0), 0, 1)
    pred = -hm.simulate(before)["lst_day"]
    test = dev | green
    o, q = obs[test], pred[test]
    # benchmark: "no change" predictor (what you get if you ignore development)
    res = {"status": "ok", "scenes": F["scenes"], "developed": int(dev.sum()), "greened": int(green.sum()),
           "controls": int(ctrl.sum()), "background_warming": round(background, 2),
           "obs_dev": round(float(obs[dev].mean()), 2) if dev.any() else None,
           "pred_dev": round(float(pred[dev].mean()), 2) if dev.any() else None,
           "obs_green": round(float(obs[green].mean()), 2) if green.any() else None,
           "pred_green": round(float(pred[green].mean()), 2) if green.any() else None,
           "mae": round(float(np.abs(o - q).mean()), 2), "mae_null": round(float(np.abs(o).mean()), 2),
           "r": round(float(np.corrcoef(o, q)[0, 1]), 2) if len(o) > 2 else None,
           "sign_agree": round(float((np.sign(o) == np.sign(q)).mean()), 2),
           "points": [[round(float(a), 2), round(float(b), 2), "dev" if d else "green"]
                      for a, b, d in zip(o, q, dev[test])][:400],
           "cells": [int(i) for i in np.where(test)[0]]}
    p.write_text(json.dumps(res))
    return res
