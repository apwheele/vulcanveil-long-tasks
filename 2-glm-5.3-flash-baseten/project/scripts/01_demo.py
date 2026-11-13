"""Simulate two arrest-dampened Hawkes scenarios and export open-data-style CSVs.

The two scenarios are the two motivating cases in the paper:

- *shootings*: strong, slow excitation (reciprocating violence) with a slow
  arrest hazard; arrests have a large window to break the chain.
- *vehicle burglary*: weaker, fast excitation (a thief works a neighborhood
  over a day or two) with a faster arrest hazard.

The events are written in the format an open data portal gives: one row per
incident with a date, a grid cell, and the date of the arrest for that
incident (blank when the incident had no arrest in the window). The arrest
hazard ``delta`` is in arrests per day; the model treats each crime's arrest
as an exponential clock with that hazard.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arrest_hawkes import Params, simulate  # noqa: E402

R = Path(__file__).resolve().parents[1] / "results"

SCENARIOS = {
    #                   mu/day  alpha beta  kappa sigma  delta
    "shootings": dict(mu_total=0.8, alpha=1.2, beta=0.1, kappa=0.8, sigma=1.2, delta=0.05),
    "vehicle_burg": dict(mu_total=4.0, alpha=1.0, beta=1.0, kappa=0.9, sigma=0.8, delta=0.2),
}

T = 365.0
NSIDE = 10
START = pd.Timestamp("2025-01-01")


def centroids(nside=NSIDE):
    ax = np.arange(nside)
    xx, yy = np.meshgrid(ax, ax, indexing="xy")
    return np.column_stack([xx.ravel(), yy.ravel()]).astype(float)


def run(name, cfg, seed):
    rng = np.random.default_rng(seed)
    mu = np.full(NSIDE * NSIDE, cfg["mu_total"] / (NSIDE * NSIDE))
    p = Params(mu, cfg["alpha"], cfg["beta"], cfg["kappa"], cfg["sigma"])
    ev = simulate(p, cfg["delta"], T, centroids(), rng=rng)
    r_no = p.alpha
    r_ar = p.r(cfg["delta"])

    ok = np.isfinite(ev.arrest)
    date = START + pd.to_timedelta(ev.t, unit="D")
    arrest = np.full(len(ev), np.datetime64("NaT"), dtype="datetime64[ns]")
    arrest[ok] = (START + pd.to_timedelta(ev.arrest[ok], unit="D")).to_numpy()
    out = pd.DataFrame({
        "incident_id": np.arange(len(ev)),
        "date": date,
        "cell": ev.cell,
        "arrest_date": arrest,
    })
    out.to_csv(R / f"{name}_incidents.csv", index=False)
    return dict(
        scenario=name, n_events=len(ev), n_arrested=int(ok.sum()),
        share_arrested=float(ok.mean()), R_no_arrest=r_no, R_arrest=r_ar,
        truth_alpha=cfg["alpha"], truth_beta=cfg["beta"], truth_kappa=cfg["kappa"],
        truth_delta=cfg["delta"], truth_sigma=cfg["sigma"], mu_total=cfg["mu_total"],
        seed=seed,
    )


if __name__ == "__main__":
    R.mkdir(exist_ok=True)
    rows = []
    seed0 = int(sys.argv[1]) if len(sys.argv) > 1 else 11
    for name, cfg in SCENARIOS.items():
        info = run(name, cfg, seed0)
        rows.append(info)
        print(f"{name}: {info['n_events']} events, "
              f"{info['share_arrested']:.0%} arrested, "
              f"R {info['R_no_arrest']:.2f} -> {info['R_arrest']:.2f}", flush=True)
    pd.DataFrame(rows).to_csv(R / "demo_truth.csv", index=False)