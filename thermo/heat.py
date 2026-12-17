"""Engine 1 extras: day–night thermal metrics and plain-language explanations."""
import numpy as np
from scipy.ndimage import uniform_filter
from .data import N

NIGHT_HOURS = 10  # sunset-to-sunrise hours used for cumulative night exposure


def daynight(df, hm):
    """Four day–night quantities per cell (see solution §1)."""
    land = ~df.water.values
    day, night = hm.base["lst_day"], hm.base["lst_night"]
    ref_d = np.percentile(day[land], 10)      # green / cool reference surfaces of this area
    ref_n = np.percentile(night[land], 10)
    acc = np.maximum(0, day - ref_d)                                  # daytime heat accumulation (°C)
    ret_c = np.maximum(0, night - ref_n)                              # night excess (°C)
    retention = np.clip(ret_c / np.maximum(acc, max(np.median(acc[land]), 1.0)), 0, 1.0)         # share of day excess still present at night
    cooling = day - night                                             # overnight cooling (°C)
    recovery = cooling / max(np.median(cooling[land]), 0.1)           # 1 = area-typical recovery, <1 = slow
    exposure = ret_c * NIGHT_HOURS * df["pop"].values                 # person-°C-hours above reference
    return {"accumulation": acc, "retention": retention, "recovery": recovery, "night_exposure": exposure,
            "ref_day": float(ref_d), "ref_night": float(ref_n)}


def explain(df, hm, i, drivers, options, catalog, dn):
    """Three questions per recommendation: why vulnerable, what drives it, why this intervention."""
    r = df.loc[i]
    day = hm.base["lst_day"]; land = ~df.water.values
    pct = int(round((day[land] < day[i]).mean() * 100))
    near = uniform_filter((df.site.values != "").astype(float).reshape(N, N), 7, mode="constant").ravel()[i] > 0
    why = [f"Hotter than {pct}% of this neighbourhood by day ({day[i]:.1f} °C)."]
    if dn["retention"][i] > 0.6:
        why.append(f"Retains {dn['retention'][i]:.0%} of its daytime excess heat after sunset, so overnight recovery is slow.")
    if r["pop"] > max(np.percentile(df["pop"][land], 75), 10):   # farmland: almost any resident beats the 75th percentile
        why.append(f"Densely populated: ~{r['pop']:.0f} residents in this 30 m block.")
    if r.site or near:
        why.append(f"A sensitive site is in this block ({r.site}): vulnerable occupants." if r.site else
                   "A school, hospital or clinic is within ~100 m of this block: vulnerable occupants.")
    top = sorted(drivers.items(), key=lambda kv: -kv[1])
    factors = [f"{k}: removing it could lower surface temperature by up to {v:.1f} °C" for k, v in top if v >= 0.1]
    choice = None
    if options:
        o = options[0]; c = catalog[o["key"]]
        effect = f"≈{o['dT']:+.2f} °C on this block" if o["dT"] <= -0.05 else "mostly by cooling neighbouring blocks"
        choice = (f"{c['name']} ranks first here: it fits {o['units']} {c['unit']} in this block and gives the most "
                  f"heat-exposure reduction per rupee ({effect}, ₹{o['cost']/1e5:.1f} lakh).")
    return {"why_vulnerable": why, "top_factors": factors or ["No single on-site factor dominates; heat is mostly from surroundings."],
            "why_intervention": choice}
