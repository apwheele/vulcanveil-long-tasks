"""Fit the arrest-dampened Hawkes model to the demo scenarios.

For each scenario the script fits two models on the same events:

- *proposed*: the full model, with the arrest dampening (``kappa``) and the
  arrest hazard (``delta``, profiled out) estimated from the arrest dates.
- *naive*: the ordinary self-exciting process (``kappa`` fixed at zero, no
  arrest likelihood), the fit Mohler et al. (2011) would give without the
  arrest term.

It writes ``results/demo_fits.csv`` with the estimates and standard errors,
and ``results/demo_prevented.csv`` with the expected cumulative crimes the
observed arrests prevented over the year. The counterfactual is first-order:
it counts triggered crimes the arrests removed directly, not crimes those
would have triggered in turn.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arrest_hawkes import Events, fit, naive_fit, prevented_cumulative  # noqa: E402

R = Path(__file__).resolve().parents[1] / "results"
START = pd.Timestamp("2025-01-01")
HORIZONS = (30.0, 90.0, 180.0, 365.0)


def load(name):
    df = pd.read_csv(R / f"{name}_incidents.csv", parse_dates=["date", "arrest_date"])
    t = (df["date"] - START).dt.total_seconds().to_numpy() / 86_400.0
    cell = df["cell"].to_numpy()
    a = df["arrest_date"]
    ar = (a - START).dt.total_seconds().to_numpy() / 86_400.0
    arrest = np.where(a.isna(), np.inf, ar)
    o = np.argsort(t)
    return Events(t[o], cell[o], arrest[o])


def main():
    truth_tab = pd.read_csv(R / "demo_truth.csv").set_index("scenario")
    fit_rows, cf_rows = [], []
    for scen in truth_tab.index:
        truth = truth_tab.loc[scen].to_dict()
        ev = load(scen)
        T = 365.0
        cent = np.column_stack(np.divmod(np.arange(100), 10)).astype(float)

        res = fit(ev, T, cent)
        res_n = naive_fit(ev, T, cent)
        for r, naive in ((res, False), (res_n, True)):
            fit_rows.append({
                "scenario": scen, "model": "naive" if naive else "proposed",
                "alpha": r.params.alpha, "beta": r.params.beta,
                "kappa": r.params.kappa, "delta": r.delta, "R": r.r(),
                "loglik": r.ll,
                "alpha_se": np.nan if naive else r.se.get("alpha", np.nan),
                "beta_se": np.nan if naive else r.se.get("beta", np.nan),
                "kappa_se": np.nan if naive else r.se.get("kappa", np.nan),
                "alpha_truth": truth["truth_alpha"], "beta_truth": truth["truth_beta"],
                "kappa_truth": truth["truth_kappa"], "delta_truth": truth["truth_delta"],
                "R_truth": truth["R_arrest"],
            })
        prev = prevented_cumulative(ev, res.params, np.array(HORIZONS))
        for h, v in zip(HORIZONS, prev):
            cf_rows.append({"scenario": scen, "horizon_days": h,
                            "expected_prevented": v})
        print(f"{scen}: proposed alpha={res.params.alpha:.2f} "
              f"kappa={res.params.kappa:.2f} delta={res.delta:.3f} "
              f"R={res.r():.2f} | naive alpha={res_n.params.alpha:.2f} "
              f"R={res_n.r():.2f}", flush=True)
    pd.DataFrame(fit_rows).to_csv(R / "demo_fits.csv", index=False)
    pd.DataFrame(cf_rows).to_csv(R / "demo_prevented.csv", index=False)


if __name__ == "__main__":
    main()