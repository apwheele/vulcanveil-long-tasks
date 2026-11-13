"""Self-exciting point process models of crime with an arrest dampening term.

The crime process is a temporal Hawkes process. Arrests are a second point
process observed alongside the crimes. In the likelihood the arrest series is
treated as given (exogenous), and each arrest dampens the crime intensity
multiplicatively. In simulation, arrests are generated as marks of crimes:
each crime is cleared with probability ``p_arrest`` after a random lag.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

import numpy as np
from numpy.polynomial.legendre import leggauss
from scipy.optimize import minimize

CRIME = 0
ARREST = 1


@dataclass(frozen=True)
class Params:
    """Model parameters.

    mu     background crime rate per day.
    alpha  expected number of offspring crimes per crime (kernel integral).
    beta   decay rate of the self-excitation kernel, per day.
    theta  arrest dampening strength: one arrest multiplies the residual
           excitation by exp(-theta) at the moment of the arrest.
    delta  decay rate of the arrest kernel, per day.
    """

    mu: float
    alpha: float
    beta: float
    theta: float
    delta: float

    def to_row(self, prefix=""):
        keys = ("mu", "alpha", "beta", "theta", "delta")
        return {prefix + k: float(getattr(self, k)) for k in keys}


BOUNDS = {
    "mu": (1e-4, 100.0),
    "alpha": (1e-3, 0.95),
    "beta": (1.0 / 730.0, 2.0),
    "theta": (0.0, 10.0),
    "delta": (1.0 / 730.0, 2.0),
}

FREE = ("mu", "alpha", "beta", "theta", "delta")

def simulate(
    params: Params,
    horizon: float,
    p_arrest: float,
    lag_scale: float,
    rng: np.random.Generator,
    t0: float = 0.0,
    E0: float = 0.0,
    H0: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Simulate crimes and arrests over ``[t0, horizon)`` by thinning.

    Each crime is cleared with probability ``p_arrest``; the arrest happens
    ``lag_scale`` days later in the mean (exponential lag), if it falls in
    the window. ``E0`` and ``H0`` seed the residual excitation and arrest
    kernel at ``t0``, so the simulation can continue an observed series.
    """
    mu, alpha, beta, theta, delta = (
        params.mu, params.alpha, params.beta, params.theta, params.delta,
    )
    pending: list[float] = []  # heap of scheduled arrest times
    crimes: list[float] = []
    arrests: list[float] = []
    E, H, t = float(E0), float(H0), float(t0)
    while True:
        bound = mu + E  # lambda <= mu + E, since the dampening factor <= 1
        if bound <= 0.0 or not np.isfinite(bound):
            break
        next_crime = t + rng.exponential(1.0 / bound)
        next_arrest = pending[0] if pending else np.inf
        if next_arrest <= min(next_crime, horizon):
            dt = next_arrest - t
            E *= np.exp(-beta * dt)
            H *= np.exp(-delta * dt)
            t = next_arrest
            heapq.heappop(pending)
            H += 1.0
            arrests.append(t)
            continue
        if next_crime > horizon:
            break
        dt = next_crime - t
        E *= np.exp(-beta * dt)
        H *= np.exp(-delta * dt)
        t = next_crime
        lam = mu + E * np.exp(-theta * H)
        if rng.random() <= lam / bound:
            crimes.append(t)
            E += alpha * beta
            if rng.random() < p_arrest:
                heapq.heappush(pending, t + rng.exponential(lag_scale))
    return np.array(crimes), np.array(arrests)


def _merged(crimes, arrests):
    ev = np.concatenate([crimes, arrests])
    ty = np.concatenate(
        [np.full(len(crimes), CRIME), np.full(len(arrests), ARREST)]
    )
    order = np.argsort(ev, kind="stable")
    return ev[order], ty[order]


def _state_scan(ev, ty, alpha, beta, delta):
    """Excitation E and arrest kernel H just *before* each event."""
    n = len(ev)
    is_c = ty == CRIME
    Eb = np.empty(n)
    Hb = np.empty(n)
    E = H = 0.0
    prev = 0.0
    for k in range(n):
        g = ev[k] - prev
        if g > 0.0:
            E *= np.exp(-beta * g)
            H *= np.exp(-delta * g)
        Eb[k] = E
        Hb[k] = H
        if is_c[k]:
            E += alpha * beta
        else:
            H += 1.0
        prev = ev[k]
    return Eb, Hb, is_c, E, H


def loglik(params: Params, crimes, arrests, horizon: float, quad_n: int = 20) -> float:
    """Log likelihood of the crime series, conditional on the arrest series.

    Arrests are not part of the density; they only shape the intensity. The
    density of a crime at time t uses the left limit lambda(t-), so an event's
    own jump is not included (the standard Hawkes convention). The intensity
    between events is ``mu + E e^{-beta s} exp(-theta H e^{-delta s})`` with
    s the time since the last event; because the dampening factor is an
    exponential of an exponential, the integral has no closed form and is
    evaluated by Gauss-Legendre quadrature on each inter-event interval.
    """
    mu, alpha, beta, theta, delta = (
        params.mu, params.alpha, params.beta, params.theta, params.delta,
    )
    crimes = np.asarray(crimes, float)
    arrests = np.asarray(arrests, float)
    ev, ty = _merged(crimes, arrests)
    Eb, Hb, is_c, E_end, H_end = _state_scan(ev, ty, alpha, beta, delta)
    lam_ev = mu + Eb * np.exp(-theta * Hb)
    if np.any(lam_ev[is_c] <= 0.0):
        return -np.inf
    ll = float(np.log(lam_ev[is_c]).sum())
    # Intervals: [0, ev_0), (ev_k, ev_{k+1}), ..., (ev_{n-1}, horizon).
    starts = np.concatenate([[0.0], ev])
    ends = np.concatenate([ev, [horizon]])
    dt = ends - starts
    jump_c = np.where(is_c, alpha * beta, 0.0)
    jump_a = np.where(~is_c, 1.0, 0.0)
    E_after = np.concatenate([Eb + jump_c, [E_end]])
    H_after = np.concatenate([Hb + jump_a, [H_end]])
    x, w = leggauss(quad_n)
    w = 0.5 * w                      # map from [-1, 1] to each interval
    s = 0.5 * (x + 1.0)              # nodes in (0, 1), scaled by dt
    A = E_after[:, None] * np.exp(-beta * dt[:, None] * s[None, :])
    B = H_after[:, None] * np.exp(-delta * dt[:, None] * s[None, :])
    lam_s = mu + A * np.exp(-theta * B)
    integral = float(np.sum(dt[:, None] * lam_s * w[None, :]))
    return ll - integral


def intensity(eval_times, crimes, arrests, params: Params) -> np.ndarray:
    """The fitted intensity at arbitrary times (direct sums, for plotting)."""
    mu, alpha, beta, theta, delta = (
        params.mu, params.alpha, params.beta, params.theta, params.delta,
    )
    s = np.asarray(eval_times, float)[:, None]
    dc = s - np.asarray(crimes, float)[None, :]
    da = s - np.asarray(arrests, float)[None, :]
    E = (alpha * beta * np.exp(-beta * np.where(dc > 0, dc, 0.0)) * (dc > 0)).sum(axis=1)
    H = (np.exp(-delta * np.where(da > 0, da, 0.0)) * (da > 0)).sum(axis=1)
    return mu + E * np.exp(-theta * H)

def fit(
    crimes,
    arrests,
    horizon: float,
    fixed: dict | None = None,
    quad_n: int = 15,
    n_starts: int = 4,
    seed: int = 0,
) -> dict:
    """Maximum likelihood by L-BFGS-B from several starting points.

    ``fixed`` holds parameters held at a value (for example ``{"theta": 0.0}``
    for the plain Hawkes model). Returns a dict with the fitted ``Params``,
    the log likelihood, the number of free parameters, and the AIC.
    """
    fixed = dict(fixed or {})
    free = [p for p in FREE if p not in fixed]
    lo_hi = [BOUNDS[p] for p in free]

    def unpack(v):
        d = dict(fixed)
        d.update(dict(zip(free, v)))
        return Params(**d)

    n = len(crimes)
    guess = {
        "mu": max(n / horizon, 1e-3),
        "alpha": 0.5,
        "beta": 0.1,
        "theta": 1.0,
        "delta": 1.0 / 14.0,
    }
    rng = np.random.default_rng(seed)
    starts = []
    for i in range(n_starts):
        s = {}
        for k in FREE:
            if k in fixed:
                s[k] = fixed[k]
                continue
            if i == 0:
                s[k] = guess[k]
            else:
                lo, hi = BOUNDS[k]
                s[k] = float(min(max(guess[k] * rng.uniform(0.25, 4.0), lo), hi))
        starts.append(s)

    def negll(v):
        return -loglik(unpack(v), crimes, arrests, horizon, quad_n)

    best = None
    for s in starts:
        res = minimize(negll, [s[k] for k in free], method="L-BFGS-B", bounds=lo_hi)
        if best is None or res.fun < best.fun:
            best = res
    params = unpack(best.x)
    ll = float(-best.fun)
    k = len(free)
    return {
        "params": params,
        "loglik": ll,
        "k": k,
        "aic": 2 * k - 2 * ll,
        "converged": bool(best.success),
        "message": str(best.message),
    }


def fit_full(
    crimes,
    arrests,
    horizon: float,
    quad_n: int = 15,
    grid_theta=(0.0, 0.5, 1.0, 2.0, 4.0),
    grid_delta=(1.0 / 30.0, 1.0 / 14.0, 1.0 / 4.0),
    n_refine: int = 3,
    seed: int = 0,
) -> dict:
    """Fit the full (dampened) model by nested optimisation.

    theta and delta are weakly identified, and a plain multi-start search
    tends to end in boundary corners. Here (theta, delta) are placed on a
    coarse grid; (mu, alpha, beta) are profiled out by an inner fit at each
    grid point; then all five parameters are refined from the best grid
    cell. Returns the same dict as :func:`fit`.
    """
    best = None
    for th in grid_theta:
        for de in grid_delta:
            r = fit(crimes, arrests, horizon, fixed={"theta": th, "delta": de},
                    quad_n=quad_n, n_starts=1, seed=seed)
            if best is None or r["loglik"] > best["loglik"]:
                best = r
    # refine all five parameters from the best grid cell, plus theta=0 corner
    out = fit(crimes, arrests, horizon, quad_n=quad_n, n_starts=n_refine,
              seed=seed + 1)
    # seed the refinement starts from the grid best as well
    p0 = best["params"]
    rng = np.random.default_rng(seed + 2)
    free = list(FREE)
    lo_hi = [BOUNDS[k] for k in free]
    starts = [p0.to_row()]
    for _ in range(n_refine - 1):
        s = p0.to_row()
        for k in free:
            lo, hi = BOUNDS[k]
            s[k] = float(min(max(s[k] * rng.uniform(0.5, 2.0), lo), hi))
        starts.append(s)

    def negll(v):
        return -loglik(Params(**dict(zip(free, v))), crimes, arrests, horizon, quad_n)

    for s in starts:
        res = minimize(negll, [s[k] for k in free], method="L-BFGS-B", bounds=lo_hi)
        if res.fun < -out["loglik"]:
            out = {"params": Params(**dict(zip(free, res.x))),
                   "loglik": float(-res.fun)}
    k = 5
    ll = out["loglik"]
    return {"params": out["params"], "loglik": ll, "k": k,
            "aic": 2 * k - 2 * ll, "converged": True, "message": "grid+refine"}


def fit_models(crimes, arrests, horizon: float, **kw) -> list[dict]:
    """Fit the Poisson, Hawkes, and full (dampened) models to one series."""
    out = []
    for name, fixed in [
        ("Poisson", {"alpha": 0.0, "theta": 0.0}),
        ("Hawkes", {"theta": 0.0}),
    ]:
        r = fit(crimes, arrests, horizon, fixed=fixed, **kw)
        out.append({
            "model": name,
            **r["params"].to_row(),
            "loglik": r["loglik"],
            "k": r["k"],
            "aic": r["aic"],
            "converged": r["converged"],
        })
    r = fit_full(crimes, arrests, horizon,
                 quad_n=kw.get("quad_n", 15))
    out.append({
        "model": "Full",
        **r["params"].to_row(),
        "loglik": r["loglik"],
        "k": r["k"],
        "aic": r["aic"],
        "converged": r["converged"],
    })
    return out


def expected_crimes(
    params: Params, horizon: float, p_arrest: float, lag_scale: float,
    n_rep: int, seed: int,
) -> tuple[float, float]:
    """Mean (and standard error of the mean) crimes simulated over ``horizon``."""
    rng = np.random.default_rng(seed)
    tot = np.empty(n_rep)
    for i in range(n_rep):
        c, _ = simulate(params, horizon, p_arrest, lag_scale, rng)
        tot[i] = len(c)
    return float(tot.mean()), float(tot.std() / np.sqrt(n_rep))


def forecast_counts(
    params: Params,
    crimes,
    arrests,
    split: float,
    horizon: float,
    p_arrest: float,
    lag_scale: float,
    n_rep: int,
    seed: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Simulated cumulative crime counts in ``(split, horizon]``, seeded by the
    observed past. Returns (day offsets, mean cumulative count at each day)."""
    crimes = np.asarray(crimes, float)
    arrests = np.asarray(arrests, float)
    past_c = crimes[crimes < split]
    past_a = arrests[arrests < split]
    beta, delta = params.beta, params.delta
    E0 = params.alpha * beta * np.exp(-beta * (split - past_c)).sum()
    H0 = np.exp(-delta * (split - past_a)).sum()
    n_days = int(np.ceil(horizon - split))
    rng = np.random.default_rng(seed)
    grid = np.arange(1, n_days + 1)
    cum = np.zeros((n_rep, n_days))
    for i in range(n_rep):
        c, _ = simulate(params, horizon, p_arrest, lag_scale, rng,
                        t0=split, E0=E0, H0=H0)
        c = c - split
        cum[i] = np.searchsorted(np.sort(c), grid, side="right")
    return grid, cum.mean(axis=0)