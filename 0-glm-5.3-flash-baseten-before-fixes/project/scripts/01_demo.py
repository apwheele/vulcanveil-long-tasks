"""Simulation demonstration for arrest-dampened self-exciting point processes.

Three synthetic worlds on a 16 by 16 grid of cells over 365 days:

- ``shootings``: strong self-excitation (retaliatory violence) with a high
  clearance rate and fast arrests; arrests sharply dampen later crimes.
- ``theft``: vehicle-related theft with moderate excitation and a low
  clearance rate with slow arrests, so dampening is present but weaker.
- ``null``: the same excitation as ``shootings`` but arrests are recorded
  without any causal dampening, to check the arrest term does not fire
  spuriously.

For each world the model is fit by maximum likelihood on the first 275 days,
twice (with and without the arrest term), and compared by a likelihood ratio
test of the two arrest parameters, AIC, and one-step-ahead Poisson deviance
on the held-out last 90 days. Twin simulations with the same seeds but no
dampening estimate the crimes arrests prevent in total. A post-event
relative-intensity profile contrasts how risk evolves after a crime versus
after an arrest.

Outputs: results/demo_fits.csv, results/demo_twins.csv, results/demo_series.csv,
results/demo_profile.csv.
"""

from __future__ import annotations

import dataclasses
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import chi2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arrestsepp import model as M

R = Path("results")
R.mkdir(exist_ok=True)

WORLDS = {
    "shootings": dict(kappa=0.6, tau=7.0, theta=6.0, tau_a=15.0, p_arrest=0.5, delay_mean=3.0),
    "theft": dict(kappa=0.5, tau=4.0, theta=4.0, tau_a=10.0, p_arrest=0.15, delay_mean=10.0),
    "null": dict(kappa=0.6, tau=7.0, theta=0.0, tau_a=15.0, p_arrest=0.5, delay_mean=3.0),
}
BASE = dict(mu=0.02, sigma=1.5)
NSIDE, T, HOLD, N_TWINS = 16, 365, 90, 20


def deviance(lam: np.ndarray, n: np.ndarray) -> float:
    with np.errstate(divide="ignore", invalid="ignore"):
        t1 = np.where(n > 0, n * (np.log(np.maximum(n, 1e-300)) - np.log(lam)), 0.0)
    return float(np.sum(t1 + lam - n))


def profile(ev: np.ndarray, ar: np.ndarray, p: M.Params, L: int = 30) -> np.ndarray:
    """Mean relative intensity in the event's own cell for lags 1..L after
    crimes and after arrests, relative to the fitted model's mean intensity,
    under the fitted (counterfactual for arrests off) intensity."""
    lam = M.intensity(ev, ar, p, NSIDE, T)
    base = lam.mean()
    out = np.zeros((2, L))
    for k, arr in enumerate((ev, ar)):
        cells = arr[:, 1].astype(int)
        days = arr[:, 0].astype(int)
        for lag in range(1, L + 1):
            d = days - lag
            keep = d >= 0
            out[k, lag - 1] = lam[cells[keep], d[keep]].mean() / base
    return out


def main():
    fit_rows, twin_rows, series_rows, prof_rows = [], [], [], []
    for seed, (name, w) in enumerate(WORLDS.items(), start=1):
        p = M.Params(**BASE, **w)
        rng = np.random.default_rng(1000 + seed)
        t0 = time.perf_counter()
        ev, ar = M.simulate(rng, p, NSIDE, T)
        sim_s = time.perf_counter() - t0
        split = T - HOLD
        ev_in, ar_in = ev[ev[:, 0] < split], ar[ar[:, 0] < split]
        start = M.Params(mu=0.02, kappa=0.3, tau=5.0, sigma=p.sigma, theta=4.0, tau_a=15.0)
        fits = {}
        for label, wa in [("with arrests", True), ("no arrests", False)]:
            t0 = time.perf_counter()
            f = M.fit(ev_in, ar_in, NSIDE, split, start=start, with_arrests=wa)
            f["seconds"] = time.perf_counter() - t0
            # One-step-ahead deviance on the holdout: lam(t) uses only events before t.
            lam = M.intensity(ev, ar, f["params"], NSIDE, T)
            n = M.bin_counts(ev, NSIDE * NSIDE, T)
            f["dev_day"] = deviance(lam[:, split:], n[:, split:]) / HOLD
            fits[label] = f
            fit_rows.append({"world": name, "fit": label, "mu": f["params"].mu,
                             "kappa": f["params"].kappa, "tau": f["params"].tau,
                             "theta": f["params"].theta, "tau_a": f["params"].tau_a,
                             "loglik": f["loglik"], "aic": f["aic"], "n_par": f["n_par"],
                             "dev_day": f["dev_day"], "converged": f["converged"],
                             "seconds": f["seconds"],
                             "prevented_per_arrest": f.get("prevented_per_arrest", np.nan)})
        # Likelihood ratio test of theta = 0 and tau_a = 0 (two extra parameters).
        lr = 2 * (fits["with arrests"]["loglik"] - fits["no arrests"]["loglik"])
        lr_p = float(chi2.sf(max(lr, 0.0), 2))
        for row in fit_rows:
            if row["world"] == name:
                row["lr"] = lr
                row["lr_p"] = lr_p
        # Truth: expected prevented per arrest under the true parameters.
        true_prev = M.prevented_per_arrest(ev, ar, p, NSIDE, T)
        fit_rows.append({"world": name, "fit": "truth", "mu": p.mu, "kappa": p.kappa, "tau": p.tau,
                         "theta": p.theta, "tau_a": p.tau_a, "loglik": np.nan, "aic": np.nan,
                         "n_par": np.nan, "dev_day": np.nan, "converged": True, "seconds": np.nan,
                         "lr": lr, "lr_p": lr_p, "prevented_per_arrest": true_prev})
        # Twin worlds: same seeds, dampening switched off, to count crimes prevented.
        for k in range(N_TWINS):
            rng_a = np.random.default_rng(2000 + 100 * seed + k)
            ev_a, _ = M.simulate(rng_a, p, NSIDE, T)
            p0 = dataclasses.replace(p, theta=0.0)
            rng_b = np.random.default_rng(2000 + 100 * seed + k)
            ev_b, _ = M.simulate(rng_b, p0, NSIDE, T)
            twin_rows.append({"world": name, "seed": k, "n_with": len(ev_a), "n_without": len(ev_b),
                              "prevented": len(ev_b) - len(ev_a)})
        n_ev, n_ar = len(ev), len(ar)
        print(f"{name}: {sim_s:.2f}s sim, {n_ev} crimes, {n_ar} arrests ({n_ar / n_ev:.0%}), "
              f"LR {lr:.1f} (p {lr_p:.3f}), dAIC {fits['with arrests']['aic'] - fits['no arrests']['aic']:+.1f}, "
              f"dev/day {fits['with arrests']['dev_day']:.3f} vs {fits['no arrests']['dev_day']:.3f}, "
              f"prevented/arrest {fits['with arrests'].get('prevented_per_arrest', np.nan):.3f} "
              f"(truth {true_prev:.3f})", flush=True)
        # Post-event relative intensity profile under the fitted with-arrests model.
        prof = profile(ev, ar, fits["with arrests"]["params"])
        for lag in range(1, prof.shape[1] + 1):
            prof_rows.append({"world": name, "lag": lag, "after_crime": prof[0, lag - 1],
                              "after_arrest": prof[1, lag - 1]})
        # Daily series for the figures.
        n = M.bin_counts(ev, NSIDE * NSIDE, T).sum(axis=0)
        a = M.bin_counts(ar, NSIDE * NSIDE, T).sum(axis=0)
        for d in range(T):
            series_rows.append({"world": name, "day": d, "crimes": n[d], "arrests": a[d]})
    pd.DataFrame(fit_rows).to_csv(R / "demo_fits.csv", index=False)
    pd.DataFrame(twin_rows).to_csv(R / "demo_twins.csv", index=False)
    pd.DataFrame(series_rows).to_csv(R / "demo_series.csv", index=False)
    pd.DataFrame(prof_rows).to_csv(R / "demo_profile.csv", index=False)
    twins = pd.DataFrame(twin_rows).groupby("world")["prevented"].agg(["mean", "std", "count"])
    print("\nTwin-world crimes prevented (total over 365 days):")
    print(twins.round(2).to_string())


if __name__ == "__main__":
    main()