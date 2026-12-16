"""Cooling optimisation (Engine 2) and Urban Thermal Impact Accounting (Engine 3)."""
import numpy as np, pandas as pd
from itertools import product
from .model import exposure

CELL_M2 = 900
# Indicative unit costs (₹) - editable in the app. Sources to cite: state cool-roof programmes, BBMP/NGO planting rates.
COSTS = {"cool_roof_m2": 450, "tree": 4000, "permeable_m2": 1400, "retain_tree": 9000}
TREES_PER_CELL = 12          # mature trees in a fully vegetated 30 m cell (ndvi≈0.7)
CANOPY_M2_PER_TREE = 60


def apply_action(df, idx, action, k=1.0):
    d = df
    if action == "Cool roofs":
        d.loc[idx, "albedo"] = d.loc[idx, "albedo"] + 0.45 * d.loc[idx, "building_cover"] * k
    elif action == "Tree clusters":
        k = k * (1 - d.loc[idx, "building_cover"])  # only open ground can host trees
        d.loc[idx, "ndvi"] = (d.loc[idx, "ndvi"] + 0.25 * k).clip(upper=0.8)
        d.loc[idx, "impervious"] = (d.loc[idx, "impervious"] - 0.12 * k).clip(lower=0)
    elif action == "Permeable paving":
        d.loc[idx, "impervious"] = (d.loc[idx, "impervious"] - 0.3 * k).clip(lower=0)
        d.loc[idx, "albedo"] = d.loc[idx, "albedo"] + 0.03 * k
    return d


def action_cost(df, idx, action, c=COSTS):
    bc = df.loc[idx, "building_cover"].values
    if action == "Cool roofs": return bc * CELL_M2 * c["cool_roof_m2"]
    if action == "Tree clusters": return (1 - bc) * 0.4 * TREES_PER_CELL * c["tree"] * 2.5  # incl. 3-yr care
    if action == "Permeable paving": return np.full(len(idx), 0.3 * CELL_M2 * c["permeable_m2"])


ACTIONS = ["Cool roofs", "Tree clusters", "Permeable paving"]


def candidates(model, df, costs, n=300, allowed=ACTIONS):
    """Score each (cell, action) by standalone exposure benefit (vectorised batch sim)."""
    base = model.base["lst_day"] + 0.5 * model.base["lst_night"]
    score = (base - base.mean()) * (df["pop"] + 1)
    cells = df[~df.water & (df.landuse != "Lake")].assign(s=score).nlargest(n, "s").index
    w = df["pop"].values * np.where(df.site != "", 3, 1) + np.where(df.site != "", 200, 0)
    rows = []
    for a in allowed:
        d = apply_action(df.copy(), cells, a)
        dl = model.simulate(d)
        ben = -(dl["lst_day"] + 0.5 * dl["lst_night"])[cells] * w[cells]
        cost = action_cost(df, cells, a, costs)
        rows.append(pd.DataFrame({"cell": cells, "action": a, "benefit": ben, "cost": cost}))
    c = pd.concat(rows)
    c = c[(c.cost > 1000) & (c.benefit > 0)]
    c["ratio"] = c.benefit / c.cost
    return c


def evaluate(model, df, picks):
    d = df.copy()
    for a, g in picks.groupby("action"):
        d = apply_action(d, g.cell.values, a)
    dl = model.simulate(d)
    return {"exposure": -exposure(df, dl["lst_day"] + 0.5 * dl["lst_night"]),
            "cost": float(picks.cost.sum()), "dday": dl["lst_day"], "dnight": dl["lst_night"]}


def _fill(c, budget, order):
    chosen, spent, used = [], 0, set()
    for _, r in c.loc[order].iterrows():
        if (r.cell, r.action) in used or spent + r.cost > budget: continue
        chosen.append(r); spent += r.cost; used.add((r.cell, r.action))
    return pd.DataFrame(chosen) if chosen else c.iloc[:0]


def optimise(model, df, budget, costs=COSTS, allowed=ACTIONS, seed=0):
    c = candidates(model, df, costs, allowed=allowed).reset_index(drop=True)
    hot = model.base["lst_day"]
    strategies = {
        "Isoterra optimised": c.sort_values("ratio", ascending=False).index,
        "Hottest-first": c.assign(h=hot[c.cell]).sort_values(["h", "benefit"], ascending=False).index,
        "Random": c.sample(frac=1, random_state=seed).index,
        "Trees only": c[c.action == "Tree clusters"].sort_values("ratio", ascending=False).index,
    }
    res = {}
    for k, order in strategies.items():
        p = _fill(c, budget, order)
        res[k] = {**evaluate(model, df, p), "picks": p}
    # Optimiser = best of several candidate portfolios, each scored by full joint simulation
    for a in allowed:
        for share in (0.5, 0.75):
            o1 = c[c.action == a].sort_values("ratio", ascending=False).index
            p1 = _fill(c, budget * share, o1)
            rest = c.drop(p1.index).sort_values("ratio", ascending=False).index
            p = pd.concat([p1, _fill(c.drop(p1.index), budget - p1.cost.sum(), rest)])
            r = {**evaluate(model, df, p), "picks": p}
            if r["exposure"] > res["Isoterra optimised"]["exposure"]:
                res["Isoterra optimised"] = r
    for a in allowed:
        p = _fill(c, budget, c[c.action == a].sort_values("ratio", ascending=False).index)
        r = {**evaluate(model, df, p), "picks": p}
        if r["exposure"] > res["Isoterra optimised"]["exposure"]:
            res["Isoterra optimised"] = r
    return res


# ---------------- Engine 3: Urban Thermal Impact Accounting ----------------
ROOFS = {"Dark (tar/metal)": 0.10, "Standard concrete": 0.18, "Cool / reflective": 0.55}


def plot_cells(df, center, radius):
    r, c = df.loc[center, ["row", "col"]]
    return df[(abs(df.row - r) <= radius) & (abs(df.col - c) <= radius) & ~df.water].index


def develop(df, cells, cover, floors, roof, tree_loss, paved_open, retain=0.0, permeable=False, plant=0.0):
    d = df.copy()
    loss = tree_loss * (1 - retain)
    nd = (d.loc[cells, "ndvi"] * (1 - loss)).clip(lower=0.05)
    d.loc[cells, "ndvi"] = (nd + plant * 0.3 * (1 - cover)).clip(upper=0.8)
    d.loc[cells, "building_cover"] = np.maximum(d.loc[cells, "building_cover"], cover)
    d.loc[cells, "height"] = floors * 3.3
    imp = cover + (1 - cover) * paved_open * (0.4 if permeable else 1.0) * (1 - 0.5 * plant)
    d.loc[cells, "impervious"] = np.maximum(d.loc[cells, "impervious"] * (1 - loss), imp)
    d.loc[cells, "albedo"] = ROOFS[roof] * cover + d.loc[cells, "albedo"] * (1 - cover)
    return d


def window(df, cells, margin=10):
    r, c = df.loc[cells, "row"], df.loc[cells, "col"]
    return np.where((df.row >= r.min() - margin) & (df.row <= r.max() + margin)
                    & (df.col >= c.min() - margin) & (df.col <= c.max() + margin))[0]


def liability(model, df, d, idx=None):
    dl = model.simulate(d, idx)
    tot = np.maximum(dl["lst_day"], 0) + 0.5 * np.maximum(dl["lst_night"], 0)
    return exposure(df, tot), dl


def trees_on(df, cells):
    return float((df.loc[cells, "ndvi"].clip(0, 0.8) / 0.7 * TREES_PER_CELL).sum())


def cooling_debt(trees_removed, saplings, years=25, survival=0.75, mature_yrs=18):
    """Canopy-service deficit (m²-years). Sapling canopy grows logistically to maturity."""
    t = np.arange(years + 1)
    grow = 1 / (1 + np.exp(-(t - mature_yrs / 2) / (mature_yrs / 8)))
    grow = (grow - grow[0]) / (1 - grow[0])
    lost = trees_removed * CANOPY_M2_PER_TREE
    regrown = np.minimum(saplings * survival * CANOPY_M2_PER_TREE * grow, lost)
    return pd.DataFrame({"year": t, "Lost mature canopy": lost, "Replacement canopy": regrown}), float((lost - regrown).sum())


def mitigate(model, df, cells, spec, costs=COSTS, target_frac=0.25):
    """Least-cost package (retain trees, better roof, permeable parking, planting) meeting the target."""
    idx = window(df, cells)
    L0, _ = liability(model, df, develop(df, cells, **spec), idx)
    n_trees = trees_on(df, cells) * spec["tree_loss"]
    roof_area = spec["cover"] * CELL_M2 * len(cells)
    open_area = (1 - spec["cover"]) * CELL_M2 * len(cells)
    roofs = [r for r in ROOFS if ROOFS[r] >= ROOFS[spec["roof"]]]
    best = None
    for retain, roof, perm, plant in product([0, .2, .4, .6, .8], roofs, [False, True], [0, 1]):
        L, _ = liability(model, df, develop(df, cells, **{**spec, "roof": roof}, retain=retain,
                                            permeable=perm, plant=plant), idx)
        cost = (retain * n_trees * costs["retain_tree"]
                + (roof_area * costs["cool_roof_m2"] if roof != spec["roof"] else 0)
                + (open_area * spec["paved_open"] * 0.6 * costs["permeable_m2"] if perm else 0)
                + (open_area / 25 * costs["tree"] * 2.5 if plant else 0))
        ok = L <= target_frac * L0
        key = (not ok, cost if ok else L)
        if best is None or key < best[0]:
            best = (key, {"retain": retain, "roof": roof, "permeable": perm, "plant": bool(plant),
                          "cost": cost, "liability": L, "feasible": ok, "trees_saved": retain * n_trees,
                          "saplings": open_area / 25 if plant else 0})
    return L0, best[1]
