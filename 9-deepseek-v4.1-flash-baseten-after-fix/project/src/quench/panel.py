"""Pool the quench across neighbourhoods.

One neighbourhood identifies ``rho`` badly. Its arrests are few, its counts are
small, and ``rho`` trades off against ``alpha``: a model that says arrests cut
chains weakly and a model that says crime is less self-exciting in the first
place describe the same series almost equally well. The paper's single-area
simulations show likelihoods that differ by a couple of units between a
``rho`` of 0.2 and a ``rho`` of 0.9. Reporting that number on its own would be
false precision.

The fix is the ordinary one for a weakly identified parameter: pool. A city has
many neighbourhoods that differ in how much crime happens and share how crime
propagates, so the model here gives every area its own background rate ``mu_i``
and fits ``alpha, beta, sigma, rho`` once for all of them. ``rho`` is a property
of what an arrest does to a chain, not of a particular block, so this is the
parameterisation an analyst would defend in front of a police chief: the same
quench everywhere, a different baseline in each area.

The background rates are not fit as extra coordinates. For a given
``alpha, beta, sigma, rho`` the trigger part of the intensity at each event does
not involve ``mu``, so each area's likelihood is

    ll_i(mu) = sum_t log(mu + exc_it) - mu A_i T - C_i

whose derivative in ``mu`` falls monotonically, so ``mu`` is solved exactly by
bisection and the outer search runs over four parameters instead of four plus
one per area.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize

from .model import (ALPHA_MAX, BOUNDS, MODES, Incidents, Params, excitation,
                    expected_events, mean_branching, prevented_direct)

SHARED_BOUNDS = BOUNDS[1:5]


@dataclass
class Panel:
    """A set of neighbourhoods that share dynamics and differ in background rate."""

    areas: list[Incidents]
    names: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.names:
            self.names = [f"area{i:02d}" for i in range(len(self.areas))]

    def __len__(self) -> int:
        return len(self.areas)

    @property
    def n(self) -> int:
        return int(sum(a.n for a in self.areas))

    @property
    def n_arrested(self) -> int:
        return int(sum(a.n_arrested for a in self.areas))

    def usable(self, min_events: int = 2) -> "Panel":
        """The areas with enough incidents to carry any information about mu."""
        keep = [i for i, a in enumerate(self.areas) if a.n >= min_events]
        return Panel([self.areas[i] for i in keep], [self.names[i] for i in keep])


def profile_mu(dat: Incidents, par: Params, mode: str = "dated"
               ) -> tuple[float, float] | None:
    """The best background rate for one area and the log-likelihood there.

    Solves ``sum_i 1/(mu + exc_i) = A T`` by bisection. The left side falls from
    infinity at ``mu = 0`` to zero, so a root always exists and is unique.
    """
    if dat.n < 2:
        return None
    exc, comp = excitation(par, dat, mode)
    at = dat.area * dat.T

    def slope(mu: float) -> float:
        return float((1.0 / (mu + exc)).sum() - at)

    hi = max(dat.n / at, 1e-12)
    for _ in range(60):
        if slope(hi) <= 0.0:
            break
        hi *= 2.0
    else:  # pragma: no cover - the root is bracketed long before this
        return None
    lo = 0.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if slope(mid) > 0.0:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1e-15 * max(hi, 1e-30):
            break
    mu = 0.5 * (lo + hi)
    ll = float(np.log(mu + exc).sum() - mu * at - comp)
    return mu, ll


@dataclass
class PanelFit:
    """A pooled fit: the shared dynamics, and what each area contributes."""

    par: Params                     # mu holds the area-weighted average rate
    mu: np.ndarray                  # one background rate per area, in order
    loglik: float
    mode: str
    names: list[str]
    n_events: np.ndarray
    n_arrested: np.ndarray
    k: int
    converged: bool
    evals: int
    seconds: float = 0.0

    @property
    def aic(self) -> float:
        return -2.0 * self.loglik + 2.0 * self.k

    @property
    def n(self) -> int:
        return int(self.n_events.sum())

    def table(self):
        import pandas as pd

        return pd.DataFrame({
            "area": self.names, "events": self.n_events,
            "arrested": self.n_arrested, "mu_per_sqft_day": self.mu,
        })


def _pack_shared(par: Params) -> np.ndarray:
    a = min(max(par.alpha / ALPHA_MAX, 1e-4), 1.0 - 1e-4)
    return np.array([np.log(a / (1.0 - a)), np.log(par.beta), np.log(par.sigma), par.rho])


def _unpack_shared(theta: np.ndarray, mode: str) -> Params:
    alpha = ALPHA_MAX / (1.0 + np.exp(-theta[0]))
    rho = float(theta[3]) if mode != "none" and len(theta) > 3 else 0.0
    return Params(1.0, float(alpha), float(np.exp(theta[1])), float(np.exp(theta[2])), rho)


def fit_panel(panel: Panel, mode: str = "dated", starts: list[Params] | None = None,
              maxiter: int = 300, min_events: int = 2) -> PanelFit:
    """Maximum likelihood over the areas that share ``alpha, beta, sigma, rho``."""
    import time

    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    p = panel.usable(min_events)
    if len(p) == 0:
        raise ValueError("no area has enough incidents to fit")
    if starts is None:
        base = p.n / sum(a.area * a.T for a in p.areas)
        starts = [Params(base * (1.0 - a), a, b, s, r)
                  for a, b, s, r in [(0.35, 1 / 21, 700.0, 0.3),
                                     (0.55, 1 / 10, 1200.0, 0.5)]]
    bounds = SHARED_BOUNDS if mode != "none" else SHARED_BOUNDS[:3]
    k = (3 if mode == "none" else 4) + len(p)
    best: tuple[np.ndarray, float] | None = None
    evals = 0
    t0 = time.perf_counter()

    def neg(theta: np.ndarray) -> float:
        par = _unpack_shared(theta, mode)
        total = 0.0
        for dat in p.areas:
            got = profile_mu(dat, par, mode)
            if got is None:
                return 1e10
            total += got[1]
        return -total if np.isfinite(total) else 1e10

    for par in starts:
        x0 = _pack_shared(par)
        if mode == "none":
            x0 = x0[:3]
        res = minimize(neg, x0, method="L-BFGS-B", bounds=bounds,
                       options=dict(maxiter=maxiter, maxfun=4 * maxiter))
        evals += int(res.nfev)
        if not np.isfinite(res.fun):
            continue
        if best is None or -float(res.fun) > best[1]:
            best = (res.x, -float(res.fun))
    if best is None:  # pragma: no cover
        raise RuntimeError("no starting value produced a finite panel likelihood")

    shared = _unpack_shared(best[0], mode)
    mus, lls = [], []
    for dat in p.areas:
        mu, ll = profile_mu(dat, shared, mode)
        mus.append(mu)
        lls.append(ll)
    mus = np.asarray(mus)
    par = shared.with_(mu=float(np.average(mus, weights=[a.area * a.T for a in p.areas])))
    return PanelFit(par=par, mu=mus, loglik=float(np.sum(lls)), mode=mode,
                    names=list(p.names),
                    n_events=np.array([a.n for a in p.areas]),
                    n_arrested=np.array([a.n_arrested for a in p.areas]),
                    k=k, converged=True, evals=evals,
                    seconds=time.perf_counter() - t0)


# --------------------------------------------------------------------------
# what the arrests bought, over the whole panel
# --------------------------------------------------------------------------
def panel_expected(fit: PanelFit, panel: Panel, rho: float | None = None) -> float:
    """Expected incidents in each area's window, at a chosen quench strength.

    ``rho = 0`` is the counterfactual in which no arrest ever interrupted a
    chain; ``rho`` at the fitted value is what the model says should have been
    observed.
    """
    return float(sum(expected_events(fit.par.with_(mu=m), dat, rho)
                     for m, dat in zip(fit.mu, panel.areas)))


def panel_prevented(fit: PanelFit, panel: Panel) -> dict:
    """Crimes the arrests removed, first generation and with their descendants.

    ``prevented_total`` is the difference between the same model run with the
    quench off and with it at the fitted value. It exceeds the direct figure
    because each prevented crime also removes the crimes it would have
    triggered.
    """
    observed = panel_expected(fit, panel, fit.par.rho)
    off = panel_expected(fit, panel, 0.0)
    direct = float(sum(prevented_direct(fit.par.with_(mu=m), dat, fit.mode)
                       for m, dat in zip(fit.mu, panel.areas)))
    return {
        "observed_expected": observed, "counterfactual_expected": off,
        "prevented_total": off - observed, "prevented_direct": direct,
        "multiple": (off - observed) / direct if direct > 0 else np.nan,
    }


def panel_branching(fit: PanelFit, panel: Panel) -> dict:
    """The branching ratio pooled over areas, with and without the arrests.

    ``reduction`` is the share of the reproduction number the arrests remove,
    the cleanest single number for the question "what are arrests buying".
    """
    with_arrest = float(np.mean([mean_branching(fit.par.with_(mu=m), dat, fit.par.rho)
                                 for m, dat in zip(fit.mu, panel.areas)]))
    without = float(np.mean([mean_branching(fit.par.with_(mu=m), dat, 0.0)
                             for m, dat in zip(fit.mu, panel.areas)]))
    return {"with_arrests": with_arrest, "without_arrests": without,
            "reduction": 1.0 - with_arrest / without if without else np.nan}
