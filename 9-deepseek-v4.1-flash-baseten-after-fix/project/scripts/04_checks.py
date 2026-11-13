"""Self-checks for the quench model, runnable without pytest.

``tests/test_quench.py`` is the pytest version, for `uv run pytest`. This is the
same set of assertions as a plain script, so the checks can be run anywhere the
package imports -- no test framework, no plugins -- and so the numbers are
visible rather than hidden behind dots.

    uv run python scripts/04_checks.py

It exits non-zero on the first failure. The two bugs this code actually had are
both covered: a simulator that drew its arrest delays after the thinning loop,
so the simulated worlds held no quench at all, and a ``mode="none"`` fit that
read a parameter it had not been given.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scipy import integrate  # noqa: E402

from quench import sim  # noqa: E402
from quench.model import (Incidents, Params, excitation, expected_events,  # noqa: E402
                          loglik, mean_branching, near_repeat_reduction,
                          prevented_direct, rect_mass, trigger_mass, window_mass)
from quench.panel import Panel, fit_panel, profile_mu  # noqa: E402

PASSED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    if not ok:
        raise SystemExit(f"FAIL  {name}  {detail}")
    PASSED.append(name)
    print(f"ok    {name}" + (f"  {detail}" if detail else ""), flush=True)


def close(a: float, b: float, tol: float = 1e-6) -> bool:
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def small_world():
    """One small simulated neighbourhood with a real quench in it."""
    rng = np.random.default_rng(7)
    par = Params(0.4 / 12000.0 ** 2, 0.45, 1 / 14, 600.0, 0.6)
    kw = dict(quick_share=0.5, quick_mean=1.5, median_delay=25.0, sdlog=1.0)
    return par, sim.simulate(par, 12000.0, 400.0, 0.40, rng, kw)


def main() -> None:
    # --- the spatial kernel carries the right mass --------------------------
    inside = rect_mass(np.array([5000.0]), np.array([5000.0]), 100.0, 10000.0)[0]
    check("rect_mass is 1 well inside the region", close(inside, 1.0),
          f"{inside:.12f}")

    edge = rect_mass(np.array([0.0]), np.array([5000.0]), 500.0, 10000.0)[0]
    check("rect_mass is 1/2 with the source on the boundary", close(edge, 0.5, 1e-5),
          f"{edge:.6f}")

    # --- the closed-form compensator is the integral it claims to be --------
    par, dat = small_world()
    print(f"\nsimulated world: n={dat.n}, arrested={dat.n_arrested}", flush=True)
    check("the simulated world has arrests in it", dat.n_arrested > 0,
          f"{dat.n_arrested} of {dat.n}")

    got = window_mass(par, dat, "dated")
    worst = 0.0
    for i in range(0, dat.n, max(1, dat.n // 12)):
        rem = dat.T - dat.t[i]
        d = dat.delay[i]

        def kernel(u, d=d):
            kap = 1.0 if (not np.isfinite(d) or u < d) else 1.0 - par.rho
            return par.beta * np.exp(-par.beta * u) * kap

        want = integrate.quad(kernel, 0.0, rem, limit=200)[0]
        worst = max(worst, abs(got[i] - want))
    check("window_mass matches numeric integration", worst < 1e-8,
          f"worst |error| {worst:.2e}")

    # --- the quench enters the compensator with the right sign -------------
    lo = window_mass(par.with_(rho=0.0), dat, "dated").sum()
    hi = window_mass(par.with_(rho=0.8), dat, "dated").sum()
    check("a stronger quench lowers the trigger mass", hi < lo,
          f"{lo:.2f} -> {hi:.2f}")

    # --- with every arrest censored, birth and none are the same model -----
    censored = Incidents(dat.t, dat.x, dat.y, np.full(dat.n, np.inf), dat.side, dat.T)
    a = loglik(par, censored, "none")
    b = loglik(par, censored, "birth")
    check("birth equals none when nothing is cleared", close(a, b, 1e-9),
          f"{a:.4f} vs {b:.4f}")

    # --- the generating quench is actually in the simulated data -----------
    # This is the assertion the old simulator failed: it drew the delay vector
    # after the loop, so rho = 0.6 was generated but nothing in the data knew it.
    with_quench = loglik(par, dat, "dated")
    without = loglik(par.with_(rho=0.0), dat, "none")
    check("the likelihood prefers the generating quench",
          with_quench > without, f"{with_quench:.2f} > {without:.2f}")

    # --- mode="none" fits without a rho ------------------------------------
    # Read a five-element vector here and it raises IndexError, which is the
    # second bug this file guards.
    fit_none = fit_panel(Panel([dat]), mode="none", maxiter=40)
    check('mode="none" fits and reports rho = 0', fit_none.par.rho == 0.0,
          f"rho={fit_none.par.rho}")

    # --- the profiled background rate solves its own score equation --------
    mu, ll = profile_mu(dat, par)
    exc, _ = excitation(par, dat, "dated")
    score = float(np.sum(1.0 / (mu + exc)) - dat.area * dat.T)
    check("profile_mu solves the first-order condition", abs(score) < 1e-6,
          f"score {score:.2e}")

    # --- branching and the counterfactual arithmetic -----------------------
    p2 = Params(1e-10, 0.5, 1 / 20, 700.0, 0.7)
    tiny = Incidents(np.array([0.0, 5.0, 9.0, 30.0]),
                     np.full(4, 500.0), np.full(4, 500.0),
                     np.array([2.0, np.inf, 40.0, np.inf]), 10000.0, 100.0)
    r = mean_branching(p2, tiny)
    check("the branching ratio sits between 0 and alpha", 0.0 < r < p2.alpha,
          f"{r:.4f} < {p2.alpha}")
    check("no quench returns alpha", close(mean_branching(p2, tiny, 0.0), p2.alpha),
          f"{mean_branching(p2, tiny, 0.0):.4f}")
    check("turning the quench off raises the expected count",
          expected_events(p2, tiny, 0.0) > expected_events(p2, tiny, p2.rho))

    # --- a direct prevention cannot exceed what the source had left --------
    p3 = Params(1e-10, 0.4, 1 / 20, 700.0, 1.0)
    one = Incidents(np.array([0.0]), np.array([500.0]), np.array([500.0]),
                    np.array([1.0]), 10000.0, 100.0)
    want = p3.alpha * (np.exp(-p3.beta * 1.0) - np.exp(-p3.beta * 100.0))
    check("prevented_direct equals the mass lost to the arrest",
          close(prevented_direct(p3, one), want, 1e-9),
          f"{prevented_direct(p3, one):.6f}")

    # --- near-repeat reductions are bounded, and zero for a late arrest ----
    p4 = Params(1e-10, 0.5, 1 / 20, 700.0, 0.8)
    red = near_repeat_reduction(p4, 14.0, np.array([1.0, 3.0, 10.0, np.inf]), 1000.0)
    check("the near-repeat reduction is a proper share", 0.0 < red < 1.0,
          f"{red:.3f}")
    late = near_repeat_reduction(p4, 14.0, np.array([np.inf]), 1000.0)
    check("an arrest outside the window reduces nothing", close(late, 0.0), f"{late:.3f}")

    check("trigger_mass runs from 0 to 1",
          close(trigger_mass(p4, 0.0), 0.0) and close(trigger_mass(p4, 1e6), 1.0))

    # --- the pooled fit recovers a quench it was given ---------------------
    areas, _ = sim.panel_worlds(6, seed=3, name="quench", side=14000.0, T=500.0,
                                bg_per_day=0.35)
    fit = fit_panel(Panel(areas), mode="dated", maxiter=120)
    check("the pooled fit recovers rho = 0.70", abs(fit.par.rho - 0.7) < 0.30,
          f"rho={fit.par.rho:+.3f}")
    check("every area gets its own background rate",
          len(fit.mu) == 6 and bool(np.all(fit.mu > 0.0)),
          f"mu {fit.mu.min():.2e} to {fit.mu.max():.2e}")

    print(f"\n{len(PASSED)} checks passed", flush=True)


if __name__ == "__main__":
    main()
