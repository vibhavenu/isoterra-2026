"""3D building footprints for an area: Google Open Buildings v3 polygons + 2023 satellite-derived heights.

Not LiDAR: heights come from Google's Open Buildings 2.5D Temporal dataset (~1.5 m typical error).
Cached to buildings.geojson in the area folder.
"""
import json, requests, numpy as np
from pathlib import Path
from .data import N


def fetch(area_dir, max_n=25000, bounds=None):
    p = Path(area_dir) / "buildings.geojson"
    if p.exists():
        return json.loads(p.read_text())
    import ee
    if bounds is None:
        bounds = json.loads((Path(area_dir) / "meta.json").read_text())["bounds"]
    (s, w), (n, e) = bounds
    aoi = ee.Geometry.Rectangle([w, s, e, n])
    fc = (ee.FeatureCollection("GOOGLE/Research/open-buildings/v3/polygons").filterBounds(aoi)
          .filter(ee.Filter.gte("confidence", 0.7)).limit(max_n))
    hgt = (ee.ImageCollection("GOOGLE/Research/open-buildings-temporal/v1").filterBounds(aoi)
           .filter(ee.Filter.calendarRange(2023, 2023, "year")).mosaic().select("building_height"))
    fc = hgt.reduceRegions(collection=fc, reducer=ee.Reducer.mean().setOutputs(["h"]), scale=4, tileScale=8)
    fc = fc.map(lambda f: ee.Feature(f.geometry().simplify(0.5), {"h": f.get("h"), "a": f.get("area_in_meters")}))
    url = fc.getDownloadURL(filetype="geojson")
    gj = requests.get(url, timeout=300).json()
    dlat, dlon = (n - s) / N, (e - w) / N
    feats = []
    for f in gj["features"]:
        g = f["geometry"]
        if g["type"] == "MultiPolygon":
            g = {"type": "Polygon", "coordinates": g["coordinates"][0]}
        if g["type"] != "Polygon": continue
        ring = np.asarray(g["coordinates"][0])
        lo, la = ring[:, 0].mean(), ring[:, 1].mean()
        r, c = int(np.floor((la - s) / dlat)), int(np.floor((lo - w) / dlon))
        if not (0 <= r < N and 0 <= c < N): continue
        h = f["properties"].get("h")
        h = float(h) if h is not None and np.isfinite(h) else 4.0
        g["coordinates"] = [[[round(x, 6), round(y, 6)] for x, y in ring]]
        feats.append({"type": "Feature", "geometry": g,
                      "properties": {"h": round(max(3.0, min(h, 150.0)), 1), "cell": r * N + c,
                                     "area": round(float(f["properties"].get("a") or 0))}})
    out = {"type": "FeatureCollection", "features": feats,
           "source": "Google Open Buildings v3 footprints (confidence ≥ 0.7) + Open Buildings 2.5D Temporal 2023 heights"}
    p.write_text(json.dumps(out, separators=(",", ":")))
    return out
