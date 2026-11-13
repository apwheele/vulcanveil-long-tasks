"""Demo: simulate two crime-like series, fit the models, and save results.

Scenario A (shootings-like): a bursty self-exciting series where arrests
follow some crimes quickly and dampen the follow-on risk.
Scenario B (vehicle burglary-like): higher background rate, slower decay,
rarer arrests, so sprees run longer before an arrest cuts them off.

Run stages separately (the whole thing takes more than one run):
    python scripts/01_demo.py example    # fits + intensity figures -> results/demo_fits.csv
    python scripts/01_demo.py recovery   # Monte Carlo -> results/demo_recovery.csv
    python scripts/01_demo.py forecast   # projection -> results/demo_forecast.csv
Stages after "recovery" can be limited to one scenario:
    python scripts/01_demo.py recovery vehburg
"""

from pathlib import Path
import sys

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from selfdamp import model as m  # noqa: E402

R = Path("results")
F = Path("figures")
R.mkdir(exist_ok=True)
F.mkdir(exist_ok=True)

SCEN = {
    #              mu    alpha  beta    theta  delta   p_arrest lag
    "shootings": dict(mu=0.6, alpha=0.9, beta=1/10, theta=1.2, delta=1/14, p_arrest=0.35, lag=5.0),
    "vehburg":   dict(mu=2.0, alpha=0.5, beta=1/21, theta=0.8, delta=1/30, p_arrest=0.15, lag=14.0),
}
HORIZON = 1825.0  # five years
PKEYS = ("mu", "alpha", "beta", "theta", "delta")


def make(scen, seed):
    s = SCEN[scen]
    p = m.Params(s["mu"], s["alpha"], s["beta"], s["theta"], s["delta"])
    rng = np.random.default_rng(seed)
    c, a = m.simulate(p, HORIZON, s["p_arrest"], s["lag"], rng)
    return p, c, a


def stage_example():
    rows = []
    for scen in SCEN:
        p, c, a = make(scen, 20240101)
        print(f"{scen}: n_crime={len(c)} n_arrest={len(a)}", flush=True)
        fits = m.fit_models(c, a, HORIZON, quad_n=15, n_starts=3)
        for f in fits:
            rows.append({"scenario": scen, **f})
            q = {k: f[k] for k in PKEYS}
            print(f"  {f['model']:>8}: " + " ".join(f"{k}={v:6.4f}" for k, v in q.items())
                  + f" ll={f['loglik']:9.1f} AIC={f['aic']:9.1f}", flush=True)
        pf = next(f for f in fits if f["model"] == "Full")
        pr = m.Params(**{k: pf[k] for k in PKEYS})
        t = np.linspace(0, HORIZON, 1825)
        lam_hawkes = m.intensity(t, c, a, m.Params(pr.mu, pr.alpha, pr.beta, 0.0, pr.delta))
        lam_full = m.intensity(t, c, a, pr)
        fig, ax = plt.subplots(figsize=(7.5, 3.4))
        ax.plot(t, lam_hawkes, lw=0.8, color="tab:blue", label="Hawkes (no arrest term)")
        ax.plot(t, lam_full, lw=1.0, color="tab:red", label="dampened model")
        ax.vlines(c, 0, lam_full.max() * 0.06, color="0.6", lw=0.5)
        ax.vlines(a, 0, lam_full.max() * 0.12, color="tab:green", lw=0.8)
        ax.set_xlabel("day"); ax.set_ylabel("crimes per day")
        ax.set_title(f"{scen}: intensity and events ({len(c)} crimes, {len(a)} arrests)")
        ax.legend(loc="upper right", fontsize=8)
        fig.tight_layout(); fig.savefig(F / f"intensity_{scen}.png", dpi=150); plt.close(fig)
    pd.DataFrame(rows).to_csv(R / "demo_fits.csv", index=False)


def stage_recovery(scen, n_rep=5):
    s = SCEN[scen]
    rec = []
    for i in range(n_rep):
        p, c, a = make(scen, 1000 + i)
        for name, fixed in [("Hawkes", {"theta": 0.0}), ("Full", {})]:
            if name == "Hawkes":
                f = m.fit(c, a, HORIZON, fixed=fixed, n_starts=2, quad_n=10, seed=i)
            else:
                f = m.fit_full(c, a, HORIZON, quad_n=10,
                               grid_theta=(0.0, 0.5, 1.5), grid_delta=(1/30, 1/7),
                               n_refine=2, seed=i)
            rec.append({"scenario": scen, "rep": i, "model": name, **f["params"].to_row(),
                        "true_theta": s["theta"], "true_alpha": s["alpha"],
                        "aic": f["aic"], "n_crime": len(c), "n_arrest": len(a)})
        print(f"{scen} rep {i} done", flush=True)
    rec = pd.DataFrame(rec)
    out = R / "demo_recovery.csv"
    old = pd.read_csv(out) if out.exists() else None
    rec = pd.concat([old[old["scenario"] != scen], rec], ignore_index=True) if old is not None else rec
    rec.to_csv(out, index=False)
    full = rec[(rec["model"] == "Full") & (rec["scenario"] == scen)]
    print(f"parameter recovery, {scen} (Full model, mean [sd]):")
    for par in PKEYS:
        print(f"  {par:>5}: {full[par].mean():6.3f} ({full[par].std():5.3f})"
              f"  true={s[par]:.3f}")
    fw = full[["rep", "aic"]].rename(columns={"aic": "aic_full"})
    hw = rec[(rec["model"] == "Hawkes") & (rec["scenario"] == scen)][["rep", "aic"]].rename(columns={"aic": "aic_hawkes"})
    w = fw.merge(hw, on="rep")
    print("AIC: full beats Hawkes in", (w["aic_full"] < w["aic_hawkes"]).mean().round(2), "of reps")


def stage_forecast(n_rep=50):
    rows = []
    for scen in SCEN:
        s = SCEN[scen]
        p, c, a = make(scen, 20240101)
        pf = m.fit_full(c, a, HORIZON, quad_n=12)["params"]
        print(f"{scen} fitted: " + " ".join(f"{k}={getattr(pf, k):.3f}" for k in PKEYS), flush=True)
        split = 1500.0
        g1, cum1 = m.forecast_counts(pf, c, a, split, HORIZON,
                                     s["p_arrest"], s["lag"], n_rep=n_rep, seed=1)
        p0 = m.Params(pf.mu, pf.alpha, pf.beta, 0.0, pf.delta)
        g0, cum0 = m.forecast_counts(p0, c, a, split, HORIZON, 0.0, s["lag"],
                                     n_rep=n_rep, seed=1)
        obs = np.searchsorted(np.sort(c[c > split] - split), g1, side="right")
        for d, cf, cc, o in zip(g1, cum0, cum1, obs):
            rows.append({"scenario": scen, "day": d, "no_dampening": cf,
                         "dampened": cc, "observed": o})
    fc = pd.DataFrame(rows)
    fc.to_csv(R / "demo_forecast.csv", index=False)
    for scen in SCEN:
        q = fc[(fc["scenario"] == scen) & (fc["day"] == fc["day"].max())].iloc[0]
        print(f"{scen}: final observed={q['observed']:.0f} "
              f"dampened model={q['dampened']:.1f} no-dampening counterfactual={q['no_dampening']:.1f}")
    fig, axes = plt.subplots(1, 2, figsize=(7.5, 3.0), sharex=True)
    for ax, scen in zip(axes, SCEN):
        q = fc[fc["scenario"] == scen]
        ax.plot(q["day"], q["no_dampening"], "--", color="tab:orange", label="counterfactual: no arrest dampening")
        ax.plot(q["day"], q["dampened"], "-", color="tab:red", label="with arrest dampening")
        ax.plot(q["day"], q["observed"], ".", color="0.3", ms=2, label="observed")
        ax.set_title(scen); ax.set_xlabel("day after split")
    axes[0].set_ylabel("cumulative crimes")
    axes[0].legend(fontsize=7)
    fig.tight_layout(); fig.savefig(F / "forecast.png", dpi=150); plt.close(fig)


if __name__ == "__main__":
    stage = sys.argv[1] if len(sys.argv) > 1 else "all"
    if stage in ("example", "all"):
        stage_example()
    if stage in ("recovery", "all"):
        scen = sys.argv[2] if len(sys.argv) > 2 else None
        for sc in ([scen] if scen else list(SCEN)):
            stage_recovery(sc)
    if stage in ("forecast", "all"):
        stage_forecast()
    print("done:", stage)