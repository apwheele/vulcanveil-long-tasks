"""Run the two demonstration worlds and save the numbers the paper reports.

Run with ``uv run python scripts/01_demo.py``. Writes to ``results/``:

- ``{world}_fits.csv``      fitted parameters and information criteria by model
- ``{world}_truth.json``    the generative values and the counted counterfactual
- ``{world}_per_arrest.csv`` counted and formula-based crimes prevented per arrest
- ``{world}_series.csv``    modelled daily crime, with and without the arrests
- ``{world}_counts.csv``    observed and counterfactual crimes by month

and saves the figures into ``paper_files/figure-commonmark/``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arresthawkes import plots, process as pr, sim, sweep  # noqa: E402

OUT = ROOT / "results"


def run_one(key: str) -> dict:
    cfg = sim.SCENARIOS[key]
    out = sim.simulate(cfg)
    obs, truth = out["observed"], out["truth"]
    d = pr.Design.from_events(obs, cfg.nr, cfg.nc, cfg.days)

    fits = sweep.fit_all(d, models=("null", "plain", "trunc"))
    lr = pr.likelihood_ratio(fits["plain"], fits["trunc"])
    best = fits["trunc"]
    p = best.params

    # Fitted parameters, information criteria, and the test of the arrest term.
    rows = []
    for name, f in fits.items():
        rows.append({
            "model": pr.MODEL_LABEL[name], "key": name, "params": f.n_params,
            "mu": f.params.mu, "k": f.params.k, "beta": f.params.beta,
            "sigma": f.params.sigma, "loglik": f.loglik, "aic": f.aic, "bic": f.bic,
            "converged": f.converged, "seconds": f.seconds,
            "chi2_vs_plain": lr["chi2"] if name == "trunc" else np.nan,
            "p_vs_plain": lr["p_value"] if name == "trunc" else np.nan,
        })
    pd.DataFrame(rows).to_csv(OUT / f"{key}_fits.csv", index=False)

    # Counted truth, the parameters behind it, and the model-based estimate.
    est = pr.prevented_total(d, p)

    # The same closed form at the generative parameters. This separates two
    # things the fitted version confounds: whether the formula is right, and
    # whether k was estimated well enough to feed it.
    oracle = pr.prevented_total(d, cfg.params)

    truth_out = {
        "world": key,
        "nr": cfg.nr, "nc": cfg.nc, "cells": cfg.cells, "days": cfg.days,
        "cell_ft": 1000.0,
        "gen_mu": cfg.params.mu, "gen_k": cfg.params.k, "gen_beta": cfg.params.beta,
        "gen_sigma": cfg.params.sigma, "gen_p_clear": cfg.p_clear,
        "gen_lag_shape": cfg.lag_shape, "gen_lag_scale": cfg.lag_scale,
        **{k: v for k, v in truth.items()},
        "est_per_arrest_chain": est["total"] / max(truth["n_arrests"], 1),
        "est_prevented_chain": est["chain"],
        "est_prevented_open": est["chain_open"],
        "ratio_formula_counted": est["total"] / max(truth["prevented"], 1),
        "est_prevented_oracle": oracle["chain"],
        "est_per_arrest_oracle": oracle["chain"] / max(truth["n_arrests"], 1),
        "ratio_oracle_counted": oracle["chain"] / max(truth["prevented"], 1),
        "lr_chi2": lr["chi2"], "lr_df": lr["df"], "lr_p": lr["p_value"],
        "aic_null": fits["null"].aic, "aic_plain": fits["plain"].aic,
        "aic_trunc": fits["trunc"].aic,
    }
    (OUT / f"{key}_truth.json").write_text(json.dumps(truth_out, indent=2))

    # Per-arrest comparison: what each arrest was counted to have prevented, and
    # what the formula says it was worth.
    per = out["per_arrest"].copy()
    per["formula"] = pr.prevented_per_arrest(p.k, p.beta, per["lag"].to_numpy())
    per.to_csv(OUT / f"{key}_per_arrest.csv", index=False)

    # Modelled daily crime with and without the arrests.
    grid, with_arr, without = pr.intensity_grid(d, p, "trunc", step=1.0)
    pd.DataFrame({"day": grid, "with_arrests": with_arr, "without": without}
                 ).to_csv(OUT / f"{key}_series.csv", index=False)

    # Monthly counts: observed, and the counterfactual the tree says would have
    # happened with no arrest at all.
    tree = out["tree"]
    in_win = (tree["t"] >= 0.0) & (tree["t"] <= cfg.days)
    month = np.floor(tree.loc[in_win, "t"] / (365.25 / 12)).astype(int)
    counts = pd.DataFrame({
        "month": month.to_numpy(),
        "observed": tree.loc[in_win, "exists"].to_numpy().astype(int),
        "counterfactual": 1,
    }).groupby("month").sum().reset_index()
    counts.to_csv(OUT / f"{key}_counts.csv", index=False)

    # Figures.
    plots.figure_series(key, grid, with_arr, without)
    plots.figure_map(key, obs, cfg.nr, cfg.nc)
    plots.figure_prevented_by_lag(key, per["lag"].to_numpy(), per["prevented"].to_numpy(),
                                  p.k, p.beta)
    return truth_out


def main() -> int:
    OUT.mkdir(exist_ok=True)
    summary = {}
    for key in ("shooting", "vehicle"):
        summary[key] = run_one(key)
        t = summary[key]
        print(f"{key}: {t['n_crimes']:,} crimes, {t['n_arrests']:,} arrests, "
              f"counted {t['prevented']:,} prevented, formula {t['est_prevented_chain']:,.0f}, "
              f"LR chi2 {t['lr_chi2']:.1f} (p {t['lr_p']:.4f}), "
              f"AIC null {t['aic_null']:,.0f} / plain {t['aic_plain']:,.0f} / "
              f"trunc {t['aic_trunc']:,.0f}")
    (OUT / "demo.json").write_text(json.dumps(summary, indent=2))
    print("wrote", OUT / "demo.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
