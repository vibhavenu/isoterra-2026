"""Engine 3 · Urban Thermal Impact Accounting (v2).

Before/after simulation, day and night thermal liability, Heat Impact Radius (100/250/500 m),
species-aware cooling debt, alternative designs, Thermal Impact Budget search and Heat Neutrality check.
All figures are planning indicators (surface-temperature proxy), not legal liabilities.
"""
import numpy as np, pandas as pd
from itertools import product
from .data import CELL

A = CELL * CELL
CANOPY_PER_TREE = 50.0          # m² mature canopy per tree (solution §4)
TREES_PER_FULL_CELL = 12        # mature trees in a fully vegetated 30 m block (NDVI≈0.7)

# Operational heat intensity, W per m² of FLOOR area (day, night): editable parametric profiles, not metered data
PROFILES = {
    "Residential apartment": {"ah": (4, 7), "cover": 0.45, "floors": 14, "note": "Evening/night occupancy; cooking and AC peak after sunset"},
    "Commercial complex / mall": {"ah": (12, 6), "cover": 0.6, "floors": 6, "note": "Afternoon to late evening; high HVAC load"},
    "IT park / office": {"ah": (14, 3), "cover": 0.5, "floors": 10, "note": "Weekday daytime occupancy; daytime AC and vehicles"},
    "Hospital": {"ah": (12, 12), "cover": 0.5, "floors": 8, "note": "Occupied and cooled 24 h; vulnerable occupants"},
    "School": {"ah": (6, 1), "cover": 0.35, "floors": 3, "note": "Daytime occupancy; playground exposure"},
    "Warehouse": {"ah": (2, 1), "cover": 0.75, "floors": 2, "note": "Large exposed roof; low occupancy"},
    "Factory": {"ah": (25, 18), "cover": 0.6, "floors": 2, "note": "Shift-based; process heat needs site-specific input"},
}
ROOFS = {"Dark (tar/metal)": 0.10, "Standard concrete": 0.18, "Cool / reflective": 0.55}
PARKING = {"Asphalt / concrete": (1.0, 0.0), "Permeable pavers": (0.4, 0.0), "Shaded permeable": (0.4, 0.3)}  # (sealing, shade)
SPECIES = {"Fast (Rain tree, Gulmohar)": 12, "Medium (Neem, Pongamia)": 18, "Slow (Banyan, Peepal)": 25}  # years to maturity
ZONES = [(0, 100, 1.0), (100, 250, 0.6), (250, 500, 0.3)]   # assessment zones and planning weights (to calibrate)
LEVER_COST = {"retain_tree": 4500, "roof_std_m2": 150, "roof_cool_m2": 300, "permeable_m2": 1400,
              "shade_m2": 2500, "efficient_ops_m2_floor": 120, "sapling": 5100}
BUILD_COST_M2 = 30000   # ₹ per m² floor area, indicative construction cost (for context only)


def growth(years, maturity):
    """Fraction of mature canopy reached by a sapling after `years` (logistic, 5 % at planting)."""
    t = np.asarray(years, float)
    g = 1 / (1 + np.exp(-(t - maturity / 2) / (maturity / 8)))
    g0 = 1 / (1 + np.exp(4))
    return np.clip((g - g0) / (1 - g0) * 0.95 + 0.05, 0, 1)


def plot_cells(df, center, radius):
    r, c = df.loc[center, ["row", "col"]]
    return df[(abs(df.row - r) <= radius) & (abs(df.col - c) <= radius) & ~df.water].index


def trees_on(df, cells):
    return float((df.loc[cells, "ndvi"].clip(0, 0.8) / 0.7 * TREES_PER_FULL_CELL).sum())


def develop(df, cells, s, horizon=1):
    """Apply a design `s` (dict) to the plot. `horizon` = years after completion (sapling growth)."""
    d = df.copy()
    n = len(cells)
    trees_now = max(s["trees_on_plot"], 1e-6)
    removed = s["trees_removed"] * (1 - s.get("retain", 0))
    keep_share = 1 - removed / trees_now
    cover, floors = s["cover"], s["floors"]
    seal, shade = PARKING[s["parking"]]
    nd0 = d.loc[cells, "ndvi"].values
    sap_canopy = s.get("saplings", 0) * CANOPY_PER_TREE * growth(horizon, SPECIES[s["species"]]) * s["survival"]
    nd = np.clip(nd0 * keep_share, 0.05, None) + 0.55 * sap_canopy / (A * n)
    d.loc[cells, "ndvi"] = np.clip(nd, -1, 0.85)
    d.loc[cells, "building_cover"] = np.maximum(d.loc[cells, "building_cover"], cover)
    d.loc[cells, "height"] = floors * 3.3
    open_share = 1 - cover
    imp = cover + open_share * s["paved_open"] * seal
    d.loc[cells, "impervious"] = np.maximum(d.loc[cells, "building_cover"].values, imp)   # the design sets the paving
    d.loc[cells, "albedo"] = ROOFS[s["roof"]] * cover + d.loc[cells, "albedo"].values * (1 - cover)
    d.loc[cells, "shade"] = open_share * s["paved_open"] * shade
    eff = s.get("ops_eff", 1.0)
    ahd, ahn = PROFILES[s["kind"]]["ah"]
    floor_share = cover * floors                    # m² floor per m² land
    d.loc[cells, "ah_day"] = ahd * floor_share * eff
    d.loc[cells, "ah_night"] = ahn * floor_share * eff
    return d


def _dist(df, cells):
    """Distance (m) from each cell centre to the nearest plot cell centre."""
    pr, pc = df.loc[cells, "row"].values, df.loc[cells, "col"].values
    r, c = df.row.values[:, None], df.col.values[:, None]
    return np.sqrt(((r - pr) ** 2 + (c - pc) ** 2).min(1)) * CELL


def _weights(df, dist):
    zw = np.select([dist <= 100, dist <= 250, dist <= 500], [z[2] for z in ZONES], 0.0)
    vul = np.where(df.site.values != "", 3.0, 1.0)
    return (df["pop"].values * vul + np.where(df.site.values != "", 200, 0)) * zw


def assess(model, df, cells, s, idx, dist, horizon=1):
    d = develop(df, cells, s, horizon)
    dl = model.simulate(d, idx)
    w = _weights(df, dist)
    day = float(np.maximum(dl["lst_day"], 0) @ w)
    night = float(np.maximum(dl["lst_night"], 0) @ w)
    sites = (df.site.values != "") & (dist <= 500)
    worst = float(max(dl["lst_day"][sites].max(initial=0), dl["lst_night"][sites].max(initial=0)))
    return {"day": day, "night": night, "total": day + night, "dl": dl, "worst_site": worst}


GRADES = [(80, "A", "Low impact"), (65, "B", "Moderate impact"), (50, "C", "Significant impact"),
          (35, "D", "High impact"), (0, "E", "Severe impact")]


def scorecard(df, dl, dist, s, removed):
    """0–100 sub-scores (higher = cooler, more responsible) and an overall A–E grade."""
    peak_d = float(dl["lst_day"].max(initial=0)); peak_n = float(dl["lst_night"].max(initial=0))
    ring = (dist > 0) & (dist <= 500)
    pop = float(df["pop"].values[ring].sum()) or 1.0
    warmed = float(df["pop"].values[ring & ((dl["lst_day"] > 0.1) | (dl["lst_night"] > 0.1))].sum())
    sites_hit = int((ring & (df.site.values != "") & ((dl["lst_day"] > 0.1) | (dl["lst_night"] > 0.1))).sum())
    trees = max(s["trees_on_plot"], 1e-6)
    sub = {"Day heat": 100 - 15 * peak_d, "Night heat": 100 - 20 * peak_n,
           "Tree preservation": 100 * (1 - removed / trees) if s["trees_on_plot"] >= 1 else 100,
           "Neighbourhood": 100 - 250 * warmed / pop - 20 * sites_hit}
    sub = {k: int(round(min(100, max(0, v)))) for k, v in sub.items()}
    overall = int(round(np.mean(list(sub.values()))))
    g = next(x for x in GRADES if overall >= x[0])
    return {"sub": sub, "overall": overall, "grade": g[1], "verdict": g[2], "peak_day": round(peak_d, 2),
            "peak_night": round(peak_n, 2), "warmed_pop": round(warmed), "sites_hit": sites_hit}


def cooling_debt(removed, saplings, survival, maturity, years=30):
    t = np.arange(years + 1)
    lost = removed * CANOPY_PER_TREE
    regrown = np.minimum(saplings * survival * CANOPY_PER_TREE * growth(t, maturity), lost)
    return {"years": t.tolist(), "lost": [round(lost)] * len(t), "regrown": np.round(regrown).tolist(),
            "total": float((lost - regrown).sum())}


def lever_cost(s, base, n_cells):
    """Capex (₹) of the design levers relative to the developer's original proposal."""
    roof_area = s["cover"] * A * n_cells
    open_paved = (1 - s["cover"]) * s["paved_open"] * A * n_cells
    floor = s["cover"] * s["floors"] * A * n_cells
    c = s.get("retain", 0) * s["trees_removed"] * LEVER_COST["retain_tree"]
    if s["roof"] != base["roof"]:
        c += roof_area * (LEVER_COST["roof_cool_m2"] if s["roof"].startswith("Cool") else LEVER_COST["roof_std_m2"])
    if s["parking"] != base["parking"]:
        c += open_paved * LEVER_COST["permeable_m2"] + (open_paved * 0.3 * LEVER_COST["shade_m2"] if s["parking"].startswith("Shaded") else 0)
    if s.get("ops_eff", 1) < 1: c += floor * LEVER_COST["efficient_ops_m2_floor"]
    c += max(0, s.get("saplings", 0) - base.get("saplings", 0)) * LEVER_COST["sapling"]
    return float(c)


def run(model, df, center, size, spec, target=0.65, budget=None, horizon=10):
    """Full accounting: original vs alternatives vs least-cost neutral design."""
    cells = plot_cells(df, center, size)
    from .siting import reach
    idx = reach(cells)   # only plot cells change; the model can only respond within its 150 m neighbourhood
    dist = _dist(df, cells)
    spec = dict(spec)
    spec.setdefault("trees_on_plot", trees_on(df, cells))
    cut = spec.pop("trees_cut", 0.75)
    spec["trees_removed"] = min(spec.get("trees_removed", spec["trees_on_plot"] * cut), spec["trees_on_plot"])
    spec.setdefault("saplings", spec["trees_removed"])
    floor_area = spec["cover"] * spec["floors"] * A * len(cells)

    def score(s, label):
        now = assess(model, df, cells, s, idx, dist, 1)
        later = assess(model, df, cells, s, idx, dist, horizon)
        rem = s["trees_removed"] * (1 - s.get("retain", 0))
        debt = cooling_debt(rem, s.get("saplings", rem), s["survival"], SPECIES[s["species"]])
        sc = scorecard(df, now["dl"], dist, s, rem)
        return {"label": label, "scores": sc, "spec": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in s.items()},
                "day": round(now["day"], 1), "night": round(now["night"], 1), "total": round(now["total"], 1),
                "total_h": round(later["total"], 1), "worst_site": round(now["worst_site"], 2),
                "debt": round(debt["total"]), "trees_kept": round(s["trees_on_plot"] - rem),
                "cost": round(lever_cost(s, spec, len(cells))), "_now": now, "_debt": debt}

    original = score(spec, "Original proposal")
    alts = [original]
    # A: preserve trees: compact footprint, add floors to keep floor area
    a = {**spec, "retain": 0.6, "cover": round(spec["cover"] * 0.85, 3)}
    a["floors"] = int(np.ceil(spec["cover"] * spec["floors"] / a["cover"]))
    alts.append(score(a, "A · Preserve trees"))
    # B: revised design: A + cool roof + shaded permeable parking + efficient operations
    b = {**a, "retain": 0.7, "roof": "Cool / reflective", "parking": "Shaded permeable", "ops_eff": 0.7}
    alts.append(score(b, "B · Revised design"))

    # Thermal Impact Budget / Heat Neutrality search over discrete design levers (floor area held constant)
    L0 = original["total"]
    # Greedy marginal search: repeatedly apply the lever step that removes most heat per rupee (≈25 simulations)
    LEV = {"retain": [0, .3, .6, .85], "roof": [r for r in ROOFS if ROOFS[r] >= ROOFS[spec["roof"]]],
           "parking": list(PARKING)[list(PARKING).index(spec["parking"]):], "ops_eff": [1.0, 0.85, 0.7], "compact": [1.0, 0.85]}
    def make(pos):
        v = {k: LEV[k][i] for k, i in pos.items()}
        s = {**spec, "retain": v["retain"], "roof": v["roof"], "parking": v["parking"], "ops_eff": v["ops_eff"],
             "cover": round(spec["cover"] * v["compact"], 3)}
        s["floors"] = int(np.ceil(spec["cover"] * spec["floors"] / s["cover"]))
        return s
    def evals(pos):
        s = make(pos); r = assess(model, df, cells, s, idx, dist, 1); c = lever_cost(s, spec, len(cells))
        frontier.append((c, r["total"]))
        return s, r, c
    frontier = []
    pos = {k: 0 for k in LEV}
    s0, r0, c0 = make(pos), original["_now"], 0.0
    ok = lambda r: r["total"] <= (1 - target) * L0 and r["worst_site"] <= 0.1
    best = (s0, r0, c0)
    while not ok(best[1]):
        moves = []
        for k in LEV:
            if pos[k] + 1 < len(LEV[k]):
                p2 = {**pos, k: pos[k] + 1}
                s2, r2, c2 = evals(p2)
                if budget is not None and c2 > budget: continue
                gain = best[1]["total"] - r2["total"]
                moves.append((gain / max(c2 - best[2], 1.0), p2, s2, r2, c2))
        moves = [m for m in moves if m[3]["total"] < best[1]["total"] - 1e-6]
        if not moves: break
        _, pos, s2, r2, c2 = max(moves, key=lambda m: m[0])
        best = (s2, r2, c2)
    feasible = ok(best[1])
    best = (None, best[0], feasible)
    neutral = score(best[1], "Least-cost meeting target" if best[2] else "Best achievable within budget")
    neutral["feasible"] = bool(best[2])
    alts.append(neutral)

    # zones & receptors for the original proposal
    dl = original["_now"]["dl"]
    zones = []
    for lo, hi, wgt in ZONES:
        m = (dist > lo) & (dist <= hi) if lo else (dist <= hi)
        sites = df.index[m & (df.site.values != "")]
        zones.append({"zone": f"{lo}–{hi} m", "weight": wgt, "pop": round(float(df["pop"].values[m].sum())),
                      "warmed_pop": round(float(df["pop"].values[m & (dl["lst_day"] > 0.1)].sum())),
                      "max_day": round(float(dl["lst_day"][m].max(initial=0)), 2),
                      "max_night": round(float(dl["lst_night"][m].max(initial=0)), 2),
                      "sites": [{"type": df.site[j], "day": round(float(dl["lst_day"][j]), 2),
                                 "night": round(float(dl["lst_night"][j]), 2), "lat": float(df.lat[j]), "lon": float(df.lon[j])}
                                for j in sites]})
    out_alts = [{k: v for k, v in x.items() if not k.startswith("_")} for x in alts]
    lu = df.landuse.values[list(cells)]
    green_share = float(((lu == "Green space") | (lu == "Lake")).mean())
    return {"green_share": round(green_share, 2), "cells": [int(c) for c in cells], "floor_area": round(floor_area), "build_cost": round(floor_area * BUILD_COST_M2), "trees_on_plot": round(spec["trees_on_plot"]),
            "trees_estimated": "trees_user" not in spec, "zones": zones, "alternatives": out_alts,
            "debt": original["_debt"], "debt_best": alts[-1]["_debt"], "target": target, "horizon": horizon,
            "dday": dl["lst_day"], "dnight": dl["lst_night"],
            "after_day": model.base["lst_day"] + dl["lst_day"], "after_night": model.base["lst_night"] + dl["lst_night"],
            "best_dday": alts[-1]["_now"]["dl"]["lst_day"],
            "frontier": sorted(frontier)[:: max(1, len(frontier) // 60)]}
