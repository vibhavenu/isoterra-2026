"""Study-area grid. Builds a 30 m grid (one row per cell).

Default: a physically-structured demo area modelled on a south-Bengaluru
neighbourhood (lake, park, dense core, industrial belt, arterial roads).
Swap in real data by writing data/grid.csv with the same columns
(see scripts/gee_export.py).
"""
import numpy as np, pandas as pd
from scipy.ndimage import gaussian_filter, distance_transform_edt
from pathlib import Path

N, CELL = 64, 30.0  # 64x64 cells of 30 m  ->  ~1.9 km x 1.9 km
LAT0, LON0 = 12.925, 77.615
FEATURES = ["ndvi", "impervious", "building_cover", "height", "albedo", "water_dist"]
DATA = Path(__file__).resolve().parent.parent / "data"


def _field(rng, s):
    f = gaussian_filter(rng.normal(size=(N, N)), s)
    return (f - f.min()) / (f.max() - f.min())


def generate(seed=7):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:N, 0:N]
    water = ((xx - 12) / 8) ** 2 + ((yy - 48) / 6) ** 2 < 1                       # lake
    park = (((xx - 44) / 7) ** 2 + ((yy - 46) / 6) ** 2 < 1) & ~water             # park
    core = np.exp(-(((xx - 36) / 14) ** 2 + ((yy - 22) / 12) ** 2))               # dense core
    indus = (xx > 48) & (yy < 18)                                                 # industrial belt
    road = (abs(yy - 32) <= 1) | (abs(xx - 26) <= 1) | (abs(xx + yy - 70) <= 1)   # arterials

    texture = _field(rng, 3)
    bc = np.clip(0.15 + 0.55 * core + 0.2 * texture + 0.35 * indus, 0, 0.9)
    bc[water | park] = 0.02
    bc[road] *= 0.3
    imperv = np.clip(bc + 0.15 + 0.15 * _field(rng, 2) + 0.5 * road, 0, 1)
    imperv[water] = 0; imperv[park] = 0.08
    ndvi = np.clip(0.75 - 0.8 * imperv + 0.15 * _field(rng, 2), 0.02, 0.85)
    ndvi[water] = -0.1; ndvi[park] = 0.7 + 0.1 * texture[park]
    height = np.clip(4 + 30 * core * texture + rng.normal(0, 2, (N, N)), 3, 45) * (bc > 0.05)
    height[indus] = 9
    albedo = np.clip(0.16 + 0.05 * _field(rng, 4) - 0.04 * indus + 0.06 * park, 0.08, 0.3)
    albedo[water] = 0.06
    wdist = distance_transform_edt(~water) * CELL
    pop = np.clip(bc * (height / 3) * 900 * 0.04 * (1 - indus * 0.9), 0, None) * (1 + 0.3 * texture)

    df = pd.DataFrame({
        "row": yy.ravel(), "col": xx.ravel(),
        "lat": LAT0 + yy.ravel() * CELL / 111_000,
        "lon": LON0 + xx.ravel() * CELL / (111_000 * np.cos(np.radians(LAT0))),
        "ndvi": ndvi.ravel(), "impervious": imperv.ravel(), "building_cover": bc.ravel(),
        "height": height.ravel(), "albedo": albedo.ravel(), "water_dist": wdist.ravel(),
        "pop": pop.ravel(), "water": water.ravel(), "landuse": np.select(
            [water.ravel(), park.ravel(), indus.ravel(), road.ravel(), bc.ravel() > 0.5],
            ["Lake", "Park", "Industrial", "Road", "Dense residential"], "Mixed residential"),
    })
    # Sensitive sites (schools / hospitals / elderly homes)
    cand = df[(df.landuse.isin(["Dense residential", "Mixed residential"]))].index
    sites = rng.choice(cand, 14, replace=False)
    df["site"] = ""
    for i, s in enumerate(sites):
        df.loc[s, "site"] = ["School", "Hospital", "Elderly care", "Anganwadi"][i % 4]

    # "Observed" LST: physically-motivated surface energy proxy + spatial smoothing + sensor noise
    X = lambda c: df[c].values.reshape(N, N)
    near_water = np.exp(-X("water_dist") / 120)
    sm = lambda a, s=1.2: gaussian_filter(a, s)
    day = (31 + 13 * sm(imperv) - 9 * sm(ndvi.clip(0)) - 22 * (albedo - 0.16) + 3 * bc
           - 4 * near_water + 2.5 * indus + rng.normal(0, 0.6, (N, N)))
    day[water] = 27 + rng.normal(0, 0.3, water.sum())
    canyon = bc * np.clip(height / 20, 0, 2)
    night = (21.5 + 3.2 * sm(canyon, 2) + 2.2 * sm(imperv, 2) - 1.8 * sm(ndvi.clip(0), 2)
             - 1.5 * near_water + rng.normal(0, 0.35, (N, N)))
    night[water] = 23.5
    df["lst_day"], df["lst_night"] = day.ravel(), night.ravel()
    return df


def load(path=None):
    p = Path(path) / "grid.csv" if path else DATA / "grid.csv"
    if not p.exists() and not path:
        DATA.mkdir(exist_ok=True)
        generate().to_csv(p, index=False)
    df = pd.read_csv(p, keep_default_na=False)
    num = df.select_dtypes("number").columns
    df[num] = df[num].replace([np.inf, -np.inf], np.nan)
    df["pop"] = df["pop"].where(df["pop"].between(0, 5000), 0).fillna(0)   # WorldPop no-data (sea) -> 0
    df[num] = df[num].fillna(df[num].median())
    df["site"] = df["site"].astype(str)
    for c in ("shade", "ah_day", "ah_night"):
        if c not in df: df[c] = 0.0
    df["water"] = df["water"].astype(str).str.lower().isin(["true", "1"])
    return df
