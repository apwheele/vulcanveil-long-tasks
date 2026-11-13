"""Checks that do not depend on the demonstration numbers.

Run with ``uv run python scripts/00_verify.py``. It fails loudly if any check
does not hold:

1. The fast time-sweep evaluator reproduces the direct pairwise reference.
2. The analytic gradient of the log-likelihood matches a central difference.
3. The closed-form compensator matches a numerical integral over time.
4. The fitted parameters recover the generative ones on a known world.
5. The prevented-per-arrest formula matches the counted truth.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arresthawkes import process as pr  # noqa: E402
from arresthawkes import sim, sweep  # noqa: E402


def rel_err(a, b) -> float:
    a, b = np.asarray(a, float), np.asarray(b, float)
    scale = np.maximum(np.maximum(np.abs(a), np.abs(b)), 1e-8)
    return float(np.max(np.abs(a - b) / scale))


def check_sweep(d: pr.Design, p: pr.Params, model: str) -> tuple:
    """Fast sweep against the direct pairwise evaluation in process.py."""
    ll_ref = pr.loglik(d, p, model)
    ll_fast = sweep.loglik(d, p, model)
    g_ref = pr.loglik_grad(d, p, model)[1]
    g_fast = sweep.loglik_grad(d, p, model)[1]
    return rel_err(ll_ref, ll_fast), rel_err(g_ref, g_fast)


def check_gradient(d: pr.Design, p: pr.Params, model: str) -> float:
    """Analytic gradient against a central difference, on the natural scale."""
    names = pr.MODEL_PARAMS[model]
    _, g = pr.loglik_grad(d, p, model)
    num = np.zeros(len(names))
    for j, name in enumerate(names):
        h = 1e-6 * max(abs(getattr(p, name)), 1.0)
        up = pr.Params(**{**p.as_dict(), name: getattr(p, name) + h})
        dn = pr.Params(**{**p.as_dict(), name: getattr(p, name) - h})
        num[j] = (pr.loglik(d, up, model) - pr.loglik(d, dn, model)) / (2.0 * h)
    return rel_err(g, num)


def check_compensator(d: pr.Design, p: pr.Params, model: str, n_time: int = 2000) -> tuple:
    """Closed-form compensator against a numerical time integral.

    The aggregate intensity per day is ``mu * |R| + k * beta * sum_i
    exp(-beta (t - t_i))`` because the spatial kernel sums to one, and an event
    stops contributing at ``min(u_i, t)``. Only time needs integrating.
    """
    ts = (np.arange(n_time) + 0.5) * d.T / n_time
    gap = ts[:, None] - d.t[None, :]
    live = gap > 0.0
    if model == "trunc":
        live = live & (d.arrest_t[None, :] > ts[:, None])
    exc = np.exp(np.where(live, -p.beta * gap, -np.inf)).sum(axis=1)
    lam = p.mu * d.n_cells + p.k * p.beta * exc
    numeric = float(np.mean(lam) * d.T)
    exact = pr._compensator(d, p, model)
    return exact, numeric, rel_err(exact, numeric)


def main() -> int:
    ok = True
    worlds = {}

    for key in ("shooting", "vehicle"):
        cfg = sim.SCENARIOS[key]
        out = sim.simulate(cfg)
        obs = out["observed"]
        d = pr.Design.from_events(obs, cfg.nr, cfg.nc, cfg.days)
        worlds[key] = (cfg, out, d)
        t = out["truth"]
        print(f"{key}: {t['n_crimes']:,} crimes, {t['n_arrests']:,} arrests "
              f"({t['p_clear']:.0%} cleared, median lag {t['median_lag']:.1f} d)")
        print(f"   counterfactual {t['n_counterfactual']:,}; the arrests prevented "
              f"{t['prevented']:,} crimes; {t['share_triggered']:.0%} of crimes were "
              f"triggered by another crime")

        print("   (1) fast sweep vs direct pairwise reference")
        probe = pr.Params(mu=0.003, k=0.45, beta=1 / 12, sigma=1.2)
        for model in ("plain", "trunc"):
            e_val, e_grad = check_sweep(d, probe, model)
            flag = "" if max(e_val, e_grad) < 1e-10 else "  <-- FAIL"
            ok &= max(e_val, e_grad) < 1e-10
            print(f"       {model:<6} value {e_val:.1e}  gradient {e_grad:.1e}{flag}")

        print("   (2) analytic gradient vs central difference")
        for model in ("null", "plain", "trunc"):
            e = check_gradient(d, probe, model)
            flag = "" if e < 1e-5 else "  <-- FAIL"
            ok &= e < 1e-5
            print(f"       {model:<6} rel err {e:.1e}{flag}")

        print("   (3) closed-form compensator vs numerical integral")
        for model in ("plain", "trunc"):
            exact, numeric, e = check_compensator(d, probe, model)
            flag = "" if e < 5e-3 else "  <-- FAIL"
            ok &= e < 5e-3
            print(f"       {model:<6} exact {exact:9,.1f}  numeric {numeric:9,.1f}  "
                  f"rel err {e:.1e}{flag}")

    print("\n(4) parameter recovery from a known world")
    for key, (cfg, out, d) in worlds.items():
        truth = cfg.params
        fits = sweep.fit_all(d, models=("null", "plain", "trunc"))
        lr = pr.likelihood_ratio(fits["plain"], fits["trunc"])
        print(f"   {key}  truth: k {truth.k:.2f}  beta 1/{1 / truth.beta:.1f}d  "
              f"sigma {truth.sigma:.2f}")
        for m, f in fits.items():
            print(f"      {m:<6} ll {f.loglik:>11,.1f}  AIC {f.aic:>10,.1f}  "
                  f"k {f.params.k:.3f}  beta 1/{1 / f.params.beta:.1f}d  "
                  f"sigma {f.params.sigma:.2f}  ({f.seconds:.1f}s)")
        print(f"      likelihood ratio plain vs trunc: chi2 {lr['chi2']:.1f} on "
              f"{lr['df']} df, p {lr['p_value']:.4f}")
        good = (abs(fits["trunc"].params.k - truth.k) < 0.12
                and abs(fits["trunc"].params.sigma - truth.sigma) < 0.40)
        print(f"      trunc recovers k and sigma within tolerance: {good}")
        ok &= good

    print("\n(5) crimes prevented: formula against the counted truth")
    for key, (cfg, out, d) in worlds.items():
        p = sweep.fit(d, "trunc", start=pr.Params(**{**cfg.params.as_dict()})).params
        est = pr.prevented_total(d, p)
        t = out["truth"]
        ratio = est["total"] / max(t["prevented"], 1)
        flag = "" if 0.6 < ratio < 1.5 else "  <-- FAIL"
        ok &= 0.6 < ratio < 1.5
        print(f"   {key:<9} counted {t['prevented']:>6,}   formula {est['total']:>8,.0f}   "
              f"ratio {ratio:.2f}{flag}")

    print("\nALL CHECKS PASSED" if ok else "\nSOME CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
