"""Heat model: learns LST from land-cover drivers; simulate() re-predicts after changes."""
import numpy as np, pandas as pd
from scipy.ndimage import uniform_filter
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import GroupKFold
from .data import N, FEATURES

NEIGH = ["ndvi", "impervious", "building_cover"]  # neighbourhood context -> spillover
GROUPS = {  # driver groups and their "cool reference" values
    "Paved / impervious surfaces": {"impervious": 0.25},
    "Missing tree canopy": {"ndvi": 0.6},
    "Heat-absorbing roofs": {"albedo": 0.35},
    "Dense building mass": {"building_cover": 0.3},
}


ML_FEATURES = [f for f in FEATURES if f != "albedo"]
# Cool-roof (reflectivity) effect, in °C of surface cooling per +0.1 cell-mean albedo, set per area:
# a published prior combined with this area's own satellite evidence (precision-weighted average).
#  - prior 0.6 ± 0.3: Krayenhoff et al. (up to 0.6 per 0.1), Kolkata urban model (~0.8 per 0.1 mean surface),
#    Los Angeles Landsat (~2 per 0.1 on built surfaces only, so an upper bound for whole 30 m cells).
#  - local: slope of the heat model's out-of-fold error on albedo across roof-dominated cells (the model never sees
#    albedo), with a block bootstrap for its uncertainty. Albedo alone is confounded (bare soil), so it is not trusted alone.
ROOF_PRIOR, ROOF_PRIOR_SD, ROOF_RANGE = 0.6, 0.3, (0.2, 1.2)
NIGHT_SHARE = 0.2          # night effect as a share of day (reflectivity acts on daytime sunlight)
MODEL_VERSION = 2
# Built shade (sails/canopies): shaded ground is ~10-15 °C cooler at the surface by day; per unit cell fraction.
K_SHADE = {"lst_day": 12.0, "lst_night": 0.5}
# Operational (anthropogenic) heat: °C of surface warming per W/m² of cell-mean heat release (estimated prior).
K_AH = {"lst_day": 0.015, "lst_night": 0.03}
AH_COL = {"lst_day": "ah_day", "lst_night": "ah_night"}
# Monotonic physics constraints: +1 hotter with more, -1 cooler with more, 0 free
MONO = {"ndvi": -1, "impervious": 1, "water_dist": 1, "ndvi_150m": -1, "impervious_150m": 1,
        "building_cover": 1, "building_cover_150m": 1, "canyon": 1}   # more building mass never cools (tested: tests/accuracy_test.py)


def features(df):
    X = df[ML_FEATURES].copy()
    for c in NEIGH:
        X[c + "_150m"] = np.round(uniform_filter(df[c].values.reshape(N, N), 5, mode="nearest").ravel(), 6)
    X["canyon"] = df.building_cover * df.height
    return X


class HeatModel:
    def __init__(self, df):
        self.df = df
        X = features(df)
        blocks = (df.row // 8) * 100 + df.col // 8  # 240 m spatial blocks for honest CV
        self.models, self.cv = {}, {}
        for t in ["lst_day", "lst_night"]:
            y = df[t].values
            err = np.zeros(len(df))
            mk = lambda: HistGradientBoostingRegressor(max_iter=300, learning_rate=0.06,
                                                       monotonic_cst=[MONO.get(c, 0) for c in X.columns])
            for tr, te in GroupKFold(5).split(X, y, blocks):
                m = mk().fit(X.iloc[tr], y[tr])
                err[te] = m.predict(X.iloc[te]) - y[te]
            self.cv[t] = {"mae": np.abs(err).mean(), "r2": 1 - (err ** 2).sum() / ((y - y.mean()) ** 2).sum()}
            self.models[t] = mk().fit(X, y)
            if t == "lst_day": self.roof = roof_effect(df, -err, blocks.values)
        self.base = {t: self.predict(df, t) for t in self.models}

    @classmethod
    def cached(cls, df, path):
        """Load a trained model from disk if the training data are unchanged, else train and save."""
        import pickle, sklearn
        from pathlib import Path
        cols = ML_FEATURES + ["albedo", "lst_day", "lst_night", "water"]
        key = (int(pd.util.hash_pandas_object(df[cols], index=False).sum()), sklearn.__version__, tuple(sorted(MONO.items())), MODEL_VERSION)
        path = Path(path)
        if path.exists():
            try:
                blob = pickle.loads(path.read_bytes())
                if blob["key"] == key:
                    m = cls.__new__(cls)
                    m.df, m.models, m.cv, m.base, m.roof = df, blob["models"], blob["cv"], blob["base"], blob["roof"]
                    return m
            except Exception:
                pass
        m = cls(df)
        try:
            path.write_bytes(pickle.dumps({"key": key, "models": m.models, "cv": m.cv, "base": m.base, "roof": m.roof}))
        except Exception:
            pass
        return m

    def predict(self, df, t="lst_day", idx=None):
        X = features(df)
        k = self.roof["k"] * 10 * (1 if t == "lst_day" else NIGHT_SHARE)   # °C per +1.0 albedo
        phys = -k * (df.albedo.values - self.df.albedo.values)
        if "shade" in df:
            phys = phys - K_SHADE[t] * (df.shade.values - self.df.shade.values)
        if AH_COL[t] in df:
            phys = phys + K_AH[t] * (df[AH_COL[t]].values - self.df[AH_COL[t]].values)
        if idx is None:
            return np.where(df.water, df[t], self.models[t].predict(X) + phys)
        out = self.base[t].copy()
        if not len(idx): return out
        out[idx] = np.where(df.water.values[idx], df[t].values[idx], self.models[t].predict(X.iloc[idx]) + phys[idx])
        return out

    def simulate(self, new_df, idx=None):
        """Per-cell delta LST (day, night) vs baseline; idx limits prediction to a window."""
        return {t: self.predict(new_df, t, idx) - self.base[t] for t in self.models}

    def drivers(self, idx, t="lst_day"):
        """How much cooler would cell idx be if each driver were at its cool reference."""
        out = {}
        for g, ref in GROUPS.items():
            d = self.df.copy()
            for c, v in ref.items():
                cur = d.at[idx, c]
                if c == "albedo":  # only roofs can be made reflective
                    d.at[idx, c] = cur + 0.45 * d.at[idx, "building_cover"]
                else:
                    d.at[idx, c] = max(cur, v) if c == "ndvi" else min(cur, v)
            out[g] = max(0.0, -(self.predict(d, t, np.array([idx]))[idx] - self.base[t][idx]))
        return out


def roof_effect(df, resid, blocks, n_boot=200):
    """°C of day surface cooling per +0.1 albedo for this area: local evidence pulled toward the published prior."""
    roof = (~df.water.values) & (df.building_cover.values >= 0.4)
    out = {"prior": ROOF_PRIOR, "local": None, "local_sd": None, "cells": int(roof.sum())}
    k = ROOF_PRIOR
    if roof.sum() >= 50:
        a, r, b = df.albedo.values[roof], resid[roof], blocks[roof]
        if a.std() > 0.005:
            local = -np.polyfit(a, r, 1)[0] / 10
            groups = [np.where(b == u)[0] for u in np.unique(b)]
            rng, boots = np.random.default_rng(0), []
            for _ in range(n_boot):
                idx = np.concatenate([groups[j] for j in rng.integers(0, len(groups), len(groups))])
                if a[idx].std() > 0.005: boots.append(-np.polyfit(a[idx], r[idx], 1)[0] / 10)
            sd = max(float(np.std(boots)), 0.05)
            w0, w1 = 1 / ROOF_PRIOR_SD ** 2, 1 / sd ** 2
            k = (w0 * ROOF_PRIOR + w1 * local) / (w0 + w1)
            out.update(local=round(float(local), 2), local_sd=round(sd, 2))
    out["k"] = round(float(np.clip(k, *ROOF_RANGE)), 2)
    return out


def exposure(df, dlst):
    """Heat exposure change in person-°C, vulnerable sites weighted x3."""
    w = df["pop"].values * np.where(df.site != "", 3.0, 1.0) + np.where(df.site != "", 200, 0)
    return float((dlst * w).sum())
