"""An arrest-quenched self-exciting point process for crime.

Crime is self-exciting: an incident raises the risk of another incident soon
after and nearby (Mohler et al. 2011). An arrest that follows an incident ends
the chain that incident started, which is the dampening term this module adds.
The conditional intensity on a region S is

    lambda(s, t) = mu(s) + sum_{i: t_i < t} alpha h(t - t_i) g(s - s_i) kappa_i(t)

with

    h(u) = beta exp(-beta u)
    g(d) = exp(-d^2 / (2 sigma^2)) / (2 pi sigma^2)
    kappa_i(t) = 1 - rho * 1{t >= a_i}

where ``a_i`` is the time incident ``i`` was cleared by arrest. ``rho`` is the
share of the incident's *remaining* trigger potential that the arrest removes.
So ``rho = 0`` is the ordinary ETAS model, ``rho = 1`` says an arrest ends the
chain completely, and ``rho < 0`` lets an arrest raise the risk instead
(retaliation, or a spree that escalates after a near miss).

Why the likelihood is still the usual one: ``a_i`` is a *mark*, drawn when
incident ``i`` occurs and never revised. At any time ``t`` the value of
``1{t >= a_i}`` is therefore known from the history up to ``t``, so
``kappa_i(t)`` is predictable and ``lambda`` is a well-defined conditional
intensity. The log-likelihood is the standard Aalen form, with the compensator
integrating ``h(u) kappa_i(u)`` analytically:

    int_0^{T - t_i} h(u) kappa_i(u) du
        = (1 - e^{-beta rem}) - rho (e^{-beta d_i} - e^{-beta rem})_+

Three quench modes are fit:

===========  ==============================================================
``none``     ``rho = 0``: an ETAS model that ignores arrests.
``dated``    The model above, using each incident's arrest date.
``birth``    The chain is cut at the incident itself. This is all an arrest
             *flag* with no date supports. It is not a harmless approximation:
             it credits the arrest with a cut that happened earlier than it
             did, so to reproduce the observed excitation it shrinks ``rho``
             toward zero. In the paper's simulations it recovers roughly half
             the true ``rho``.
===========  ==============================================================

The region is a square of side ``side``; a source's Gaussian may put part of its
mass outside it, so the compensator carries the share that lands inside
(``rect_mass``). Without that correction a region near the edge of the study
area would bias the branching ratio downward.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import special
from scipy.optimize import minimize

TAU = 2.0 * np.pi
ALPHA_MAX = 0.98
MODES = ("none", "dated", "birth")
PAIR_LIMIT = 5000       # cache the n by n distance matrices up to this many incidents


@dataclass(frozen=True)
class Params:
    """A parameter set. ``mu`` is per square unit per day, ``sigma`` in same units."""

    mu: float
    alpha: float
    beta: float
    sigma: float
    rho: float = 0.0

    def __str__(self) -> str:
        return (f"mu={self.mu:.3e} alpha={self.alpha:.3f} beta={self.beta:.4f} "
                f"sigma={self.sigma:.0f} rho={self.rho:.3f}")

    def with_(self, **kw) -> "Params":
        d = dict(mu=self.mu, alpha=self.alpha, beta=self.beta, sigma=self.sigma, rho=self.rho)
        d.update(kw)
        return Params(**d)


@dataclass
class Incidents:
    """One region's incidents: times, points, and each incident's arrest delay.

    ``delay`` is the number of days from the incident to its arrest, and ``inf``
    when the incident was not cleared inside the study window (censored).
    """

    t: np.ndarray
    x: np.ndarray
    y: np.ndarray
    delay: np.ndarray
    side: float
    T: float

    def __post_init__(self) -> None:
        self.t = np.asarray(self.t, dtype=float)
        self.x = np.asarray(self.x, dtype=float)
        self.y = np.asarray(self.y, dtype=float)
        self.delay = np.asarray(self.delay, dtype=float)
        order = np.argsort(self.t, kind="stable")
        self.t, self.x = self.t[order], self.x[order]
        self.y, self.delay = self.y[order], self.delay[order]
        self._pairs: tuple[np.ndarray, np.ndarray] | None = None

    def pairs(self) -> tuple[np.ndarray, np.ndarray]:
        """The n by n time gaps and squared distances, built once and reused.

        Every likelihood evaluation needs the same two matrices, and rebuilding
        them dominated the fit; they depend only on the data.
        """
        if self._pairs is None:
            if self.n > PAIR_LIMIT:
                raise ValueError(f"{self.n} incidents is too many to fit in memory")
            dt = self.t[:, None] - self.t[None, :]
            dx = self.x[:, None] - self.x[None, :]
            dy = self.y[:, None] - self.y[None, :]
            self._pairs = (dt, dx * dx + dy * dy)
        return self._pairs

    @property
    def n(self) -> int:
        return int(self.t.size)

    @property
    def area(self) -> float:
        return float(self.side ** 2)

    @property
    def arrested(self) -> np.ndarray:
        return np.isfinite(self.delay)

    @property
    def n_arrested(self) -> int:
        return int(self.arrested.sum())

    @property
    def p_arrest(self) -> float:
        return float(self.arrested.mean()) if self.n else 0.0

    def subset(self, keep: np.ndarray) -> "Incidents":
        return Incidents(self.t[keep], self.x[keep], self.y[keep], self.delay[keep],
                         self.side, self.T)


@dataclass
class Fit:
    par: Params
    loglik: float
    mode: str
    converged: bool
    evals: int
    k: int = 5
    seconds: float = 0.0

    @property
    def aic(self) -> float:
        return -2.0 * self.loglik + 2.0 * self.k


# --------------------------------------------------------------------------
# kernels
# --------------------------------------------------------------------------
def rect_mass(x: np.ndarray, y: np.ndarray, sigma: float, side: float) -> np.ndarray:
    """Share of a Gaussian trigger kernel centred at (x, y) that falls in the square."""
    hx = special.ndtr((side - np.asarray(x)) / sigma) - special.ndtr(-np.asarray(x) / sigma)
    hy = special.ndtr((side - np.asarray(y)) / sigma) - special.ndtr(-np.asarray(y) / sigma)
    return hx * hy


def spatial_kernel(par: Params, d2: np.ndarray) -> np.ndarray:
    return np.exp(-d2 / (2.0 * par.sigma ** 2)) / (TAU * par.sigma ** 2)


def trigger_mass(par: Params, w: np.ndarray | float) -> np.ndarray:
    """Expected direct offspring with a delay of at most ``w`` days."""
    return 1.0 - np.exp(-par.beta * np.asarray(w, dtype=float))


# --------------------------------------------------------------------------
# likelihood
# --------------------------------------------------------------------------
def _quench(par: Params, dat: Incidents, mode: str) -> np.ndarray | float:
    """kappa_j(t_i): the factor by which source j's trigger is scaled at time t_i."""
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    if mode == "none" or par.rho == 0.0:
        return 1.0
    if mode == "birth":
        share = np.where(np.isfinite(dat.delay), 1.0 - par.rho, 1.0)
        return np.broadcast_to(share[None, :], (dat.n, dat.n))
    dt = dat.pairs()[0]
    cleared = np.isfinite(dat.delay)[None, :] & (dat.delay[None, :] <= dt)
    return 1.0 - par.rho * cleared


def window_mass(par: Params, dat: Incidents, mode: str) -> np.ndarray:
    """Integral of h(u) kappa_i(u) from the incident to the end of the window."""
    rem = dat.T - dat.t
    full = trigger_mass(par, rem)
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    if mode == "none" or par.rho == 0.0:
        return full
    if mode == "birth":
        return np.where(np.isfinite(dat.delay), (1.0 - par.rho) * full, full)
    hit = np.isfinite(dat.delay) & (dat.delay <= rem)
    d = np.where(hit, dat.delay, 0.0)
    cut = np.where(hit, np.exp(-par.beta * d) - np.exp(-par.beta * rem), 0.0)
    return full - par.rho * cut


def excitation(par: Params, dat: Incidents, mode: str = "dated"
               ) -> tuple[np.ndarray, float]:
    """Split the intensity at each event into its trigger part and its cost.

    Returns ``exc``, the value of the triggering sum at each incident, and
    ``comp``, the alpha times the summed integrated trigger mass over every
    source. ``exc`` does not depend on ``mu``, which is what lets the panel fit
    in ``panel.py`` profile the background rate exactly.
    """
    dt, d2 = dat.pairs()
    before = dt > 0.0
    trig = (par.alpha * par.beta * spatial_kernel(par, d2)
            * np.exp(-par.beta * np.where(before, dt, 0.0)))
    trig *= _quench(par, dat, mode)
    trig[~before] = 0.0
    mass = rect_mass(dat.x, dat.y, par.sigma, dat.side)
    comp = par.alpha * float((mass * window_mass(par, dat, mode)).sum())
    return trig.sum(axis=1), comp


def loglik(par: Params, dat: Incidents, mode: str = "dated") -> float:
    """Log-likelihood of the incidents under the quenched model."""
    if par.mu <= 0 or par.alpha <= 0 or par.beta <= 0 or par.sigma <= 0:
        return -np.inf
    if dat.n < 2:
        return -np.inf
    exc, comp = excitation(par, dat, mode)
    lam = par.mu + exc
    if not np.all(lam > 0.0):
        return -np.inf
    return float(np.log(lam).sum() - par.mu * dat.area * dat.T - comp)


# --------------------------------------------------------------------------
# fitting
# --------------------------------------------------------------------------
def _pack(par: Params) -> np.ndarray:
    a = min(max(par.alpha / ALPHA_MAX, 1e-4), 1.0 - 1e-4)
    return np.array([np.log(par.mu), np.log(a / (1.0 - a)), np.log(par.beta),
                     np.log(par.sigma), par.rho])


def _unpack(theta: np.ndarray) -> Params:
    """Back from the unconstrained vector; ``rho`` is 0 when it is not fit."""
    rho = float(theta[4]) if len(theta) > 4 else 0.0
    alpha = ALPHA_MAX / (1.0 + np.exp(-theta[1]))
    return Params(float(np.exp(theta[0])), float(alpha), float(np.exp(theta[2])),
                  float(np.exp(theta[3])), rho)


BOUNDS = [(-35.0, 5.0), (-14.0, 14.0), (-9.0, 1.5), (0.0, 13.0), (-0.9, 0.95)]


def default_starts(dat: Incidents) -> list[Params]:
    """A few starting points: hot or cool, fast or slow triggering."""
    base = dat.n / (dat.area * dat.T)
    out = []
    for alpha, beta, sigma, rho in [(0.35, 1 / 21, 700.0, 0.3), (0.5, 1 / 10, 1200.0, 0.5),
                                    (0.2, 1 / 40, 500.0, 0.1)]:
        out.append(Params(base * (1.0 - alpha), alpha, beta, sigma, rho))
    return out


def fit(dat: Incidents, mode: str = "dated", starts: list[Params] | None = None,
        maxiter: int = 400) -> Fit:
    """Maximum likelihood, with every positive parameter fit on the log scale."""
    import time

    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    starts = default_starts(dat) if starts is None else starts
    bounds = BOUNDS if mode != "none" else BOUNDS[:4]
    best: Fit | None = None
    evals = 0
    t0 = time.perf_counter()

    def neg(th: np.ndarray) -> float:
        ll = loglik(_unpack(th), dat, mode)
        return -ll if np.isfinite(ll) else 1e10

    for par in starts:
        x0 = _pack(par)
        if mode == "none":
            x0 = x0[:4]
        res = minimize(neg, x0, method="L-BFGS-B", bounds=bounds,
                       options=dict(maxiter=maxiter, maxfun=4 * maxiter))
        evals += int(res.nfev)
        if not np.isfinite(res.fun):
            continue
        cand = Fit(_unpack(res.x), -float(res.fun), mode, bool(res.success),
                   evals, k=4 if mode == "none" else 5)
        if best is None or cand.loglik > best.loglik:
            best = cand
    if best is None:  # pragma: no cover - only if every start fails
        raise RuntimeError("no starting value produced a finite likelihood")
    best.seconds = time.perf_counter() - t0
    return best


# --------------------------------------------------------------------------
# what the arrests bought
# --------------------------------------------------------------------------
def prevented_direct(par: Params, dat: Incidents, mode: str = "dated") -> float:
    """Expected first-generation crimes the arrests removed inside the window.

    Incident i loses the trigger mass it had left when the arrest landed,
    alpha rho exp(-beta d_i), less the part that would have fallen after the
    end of the window.
    """
    rem = dat.T - dat.t
    hit = np.isfinite(dat.delay) & (dat.delay <= rem)
    if mode == "birth":
        expo = trigger_mass(par, rem)
        hit = np.isfinite(dat.delay)
    else:
        expo = np.exp(-par.beta * np.where(hit, dat.delay, 0.0)) - np.exp(-par.beta * rem)
    return float(np.where(hit, par.alpha * par.rho * expo, 0.0).sum())


def descendant_multiplier(par: Params, rho: float | None = None) -> float:
    """Total crimes per directly prevented crime, in a subcritical process.

    Computed at the branching ratio left after clearance, so the arithmetic is
    self-consistent with ``mean_branching``.
    """
    r = par.alpha if rho is None else par.alpha * (1.0 - rho)
    return float(1.0 / (1.0 - r)) if r < 1.0 else np.inf


def prevented_total(par: Params, dat: Incidents, mode: str = "dated") -> float:
    """First-generation crimes removed, counted with everything they would trigger."""
    return prevented_direct(par, dat, mode) * descendant_multiplier(par, par.rho)


def mean_branching(par: Params, dat: Incidents, rho: float | None = None) -> float:
    """The branching ratio of the process *after* clearance.

        R = alpha (1 - p rho E[exp(-beta D)])

    An incident's expected offspring is ``alpha``, but a share ``p`` of
    incidents are cleared after a delay ``D``, and each of those loses the
    ``rho`` share of the trigger mass it had left, which is
    ``exp(-beta D)`` of it. ``R < 1`` is what keeps the process from running
    away, and it is the quantity an arrest is buying down.
    """
    rho = par.rho if rho is None else rho
    d = dat.delay[np.isfinite(dat.delay)]
    if d.size == 0 or dat.n == 0:
        return float(par.alpha)
    share = d.size / dat.n
    return float(par.alpha * (1.0 - share * rho * np.exp(-par.beta * d).mean()))


def expected_events(par: Params, dat: Incidents, rho: float | None = None) -> float:
    """Expected incidents in the window: the branching-process total.

    Immigration of ``mu`` per unit area and day feeds a process whose every
    event produces a mean ``R`` offspring, so the total expected count is
    ``mu A T / (1 - R)``. This is exact for the mean of a Galton-Watson total
    progeny and treats the trigger kernel as well mixed, ignoring the losses
    across the boundary of the study region.
    """
    r = mean_branching(par, dat, rho)
    if r >= 1.0:
        return float("inf")
    return float(par.mu * dat.area * dat.T / (1.0 - r))


def prevented_expected(par: Params, dat: Incidents) -> float:
    """Total expected crimes attributable to the arrests, descendants included.

    The difference between the same model run with the quench switched off and
    with it at the fitted value. This is the counterfactual an analyst would
    quote: how many incidents would this area have had if no arrest had ever
    interrupted a chain.
    """
    return expected_events(par, dat, 0.0) - expected_events(par, dat, par.rho)


def near_repeat_risk(par: Params, w: float, delays: np.ndarray | None = None,
                     distance: float | None = None) -> np.ndarray:
    """Expected direct offspring within ``w`` days.

    Without ``delays`` this is an incident that is never arrested. With them it
    is one arrested after each delay, counting only the offspring that land
    within ``distance`` (the share of the Gaussian inside that radius).
    """
    share = 1.0
    if distance is not None:
        share = float(1.0 - np.exp(-distance ** 2 / (2.0 * par.sigma ** 2)))
    base = share * par.alpha * trigger_mass(par, w)
    if delays is None:
        return np.asarray(base)
    delays = np.atleast_1d(np.asarray(delays, dtype=float))
    out = []
    for d in delays:
        if not np.isfinite(d):
            out.append(base)
            continue
        cut = min(d, w)
        left = (trigger_mass(par, cut)
                + (1.0 - par.rho) * max(np.exp(-par.beta * d) - np.exp(-par.beta * w), 0.0))
        out.append(share * par.alpha * left)
    return np.asarray(out)


def near_repeat_reduction(par: Params, w: float, delays: np.ndarray,
                          distance: float | None = None) -> float:
    """Fall in near-repeat risk from the arrest, relative to a spared incident.

    This is the model's version of the quantity Wheeler, Riddell, and Haberman
    (2021) estimate empirically: the percentage drop in the probability that an
    incident is followed by another within ``w`` days and ``distance`` feet.
    """
    with_arrest = near_repeat_risk(par, w, delays, distance).mean()
    without = float(near_repeat_risk(par, w, None, distance))
    return float(1.0 - with_arrest / without) if without > 0 else 0.0


def empirical_near_repeat(dat: Incidents, w: float, distance: float) -> dict:
    """The Wheeler-Riddell-Haberman statistic: share of incidents followed by another.

    An incident counts if another incident falls within ``w`` days after it and
    within ``distance`` of it, and it is counted only when it has the full ``w``
    days left inside the study window, so that arrested and spared incidents are
    compared on the same footing.
    """
    from scipy.spatial import cKDTree

    tree = cKDTree(np.column_stack([dat.x, dat.y]))
    has = np.zeros(dat.n, dtype=bool)
    for i in range(dat.n):
        hi = dat.t[i] + w
        if hi > dat.T:
            continue
        left, right = np.searchsorted(dat.t, [dat.t[i], hi], side="right")
        if right <= left:
            continue
        idx = [j for j in tree.query_ball_point([dat.x[i], dat.y[i]], distance)
               if left <= j < right]
        has[i] = bool(idx)
    ok = dat.t + w <= dat.T
    a = dat.arrested & ok
    b = ~dat.arrested & ok
    out = {
        "arrested": float(has[a].mean()) if a.any() else np.nan,
        "not_arrested": float(has[b].mean()) if b.any() else np.nan,
        "n_arrested": int(a.sum()), "n_not": int(b.sum()),
    }
    out["reduction"] = (1.0 - out["arrested"] / out["not_arrested"]
                        if out["not_arrested"] and np.isfinite(out["not_arrested"]) else np.nan)
    return out
