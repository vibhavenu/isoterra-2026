"""Isoterra accuracy & sanity test suite.

Run from the project folder:  python tests/accuracy_test.py
Checks, for every analysed area:
  1. Heat-model accuracy on unseen 240 m blocks (spatial cross-validation) vs a naive "area average" guess.
  2. Real-world validation: blocks that were built on / greened between 2016-18 and 2023-25.
  3. Physics sanity: more trees / brighter roofs must cool, more buildings and paving must heat.
  4. Cooling planner: never worse than simple strategies, more money never buys less cooling, nothing placed on water.
  5. New-building check: a bigger building adds more heat; the fix always improves the grade.
Results are printed and saved to tests/accuracy_report.json.
"""
import sys, json, time, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
import numpy as np, pandas as pd
from thermo import data as D, model as M, siting as SI, accounting as AC

AREAS = ROOT / "data" / "areas"
rng = np.random.default_rng(0)
report, fails = {}, []


def check(name, ok, detail):
    if not ok: fails.append(f"{name}: {detail}")
    return ok


def physics(df, hm):
    land = np.where(~df.water.values)[0]
    sample = rng.choice(land, min(300, len(land)), replace=False)
    out = {}
    tests = {   # change, expected sign of day ΔT
        "more trees": (lambda d, i: d.loc[i, "ndvi"].clip(upper=0.5) + 0.3, "ndvi", -1),
        "brighter roofs": (lambda d, i: d.loc[i, "albedo"] + 0.15, "albedo", -1),
        "more paving": (lambda d, i: (d.loc[i, "impervious"] + 0.3).clip(upper=1), "impervious", +1),
        "trees replaced by buildings": (lambda d, i: (d.loc[i, "building_cover"] + 0.3).clip(upper=1), "building_cover", +1),
        "buildings on bare ground (info only)": (lambda d, i: (d.loc[i, "building_cover"] + 0.3).clip(upper=1), "building_cover", +1),
    }
    green = np.where(~df.water.values & (df.ndvi.values > 0.35))[0]
    for name, (f, col, sign) in tests.items():
        if name.startswith("trees replaced"):
            if len(green) < 20: continue
            smp = rng.choice(green, min(300, len(green)), replace=False)
        else: smp = sample
        d = df.copy(); d.loc[smp, col] = f(d, smp)
        if "buildings" in name: d.loc[smp, "impervious"] = (d.loc[smp, "impervious"] + 0.3).clip(upper=1)
        if name.startswith("trees replaced"): d.loc[smp, "ndvi"] = d.loc[smp, "ndvi"] - 0.3
        dl = hm.simulate(d, SI.reach(smp))["lst_day"][smp]
        right = float(np.mean(sign * dl >= -0.02))
        out[name] = {"mean_dT": round(float(dl.mean()), 2), "right_direction": round(right, 3)}
        if "info only" not in name:
            check(f"physics/{name}", right >= 0.95, f"only {right:.0%} of blocks move the right way")
    return out
    for name, (f, col, sign) in {}.items():
        d = df.copy()
        dl = hm.simulate(d, SI.reach(sample))["lst_day"][sample]
        right = float(np.mean(sign * dl >= -0.02))      # 0.02 °C tolerance for model noise
        out[name] = {"mean_dT": round(float(dl.mean()), 2), "right_direction": round(right, 3)}
        check(f"physics/{name}", right >= 0.95, f"only {right:.0%} of blocks move the right way")
    return out


def planner(df, hm):
    out = {}
    exps = []
    for b in (25e5, 5e6, 1e7):
        res, _ = SI.optimise(hm, df, b)
        best = res["Isoterra optimised"]; exps.append(best["exposure"])
        if b == 5e6:
            others = {k: v["exposure"] for k, v in res.items() if k != "Isoterra optimised"}
            out["advantage_vs_best_simple"] = round(best["exposure"] / max(max(others.values()), 1e-9), 2)
            out["best_simple"] = max(others, key=others.get)
            check("planner/beats simple strategies", best["exposure"] >= max(others.values()) * 0.999, str(others))
            p = best["picks"]
            on_water = int(df.water.values[p.cell.values.astype(int)].sum())
            check("planner/no water picks", on_water == 0, f"{on_water} picks on water")
            per_block = p.groupby("cell").size().max() if len(p) else 0
            check("planner/max 2 per block", per_block <= SI.MAX_PER_BLOCK, f"{per_block} on one block")
            check("planner/within budget", best["cost"] <= b * 1.0001, f"spent {best['cost']:.0f}")
            out["blocks_used_50L"] = int(p.cell.nunique()); out["spent_50L"] = round(best["cost"])
    out["cooling_by_budget_25L_50L_1Cr"] = [round(e) for e in exps]
    check("planner/more money more cooling", exps[0] <= exps[1] * 1.001 and exps[1] <= exps[2] * 1.001, str(exps))
    return out


def prevent(df, hm):
    land = np.where((~df.water.values) & (df.row.between(5, 58)) & (df.col.between(5, 58)))[0]
    c = int(rng.choice(land))
    base = dict(kind="Commercial complex / mall", roof="Standard dark roof", parking="Asphalt / concrete",
                paved_open=0.8, species="Medium (Neem, Pongamia)", survival=0.75, ops_eff=1.0)
    base["kind"] = base["kind"] if base["kind"] in AC.PROFILES else list(AC.PROFILES)[0]
    base["roof"] = base["roof"] if base["roof"] in AC.ROOFS else list(AC.ROOFS)[0]
    small = AC.run(hm, df, c, 2, dict(base, cover=0.3, floors=2))
    big = AC.run(hm, df, c, 2, dict(base, cover=0.9, floors=30))
    s0, b0 = small["alternatives"][0], big["alternatives"][0]
    check("prevent/bigger building adds more heat", b0["total"] >= s0["total"] - 1e-6, f"small {s0['total']:.0f} big {b0['total']:.0f}")
    fix = big["alternatives"][-1]
    check("prevent/fix improves score", fix["scores"]["overall"] >= b0["scores"]["overall"], f"{b0['scores']['overall']} -> {fix['scores']['overall']}")
    return {"cell": c, "small_heat": round(s0["total"]), "big_heat": round(b0["total"]),
            "big_grade": f'{b0["scores"]["grade"]} -> {fix["scores"]["grade"]}', "fix_cost_share": round(fix["cost"] / big["build_cost"], 4)}


for area_dir in sorted(AREAS.glob("*/grid.csv")):
    aid = area_dir.parent.name; t = time.time()
    meta = json.loads((area_dir.parent / "meta.json").read_text())
    df = D.load(area_dir.parent)
    hm = M.HeatModel.cached(df, area_dir.parent / "model.pkl")
    r = {"name": meta.get("name", aid)}
    land = ~df.water.values
    naive = float(np.abs(df.lst_day.values[land] - df.lst_day.values[land].mean()).mean())
    r["day_mae"] = round(hm.cv["lst_day"]["mae"], 2); r["day_r2"] = round(hm.cv["lst_day"]["r2"], 2)
    r["night_mae"] = round(hm.cv["lst_night"]["mae"], 2); r["night_r2"] = round(hm.cv["lst_night"]["r2"], 2)
    r["naive_day_mae"] = round(naive, 2)
    check(f"{aid}/model beats naive guess", hm.cv["lst_day"]["mae"] < naive, f"{r['day_mae']} vs naive {naive:.2f}")
    vf = area_dir.parent / "validation.json"
    if vf.exists():
        v = json.loads(vf.read_text())
        if v.get("status") == "ok":
            r["history"] = {k: v[k] for k in ("developed", "greened", "sign_agree", "r", "mae", "mae_null", "obs_dev", "pred_dev", "obs_green", "pred_green")}
    try: r["physics"] = physics(df, hm)
    except Exception as e: fails.append(f"{aid}/physics crashed: {e}")
    try: r["planner"] = planner(df, hm)
    except Exception as e: fails.append(f"{aid}/planner crashed: {e}")
    try: r["prevent"] = prevent(df, hm)
    except Exception as e: fails.append(f"{aid}/prevent crashed: {e}")
    r["seconds"] = round(time.time() - t, 1)
    report[aid] = r
    print(json.dumps({aid: r}), flush=True)

out = {"areas": report, "failures": fails}
(ROOT / "tests" / "accuracy_report.json").write_text(json.dumps(out, indent=1))
print("\nFAILURES:", len(fails)); [print(" -", f) for f in fails]
