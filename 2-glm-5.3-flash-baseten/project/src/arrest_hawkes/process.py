"""Arrest-dampened self-exciting point process for crime series.

The model is a Hawkes-type point process (Mohler et al. 2011) over a grid of
``C`` cells, with a dampening term driven by arrests. Crimes arrive with
intensity

    lambda(t, c) = mu_c + alpha * beta * sum_{j: t_j < t}
                   exp(-beta * (t - t_j)) * K[c, c_j]
                   * (1 - kappa * 1{t > a_j})

where

- ``mu_c`` is the background (endemic) rate per cell per day,
- ``alpha`` is the expected number of offspring per crime absent arrest,
- ``beta`` is the decay rate of the exponential triggering kernel, per day,
- ``kappa`` in [0, 1] is the share of a crime's *remaining* triggering that
  its arrest removes,
- ``a_j`` is the arrest time of crime ``j`` (``np.inf`` when no arrest has
  happened), and
- ``K`` is a column-normalized Gaussian kernel over cells: the offspring of
  a crime in cell ``j`` land in cell ``c`` with probability ``K[c, j]``.

With ``kappa = 0`` this is the ordinary self-exciting process of
Mohler et al. (2011); with ``kappa = 1`` an arrest cuts the crime's
triggering off entirely. Intermediate ``kappa`` covers partial breaks in the
chain: not every arrest is of the offender who would have continued the
series, and co-offenders may remain at large.

If arrests arrive for an unresolved crime at constant hazard ``delta`` per
day (independent of everything else), the expected number of offspring per
crime is

    R = alpha * (1 - kappa * delta / (beta + delta)),

so the arrest dampening scales ``alpha`` down by the probability an arrest
lands before the triggering has decayed away. ``R`` is the quantity of
criminological interest: it is the reproduction number the model assigns to
a crime series, and the gap ``alpha - R`` is what arrests buy.

Time is continuous (days). The likelihood is exact: the spatial kernel's
columns sum to one and the temporal kernel is exponential, so the integral
of the triggering intensity has a closed form. Arrests after the end of the
observation window are right-censored and handled exactly.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Params:
    """Model parameters. ``delta`` (arrest hazard) is handled separately."""

    mu: np.ndarray   # (C,) background rate per cell per day
    alpha: float     # expected offspring per crime absent arrest
    beta: float      # exponential decay of triggering, per day
    kappa: float     # share of remaining triggering removed by an arrest
    sigma: float     # Gaussian spatial bandwidth, in cell units

    def delta_term(self, delta):
        """``delta / (beta + delta)``, the chance an arrest lands before decay."""
        return delta / (self.beta + delta)

    def r(self, delta):
        """Expected offspring per crime when arrests arrive at hazard ``delta``."""
        return self.alpha * (1.0 - self.kappa * self.delta_term(delta))


@dataclass
class Events:
    """Crime events and their arrest times.

    ``arrest`` holds the arrest time of each crime, or ``np.inf`` when no
    arrest was observed by the end of the window (right-censored). Times are
    days; ``cell`` indexes a grid of cells.
    """

    t: np.ndarray        # crime times, sorted ascending
    cell: np.ndarray     # crime cells, 0 .. C-1
    arrest: np.ndarray   # arrest times, np.inf where none observed

    def __len__(self):
        return len(self.t)

    @property
    def arrested(self):
        return np.isfinite(self.arrest)


def kernel_matrix(centroids, sigma, cut=4.0):
    """Column-normalized Gaussian kernel over cell centroids.

    Offspring of a crime in column ``j`` are distributed over cells with
    probabilities ``K[:, j]``; entries beyond ``cut * sigma`` are zeroed.
    """
    cent = np.asarray(centroids, dtype=float)
    d2 = ((cent[:, None, :] - cent[None, :, :]) ** 2).sum(-1)
    k = np.exp(-d2 / (2 * sigma ** 2))
    k[d2 > (cut * sigma) ** 2] = 0.0
    s = k.sum(axis=0, keepdims=True)
    s[s == 0] = 1.0
    return k / s


def _trunc_exp(rng, beta, span, n):
    """``n`` draws from an Exp(beta) truncated to (0, span); rejection sampling."""
    out = np.empty(n)
    todo = np.arange(n)
    while len(todo):
        u = rng.exponential(1 / beta, len(todo))
        keep = u < span
        out[todo[keep]] = u[keep]
        todo = todo[~keep]
    return out


def simulate(params, delta, T, centroids, rng, cap=200_000):
    """Simulate crimes and arrests on [0, T] by cluster (branching) construction.

    ``delta`` is the arrest hazard per day. Each crime draws an arrest time
    ``a ~ t + Exp(delta)`` at birth. Its offspring lags are drawn from the
    untruncated exponential; lags beyond the horizon ``T`` are dropped, which
    is exact for a process observed on [0, T] since an event after ``T``
    can only generate further events after ``T``. An offspring whose lag
    falls after its parent's arrest is removed with probability ``kappa``
    (its triggering is dampened at birth). Arrests are censored at ``T``.
    """
    rng = np.random.default_rng(rng)
    C = len(params.mu)
    K = kernel_matrix(centroids, params.sigma)
    p_cell = params.mu / params.mu.sum()

    t_l, c_l, a_l = [], [], []
    n_back = rng.poisson(params.mu.sum() * T)
    if n_back:
        bt = np.sort(rng.uniform(0.0, T, n_back))
        bc = rng.choice(C, n_back, p=p_cell)
        stack = list(zip(bt.tolist(), bc.tolist()))
    else:
        stack = []

    while stack:
        ti, ci = stack.pop()
        if len(t_l) >= cap:
            break
        ai = ti + rng.exponential(1 / delta)
        t_l.append(ti)
        c_l.append(ci)
        a_l.append(ai)
        span = T - ti
        if span <= 0:
            continue
        n_off = rng.poisson(params.alpha)
        if n_off == 0:
            continue
        lags = rng.exponential(1 / params.beta, n_off)
        keep = (lags < span) & (rng.random(n_off) >= params.kappa * (lags > ai - ti))
        lags = lags[keep]
        if len(lags) == 0:
            continue
        cells = rng.choice(C, len(lags), p=K[:, ci])
        stack.extend(zip((ti + lags).tolist(), cells.tolist()))

    t = np.asarray(t_l, dtype=float)
    cell = np.asarray(c_l, dtype=int)
    arrest = np.asarray(a_l, dtype=float)
    o = np.argsort(t, kind="stable")
    arrest = np.where(arrest[o] <= T, arrest[o], np.inf)
    return Events(t[o], cell[o], arrest)


def trigger_weights(events, params, K, T, cutoff=None):
    """Triggering part of the intensity at each observed crime.

    ``w[i] = lambda(t_i, c_i) - mu[c_i]``: what earlier crimes, through their
    still-active parts, contribute at crime ``i``'s time and cell. Computed
    event by event over the window of earlier crimes whose kernel weight
    still matters (``exp(-beta * cutoff)`` is negligible), so no ``n * n``
    array is ever formed.
    """
    t, cell = events.t, events.cell
    a = np.minimum(events.arrest, T)
    if cutoff is None:
        cutoff = 30.0 / params.beta        # exp(-30) ~ 1e-13
    n = len(t)
    start = np.searchsorted(t, t - cutoff, side="left")
    w = np.zeros(n)
    for i in range(n):
        lo = start[i]
        if lo >= i:
            continue
        dt = t[i] - t[lo:i]
        damp = np.where(t[lo:i] > a[lo:i], 1.0 - params.kappa, 1.0)
        w[i] = params.alpha * params.beta * (
            np.exp(-params.beta * dt) * damp * K[cell[i], cell[lo:i]]
        ).sum()
    return w


def _G(events, params, x):
    """Cumulative expected triggering over cells on (0, x], all parents.

    ``G(0) = 0``; the expected number of triggered crimes in a window
    ``(lo, hi)`` is ``G(hi) - G(lo)``. Uses that the spatial kernel's
    columns sum to one, so each parent contributes ``alpha`` times a
    one-dimensional time integral.
    """
    m = events.t < x
    if not m.any():
        return 0.0
    t = events.t[m]
    aa = np.minimum(events.arrest[m], x)
    e1 = np.exp(-params.beta * (aa - t))
    e2 = np.exp(-params.beta * (x - t))
    val = (1 - e1) + (1 - params.kappa) * (e1 - e2)
    return params.alpha * val.sum()


def excitation_integral(events, params, T):
    """Integral of the triggering intensity over all cells on (0, T)."""
    return _G(events, params, T)


def active_time(events, T):
    """Total crime-days of exposure for the arrest process on [0, T]."""
    return float((np.minimum(events.arrest, T) - events.t).clip(min=0).sum())


def loglik(events, params, delta, T, centroids, arrest_term=True, parts=False):
    """Log likelihood of the crimes and the observed arrests (up to a constant).

    The arrest part treats arrests as an exponential clock running on each
    unresolved crime: ``n_arrests * log(delta) - delta * exposure``. With
    ``arrest_term=False`` (or ``kappa = 0``) this is the plain Hawkes
    likelihood for the crimes alone.
    """
    K = kernel_matrix(centroids, params.sigma)
    w = trigger_weights(events, params, K, T)
    lam = np.maximum(params.mu[events.cell] + w, 1e-12)
    ll_c = float(np.log(lam).sum() - T * params.mu.sum() - _G(events, params, T))
    out = ll_c
    if arrest_term and params.kappa > 0:
        nar = int((events.arrest <= T).sum())
        if nar:
            out += nar * np.log(delta) - delta * active_time(events, T)
    return (out, ll_c) if parts else out


def expected_counts(events, params, edges, mu=None):
    """Expected number of crimes (all cells) in each window between ``edges``.

    Exact for any windowing, including windows after the observation period
    (a forecast), since ``G`` is a cumulative function.
    """
    mu = params.mu if mu is None else mu
    edges = np.asarray(edges, dtype=float)
    g = np.array([_G(events, params, x) for x in edges])
    return np.diff(edges) * mu.sum() + np.diff(g)


def prevented_cumulative(events, params, horizons):
    """Expected crimes the observed arrests prevented, by each horizon.

    First-order counterfactual: the integral over cells and time of the gap
    between the fitted intensity with the observed arrests and the same fit
    with no dampening (kappa = 0):

        kappa * alpha * sum_j exp(-beta (a_j - t_j)) (1 - exp(-beta (m - a_j)))

    over crimes ``j`` arrested by ``m``. This counts triggered crimes the
    arrests removed directly; crimes those would have triggered are not
    counted (see the paper for the cascade adjustment).
    """
    horizons = np.atleast_1d(np.asarray(horizons, dtype=float))
    t, a = events.t, events.arrest
    ok = np.isfinite(a) & (a <= horizons.max())
    tt, aa = t[ok], a[ok]
    out = np.empty(len(horizons))
    for k, m in enumerate(horizons):
        sel = aa <= m
        if not sel.any():
            out[k] = 0.0
            continue
        v = np.exp(-params.beta * (aa[sel] - tt[sel]))
        v = v * (1 - np.exp(-params.beta * (m - aa[sel])))
        out[k] = params.kappa * params.alpha * v.sum()
    return out