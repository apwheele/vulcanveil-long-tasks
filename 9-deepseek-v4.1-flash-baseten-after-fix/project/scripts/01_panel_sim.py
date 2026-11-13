"""Monte Carlo recovery of the quench: one row per fitted world.

Run it in pieces so a slow machine can stop and start:

    uv run python scripts/01_panel_sim.py quench 0 5
    uv run python scripts/01_panel_sim.py quench 5 10

Each fitted world writes its own row to ``results/sim/<scenario>_<seed>.csv``,
so re-running a seed range only redoes the work that is missing, and the paper
reads whatever is there.  ``--areas`` sets how many neighbourhoods the panel
pools; the defaults are sized so one world takes about ten seconds.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from quench import sim                                  # noqa: E402
from quench.panel import Panel, fit_panel                # noqa: E402

OUT = ROOT / "results" / "sim"
#: The panel size used throughout the paper.  Smaller than a real city's
#: neighbourhood set on purpose: eight areas of about five hundred incidents
#: each already identify rho well enough to see the method work, and keep one
#: replication inside a few seconds.
SIDE, T, BG = 20000.0, 730.0, 0.30


def one(scen: str, seed: int, areas: int) -> pd.DataFrame:
    dat, mus = sim.panel_worlds(areas, seed=seed, name=scen, side=SIDE, T=T,
                                bg_per_day=BG)
    truth = sim.observed_params(scen)
    panel = Panel(dat, [f"area{i:02d}" for i in range(len(dat))])
    rows = []
    for mode in ("none", "dated", "birth"):
        fit = fit_panel(panel, mode=mode)
        rows.append(dict(
            scenario=scen, seed=seed, mode=mode, areas=len(dat),
            events=panel.n, arrested=panel.n_arrested, seconds=fit.seconds,
            mu=fit.par.mu, alpha=fit.par.alpha, beta=fit.par.beta,
            sigma=fit.par.sigma, rho=fit.par.rho, loglik=fit.loglik,
            aic=fit.aic, k=fit.k, evals=fit.evals,
            true_alpha=truth.alpha, true_beta=truth.beta,
            true_sigma=truth.sigma, true_rho=truth.rho,
        ))
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", choices=list(sim.SCENARIOS), nargs="?", default="quench")
    ap.add_argument("start", type=int, nargs="?", default=0)
    ap.add_argument("stop", type=int, nargs="?", default=5)
    ap.add_argument("--areas", type=int, default=8)
    ap.add_argument("--force", action="store_true", help="refit worlds already on disk")
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    for seed in range(a.start, a.stop):
        dest = OUT / f"{a.scenario}_{seed:04d}.csv"
        if dest.exists() and not a.force:
            print(f"{dest.name} exists, skipped", flush=True)
            continue
        t0 = time.perf_counter()
        df = one(a.scenario, seed, a.areas)
        df.to_csv(dest, index=False)
        r = df.loc[df["mode"] == "dated"].iloc[0]
        print(f"{a.scenario} seed {seed}: {int(r['events'])} events, "
              f"rho={r['rho']:+.3f} (true {r['true_rho']:+.1f}), "
              f"{time.perf_counter() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
