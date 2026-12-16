"""Engine 2 · Cooling siting & investment optimiser.

Each intervention has (a) a physical suitability rule that says WHERE it can go and HOW MUCH fits in each
30 m block, (b) an effect on the land-surface drivers, and (c) a unit cost. The optimiser picks sited,
quantified actions (e.g. "14 street trees in block 2207") and scores every portfolio by joint simulation.
"""
import numpy as np, pandas as pd
from scipy.ndimage import uniform_filter, binary_dilation
from .data import N
from .model import exposure

A = 900.0  # m² per cell
CATALOG = {
    "street_trees":  dict(name="Street trees", unit="trees", cost=5100, color="#7bd389", group="Green",
                          desc="Native shade sapling in a kerb-side pit with a tree guard and 5 years of care.",
                          basis="govt", src="BBMP tender rate ₹3,100 per sapling incl. 5-yr upkeep (Deccan Herald, 2025) + ₹2,000 tree guard (low end of BBMP's ₹2,000–5,000)",
                          url="https://www.deccanherald.com/india/karnataka/bengaluru/cracks-in-bengalurus-green-goals-3606627"),
    "tree_clusters": dict(name="Tree clusters", unit="trees", cost=3100, color="#2e9e4f", group="Green",
                          desc="Groups of native trees on unshaded open ground: compounds, verges, school yards.",
                          basis="govt", src="BBMP tender rate ₹3,100 per sapling incl. 5-yr upkeep (Deccan Herald, 2025); no individual guard",
                          url="https://www.deccanherald.com/india/karnataka/bengaluru/cracks-in-bengalurus-green-goals-3606627"),
    "miyawaki":      dict(name="Miyawaki micro-forest", unit="m²", cost=600, color="#0f5c2e", group="Green",
                          desc="Dense native micro-forest (3 saplings/m²) on bare or vacant land.",
                          basis="govt", src="Ahmedabad Municipal Corporation ~₹535/m² incl. soil prep and planting (Citizen Matters); rounded up to ₹600",
                          url="https://citizenmatters.in/miyawaki-urban-forests-floating-gardens-on-sabarmati-in-ahmedabad/"),
    "cool_roofs":    dict(name="Cool roofs", unit="m²", cost=300, color="#e8f1ff", group="Roofs",
                          desc="Solar-reflective white coating on existing roofs.",
                          basis="govt", src="Telangana Cool Roof Policy 2023–28: ₹300/m² (state Schedule of Rates)",
                          url="https://telanganatoday.com/indias-first-cool-roof-policy-launched-in-telangana"),
    "green_roofs":   dict(name="Green roofs", unit="m²", cost=7500, color="#b5d334", group="Roofs",
                          desc="Vegetated roof on large, flat, multi-storey RCC roofs.",
                          basis="market", src="No government rate; Indian extensive green-roof project ~₹7,500/m² (IndiaSpend)",
                          url="https://www.indiaspend.com/explainers/explained-as-indoor-heat-rises-can-india-turn-to-green-roofs-867308"),
    "cool_pavement": dict(name="Cool pavement", unit="m²", cost=400, color="#9fb3c8", group="Surfaces",
                          desc="High-albedo coating on roads, lanes and plazas.",
                          basis="market", src="No government rate; Telangana cool-roof rate ₹300/m² + ~33% for a traffic-grade coat",
                          url="https://telanganatoday.com/indias-first-cool-roof-policy-launched-in-telangana"),
    "permeable":     dict(name="Permeable paving", unit="m²", cost=1600, color="#19c3a6", group="Surfaces",
                          desc="Replace sealed parking and courtyards with open-jointed interlocking pavers.",
                          basis="govt", src="CPWD DSR 2023 item 16.68: 60 mm M-30 interlocking paver, laid, ~₹1,600/m²",
                          url="https://quickboq.in/dsr/civil/2023/chapter/road-work/"),
    "shade":         dict(name="Shade structures", unit="m²", cost=4500, color="#ff8a1f", group="Shade",
                          desc="Shade sails / canopies at school yards, hospital entrances and bus stops.",
                          basis="market", src="No government rate; tensile bus-stop shades ₹350–485/sq ft (≈ ₹3,800–5,200/m²) from Indian suppliers",
                          url="https://www.meridianinfra.org/bus-stop-tensile-structure-9355369.html"),
}
# Lifecycle attributes: (lifespan yrs, annual maintenance as share of capex, water L per unit per yr, yrs to full benefit)
LIFE = {'street_trees': (40, 0.03, 2000, 15), 'tree_clusters': (40, 0.03, 1500, 15), 'miyawaki': (40, 0.02, 300, 4), 'cool_roofs': (10, 0.02, 0, 0), 'green_roofs': (25, 0.05, 500, 1), 'cool_pavement': (7, 0.03, 0, 0), 'permeable': (20, 0.02, 0, 0), 'shade': (15, 0.03, 0, 0)}
WATER_RS_PER_L = 0.05     # ₹50 per kL (tanker/municipal), indicative
for _k, (_l, _m, _w, _y) in LIFE.items():
    CATALOG[_k].update(life=_l, maint=_m, water=_w, mature=_y)
KEYS = list(CATALOG)


def annualised(key, units, cost):
    c = CATALOG[key]
    return cost / c["life"] + cost * c["maint"] + units * c["water"] * WATER_RS_PER_L


def ramp(key, horizon=10):
    """Average share of full benefit delivered over the first `horizon` years (trees take time to grow)."""
    y = CATALOG[key]["mature"]
    if y <= 1: return 1.0
    t = np.arange(horizon) + 0.5
    return float(np.clip(0.05 + 0.95 * t / y, 0, 1).mean())
CANOPY = {"street_trees": 35.0, "tree_clusters": 50.0}  # m² mature canopy per tree


def _parts(df):
    bc, imp = df.building_cover.values, df.impervious.values
    open_ground = np.clip(1 - imp, 0, 1)                 # unsealed, unbuilt
    paved_open = np.clip(imp - bc, 0, 1)                 # roads, parking, courtyards
    land = ~df.water.values
    road = (df.landuse.values == "Paved / roads") | ((paved_open > 0.5) & (bc < 0.2))
    site = (df.site.values != "").astype(float).reshape(N, N)
    near_site = uniform_filter(site, 5, mode="constant").ravel() > 0   # within ~60 m of a sensitive site
    return bc, imp, open_ground, paved_open, land, road, near_site


# Smallest work order worth sending a crew for
MIN_UNITS = {"street_trees": 3, "tree_clusters": 5, "miyawaki": 100, "cool_roofs": 60, "green_roofs": 100,
             "cool_pavement": 100, "permeable": 50, "shade": 60}


def capacity(df):
    """Units of each intervention that physically fit in each cell (0 = not suitable)."""
    bc, imp, og, po, land, road, near = _parts(df)
    nd, alb, h = df.ndvi.values, df.albedo.values, df.height.values
    cap = {
        "street_trees":  np.where(land & road & (nd < 0.5), np.floor(np.minimum(8, po * 12)), 0),
        "tree_clusters": np.where(land & (og > 0.15) & (nd < 0.5), np.floor(og * A * 0.5 / 50), 0),
        "miyawaki":      np.where(land & (nd < 0.3) & (og > 0.3) & (bc < 0.15), np.minimum(400, og * A * 0.6), 0),
        "cool_roofs":    np.where(land & (bc > 0.1) & (alb < 0.3), bc * A * 0.85, 0),
        "green_roofs":   np.where(land & (bc > 0.35) & (h >= 9), bc * A * 0.4, 0),
        "cool_pavement": np.where(land & (po > 0.3), po * A * 0.6, 0),
        "permeable":     np.where(land & (po > 0.2) & ~road, po * A * 0.4, 0),
        "shade":         np.where(land & near & (po + og > 0.2), 120.0, 0),
    }
    # protect existing green space: no works inside parks / lake edges (judged on the 150 m surroundings, not one block)
    from scipy.ndimage import uniform_filter
    green = (df.landuse.values == "Green space") | (df.landuse.values == "Lake")
    park = uniform_filter(green.reshape(N, N).astype(float), 5, mode="nearest").ravel() > 0.5
    park |= uniform_filter(nd.reshape(N, N), 5, mode="nearest").ravel() > 0.45
    out = {}
    for k, v in cap.items():
        v = np.round(v, 0)
        if k != "cool_roofs" and k != "green_roofs": v = np.where(park, 0, v)   # roofs inside parks (pavilions) are fine
        if k in ("street_trees", "tree_clusters", "miyawaki"): v = np.where(green, 0, v)   # already tree-covered
        out[k] = np.where(v >= MIN_UNITS[k], v, 0)
    return out


def apply(d, idx, key, units):
    """Apply `units` of intervention `key` to cells idx (in place on copy d)."""
    u = np.asarray(units, float)
    f = (u * CANOPY[key] if key in CANOPY else u) / A     # share of the cell affected
    nd, imp, alb, sh = (d.loc[idx, c].values for c in ("ndvi", "impervious", "albedo", "shade"))
    if key in ("street_trees", "tree_clusters"):
        nd = nd + 0.55 * f; imp = imp - (0.2 * f if key == "tree_clusters" else 0)
    elif key == "miyawaki":   nd = nd + 0.65 * f; imp = imp - 0.1 * f
    elif key == "cool_roofs": alb = alb + 0.5 * f
    elif key == "green_roofs": nd = nd + 0.4 * f; alb = alb + 0.1 * f
    elif key == "cool_pavement": alb = alb + 0.2 * f
    elif key == "permeable":  imp = imp - f; alb = alb + 0.05 * f
    elif key == "shade":      sh = sh + f
    d.loc[idx, "ndvi"] = np.clip(nd, -1, 0.85); d.loc[idx, "impervious"] = np.clip(imp, 0, 1)
    d.loc[idx, "albedo"] = np.clip(alb, 0, 0.65); d.loc[idx, "shade"] = np.clip(sh, 0, 1)
    return d


def reach(cells):
    """Cells whose prediction can change when `cells` change: the model's 150 m (5x5) neighbourhood."""
    m = np.zeros(N * N, bool); m[np.asarray(cells, int)] = True
    return np.where(binary_dilation(m.reshape(N, N), np.ones((5, 5), bool)).ravel())[0]


def weights(df, mode="people"):
    site = df.site.values != ""
    if mode == "vulnerable":   # protect schools/hospitals/clinics and their surroundings first
        near = uniform_filter(site.astype(float).reshape(N, N), 7, mode="constant").ravel() > 0
        return df["pop"].values * np.where(near, 5, 0.5) + np.where(site, 1000, 0)
    return df["pop"].values * np.where(site, 3, 1) + np.where(site, 200, 0)


def candidates(model, df, costs, keys, mode):
    cap, w = capacity(df), weights(df, mode)
    rows = []
    for k in keys:
        idx = np.where(cap[k] > 0)[0]
        if not len(idx): continue
        d = apply(df.copy(), idx, k, cap[k][idx])
        dl = model.simulate(d, idx)
        dT = dl["lst_day"] + 0.5 * dl["lst_night"]
        ben = -dT[idx] * w[idx]
        rows.append(pd.DataFrame({"cell": idx, "key": k, "units": cap[k][idx], "cost": cap[k][idx] * costs[k],
                                  "benefit": ben, "dT": dl["lst_day"][idx]}))
    c = pd.concat(rows, ignore_index=True)
    c = c[(c.benefit > 0) & (c.cost > 0)].copy()
    c["annual"] = [annualised(k, u, co) for k, u, co in zip(c.key, c.units, c.cost)]
    c["ramp"] = c.key.map(lambda k: ramp(k))
    # rank by 10-yr-average benefit per rupee of capex + 10 yrs of lifecycle running cost
    c["ratio"] = c.benefit * c.ramp / (c.cost + 10 * (c.annual - c.cost / c.key.map(lambda k: CATALOG[k]["life"])))
    return c


MAX_PER_BLOCK = 2   # spread the budget: at most two intervention types on one 30 m block


def fill(c, budget, order, costs):
    """Greedy fractional knapsack in the given order (at most MAX_PER_BLOCK picks per block),
    whole blocks while they fit, then one partial block."""
    o = c.loc[order]
    if not len(o) or budget <= 0: return c.iloc[:0]
    keep, used, left = [], {}, float(budget)
    for ix, cell, cost in zip(o.index, o.cell.values, o.cost.values):
        if used.get(cell, 0) >= MAX_PER_BLOCK or cost > left: continue
        keep.append(ix); used[cell] = used.get(cell, 0) + 1; left -= cost
        if left < 1: break
    out = o.loc[keep]
    rest = o.drop(keep)
    rest = rest[[used.get(x, 0) < MAX_PER_BLOCK for x in rest.cell.values]]
    if len(rest) and left > 0:
        r = rest.iloc[0].copy()
        u = np.floor(left / costs[r.key])
        if u >= MIN_UNITS[r.key]:
            fr = u / r.units; r["units"], r["cost"], r["benefit"] = u, u * costs[r.key], r.benefit * fr
            r["annual"] = r.annual * fr
            out = pd.concat([out, r.to_frame().T.astype(out.dtypes.to_dict())])
    return out


def cap_blocks(p):
    """Enforce MAX_PER_BLOCK on a combined pick list, keeping the best-ratio picks of each block."""
    if not len(p): return p
    p = p.sort_values("ratio", ascending=False)
    return p[p.groupby("cell").cumcount() < MAX_PER_BLOCK]


def evaluate(model, df, picks, mode):
    d = df.copy()
    for k, g in picks.groupby("key"):
        d = apply(d, g.cell.values.astype(int), k, g.units.values)
    dl = model.simulate(d, reach(picks.cell.values) if len(picks) else np.array([], int))
    w = weights(df, mode)
    return {"exposure": float(-(dl["lst_day"] + 0.5 * dl["lst_night"]) @ w), "cost": float(picks.cost.sum()),
            "dday": dl["lst_day"], "dnight": dl["lst_night"], "picks": picks}


def optimise(model, df, budget, costs=None, keys=KEYS, mode="people", seed=0, c=None):
    costs = {k: CATALOG[k]["cost"] for k in KEYS} | (costs or {})
    keys = [k for k in keys if k in CATALOG] or KEYS
    if c is None: c = candidates(model, df, costs, keys, mode)
    hot = model.base["lst_day"]
    by_ratio = c.sort_values("ratio", ascending=False).index
    res = {
        "Hottest-first": evaluate(model, df, fill(c, budget, c.assign(h=hot[c.cell]).sort_values(["h", "ratio"], ascending=False).index, costs), mode),
        "Random": evaluate(model, df, fill(c, budget, c.sample(frac=1, random_state=seed).index, costs), mode),
        "Cool roofs only": evaluate(model, df, fill(c, budget, c[c.key == "cool_roofs"].sort_values("ratio", ascending=False).index, costs), mode),
        "Trees only": evaluate(model, df, fill(c, budget, c[c.key.isin(["street_trees", "tree_clusters"])].sort_values("ratio", ascending=False).index, costs), mode),
    }
    best = evaluate(model, df, fill(c, budget, by_ratio, costs), mode)
    # diversified variants (reserve a share of budget for each intervention type), keep the best by joint simulation
    for k in c.key.unique():
        for share in (0.35,):
            p1 = fill(c[c.key == k], budget * share, c[c.key == k].sort_values("ratio", ascending=False).index, costs)
            rest = c.drop(p1.index, errors="ignore")
            p = cap_blocks(pd.concat([p1, fill(rest, budget - p1.cost.sum(), rest.sort_values("ratio", ascending=False).index, costs)]))
            r = evaluate(model, df, p, mode)
            if r["exposure"] > best["exposure"]: best = r
    # the single-type plans are valid plans too: never recommend something worse than them
    for name in ("Cool roofs only", "Trees only"):
        if res[name]["exposure"] > best["exposure"]: best = res[name]
    res = {"Isoterra optimised": best, **res}
    return res, costs


def optimise_target(model, df, target_frac, costs=None, keys=KEYS, mode="people"):
    """Fixed-cooling-target mode: least budget whose optimised plan reaches target_frac of the maximum achievable."""
    costs = {k: CATALOG[k]["cost"] for k in KEYS} | (costs or {})
    keys = [k for k in keys if k in CATALOG] or KEYS
    c = candidates(model, df, costs, keys, mode)
    order = c.sort_values("ratio", ascending=False).index
    full = float(c.cost.sum())
    max_exp = evaluate(model, df, fill(c, full, order, costs), mode)["exposure"]   # most cooling the plan rules allow
    goal = target_frac * max_exp
    lo, hi = 0.0, full
    for _ in range(9):
        mid = (lo + hi) / 2
        if evaluate(model, df, fill(c, mid, order, costs), mode)["exposure"] >= goal: hi = mid
        else: lo = mid
    budget = hi
    res, costs = optimise(model, df, budget, costs, keys, mode, c=c)
    return res, costs, {"budget": budget, "goal": goal, "max_exposure": max_exp, "max_cost": full}
