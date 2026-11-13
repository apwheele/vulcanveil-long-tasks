"""One city, end to end: fit the quench, price the arrests, plot both.

This is the demonstration the paper walks through. It builds a city of
``--areas`` neighbourhoods from a named scenario, fits the model three ways
(ignoring arrests, cutting the chain at each arrest date, and cutting it at
birth), and reports four things:

* the parameter table, so the recovery of ``rho`` is visible next to the truth;
* the near-repeat statistic of Wheeler, Riddell, and Haberman (2021), computed
  empirically and predicted by the model, over a grid of space-time windows;
* the crimes the arrests removed, first generation and counting descendants;
* a policy counterfactual: the same city with every arrest arriving twice as
  fast.

Everything it computes is written under ``--out`` (``results/demo`` by default)
and the figures to ``*.png`` beside those files. The paper reads those files, so
it does not refit.

    uv run python scripts/02_demo.py
    uv run python scripts/02_demo.py --seed 3 --areas 8
    uv run python scripts/02_demo.py --scenario vehicle --out results/demo-vehicle
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from quench import model, sim  # noqa: E402
from quench.panel import (Panel, fit_panel, panel_branching,  # noqa: E402
                          panel_prevented, profile_mu)

SIDE, T, BG = 20000.0, 730.0, 0.30
#: The space-time windows of the near-repeat literature: a week to a month,
#: half a block to a city block.
WINDOWS = [(7, 500.0), (7, 1000.0), (14, 500.0), (14, 1000.0),
           (28, 1000.0), (28, 1500.0)]
MODES = ("none", "dated", "birth")


def faster_arrests(dat: model.Incidents, factor: float = 0.5) -> model.Incidents:
    """The same incidents with every arrest landing ``factor`` as late.

    Censored incidents stay censored: an arrest that never happened inside the
    window cannot be made faster. Returns a new object; the original is left
    alone, since ``Incidents`` sorts its inputs on construction.
    """
    d = np.where(np.isfinite(dat.delay), dat.delay * factor, np.inf)
    return model.Incidents(dat.t, dat.x, dat.y, d, dat.side, dat.T)


def near_repeat_rows(dat: model.Incidents, fit, name: str) -> list[dict]:
    """Empirical and model-predicted near-repeat reductions for one area."""
    par = fit.par
    rows = []
    for w, dist in WINDOWS:
        emp = model.empirical_near_repeat(dat, w, dist)
        pred = model.near_repeat_reduction(par, w, dat.delay, dist)
        rows.append(dict(area=name, days=w, feet=dist,
                         emp_arrested=emp["arrested"], emp_spared=emp["not_arrested"],
                         emp_reduction=emp["reduction"], n_arrested=emp["n_arrested"],
                         n_spared=emp["n_not"], pred_reduction=pred))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--areas", type=int, default=8)
    ap.add_argument("--scenario", default="quench", choices=list(sim.SCENARIOS))
    ap.add_argument("--out", default=None,
                    help="output directory, relative to the project root")
    a = ap.parse_args()

    out = Path(a.out) if a.out else Path("results") / "demo"
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    areas, true_mu = sim.panel_worlds(a.areas, seed=a.seed, name=a.scenario,
                                      side=SIDE, T=T, bg_per_day=BG)
    truth = sim.observed_params(a.scenario)
    panel = Panel(areas, [f"area{i:02d}" for i in range(len(areas))])
    print(f"{a.scenario} seed {a.seed}: {len(areas)} areas, {panel.n} events, "
          f"{panel.n_arrested} arrested", flush=True)

    # --- the three fits -----------------------------------------------------
    fits, rows = {}, []
    for mode in MODES:
        fit = fit_panel(panel, mode=mode)
        fits[mode] = fit
        rows.append(dict(
            scenario=a.scenario,
            mode=mode, areas=len(areas), events=panel.n, arrested=panel.n_arrested,
            alpha=fit.par.alpha, beta=fit.par.beta, sigma=fit.par.sigma,
            rho=fit.par.rho, loglik=fit.loglik, aic=fit.aic, k=fit.k,
            evals=fit.evals, seconds=fit.seconds,
            true_alpha=truth.alpha, true_beta=truth.beta,
            true_sigma=truth.sigma, true_rho=truth.rho))
        print(f"  {mode:6s} rho={fit.par.rho:+.3f} alpha={fit.par.alpha:.3f} "
              f"beta={fit.par.beta:.4f} sigma={fit.par.sigma:.0f} "
              f"AIC={fit.aic:,.1f} ({fit.seconds:.1f}s)", flush=True)
    pd.DataFrame(rows).to_csv(out / "fits.csv", index=False)

    dated = fits["dated"]

    # --- what each neighbourhood looked like --------------------------------
    obs = pd.DataFrame({
        "area": dated.names, "events": dated.n_events,
        "arrested": dated.n_arrested, "mu_fitted": dated.mu,
        "mu_true": true_mu,
    })
    obs["share_arrested"] = obs["arrested"] / obs["events"]
    obs["delay_median"] = [
        float(np.median(d[np.isfinite(d)])) if np.isfinite(d).any() else np.nan
        for d in (x.delay for x in areas)]
    obs.to_csv(out / "areas.csv", index=False)

    # --- branching ratios and the price of the arrests ----------------------
    br = panel_branching(dated, panel)
    pv = panel_prevented(dated, panel)
    policy = [dict(
        scenario="as observed", factor=1.0,
        prevented=pv["prevented_total"],
        prevented_direct=pv["prevented_direct"],
    )]
    fast = Panel([faster_arrests(x, 0.5) for x in areas], list(dated.names))
    pf = panel_prevented(dated, fast)
    policy.append(dict(scenario="arrests twice as fast", factor=0.5,
                       prevented=pf["prevented_total"],
                       prevented_direct=pf["prevented_direct"]))
    pd.DataFrame(policy).to_csv(out / "policy.csv", index=False)
    pd.DataFrame([dict(**br, **pv)]).to_csv(out / "branches.csv", index=False)

    print(f"  branching with arrests {br['with_arrests']:.3f}, without "
          f"{br['without_arrests']:.3f}", flush=True)
    print(f"  prevented {pv['prevented_total']:.0f} "
          f"(direct {pv['prevented_direct']:.0f}, x{pv['multiple']:.2f})", flush=True)

    # --- near-repeat: empirical against predicted --------------------------
    rr = []
    for name, dat in zip(dated.names, areas):
        rr.extend(near_repeat_rows(dat, dated, name))
    rr = pd.DataFrame(rr)
    rr.to_csv(out / "near_repeat.csv", index=False)
    print(rr.groupby(["days", "feet"])[["emp_reduction", "pred_reduction"]]
          .mean().round(3).to_string(), flush=True)

    # --- figure: near-repeat risk with and without the arrest --------------
    grid = np.linspace(1.0, 90.0, 90)
    delays = np.concatenate([x.delay for x in areas])
    dist = 1000.0
    spared = [float(model.near_repeat_risk(dated.par, w, None, dist)) for w in grid]
    with_arr = [float(model.near_repeat_risk(dated.par, w, delays, dist).mean())
                for w in grid]
    fig, ax = plt.subplots(figsize=(6.0, 3.4))
    ax.plot(grid, spared, lw=2, label="incident not cleared")
    ax.plot(grid, with_arr, lw=2, label="incident arrested")
    ax.set_xlabel("days after the incident")
    ax.set_ylabel(f"expected later incidents within {dist:,.0f} ft")
    ax.set_title("What an arrest removes from a chain", loc="left")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(out / "fig-near-repeat.png", dpi=150)
    plt.close(fig)

    # --- figure: observed against the no-arrest counterfactual -------------
    cf = [model.expected_events(dated.par.with_(mu=m), dat, 0.0)
          for m, dat in zip(dated.mu, areas)]
    keep = [model.expected_events(dated.par.with_(mu=m), dat, dated.par.rho)
            for m, dat in zip(dated.mu, areas)]
    fig, ax = plt.subplots(figsize=(6.0, 3.4))
    x = np.arange(len(areas))
    ax.bar(x - 0.2, obs["events"], width=0.4, label="observed", color="#3b6ea5")
    ax.bar(x + 0.2, cf, width=0.4, label="counterfactual, no arrests",
           color="#c9a227")
    ax.scatter(x, keep, zorder=3, label="model, fitted", color="black", s=18)
    ax.set_xticks(x)
    ax.set_xticklabels(obs["area"], rotation=45, ha="right")
    ax.set_ylabel("incidents in two years")
    ax.set_title("Crime with and without the arrests", loc="left")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(out / "fig-counterfactual.png", dpi=150)
    plt.close(fig)

    print(f"done in {time.perf_counter() - t0:.1f}s -> {out}", flush=True)


if __name__ == "__main__":
    main()
