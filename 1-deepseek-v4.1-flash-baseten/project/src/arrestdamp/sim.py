"""Synthetic arrest-linked crime series from the dampened self-exciting model.

The generator is a branching process (an immigration-branching representation of
the Hawkes process), not an acceptance-rejection simulation of the intensity, so
it draws each event's descendants directly:

* ``B ~ Poisson(mu T)`` background events, uniformly in time and placed in unit
  ``u`` with probability ``offset[u]``;
* each event draws an arrest lag ``L`` (lognormal, or ``inf`` when the incident
  is never cleared), and then two Poisson counts of would-be descendants:

      before the arrest:  Poisson(n * (1 - exp(-beta L)))
      after the arrest:   Poisson(n * (1 - rho) * exp(-beta L))

  with delays exponential, so the expected number of realised descendants is
  ``n (1 - rho exp(-beta L))`` -- exactly the branching ratio implied by the
  conditional intensity in :mod:`arrestdamp.model`.  ``rho > 0`` thins the
  descendants that would have happened after the arrest; ``rho < 0`` multiplies
  them, which is the retaliation case.

Descendants land in unit ``v`` with probability ``w(u, v)``, the same
row-normalised exponential kernel the estimator uses, so the simulated and
estimated models agree by construction and the exercise measures the estimator,
not a mismatch.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import gaussian_filter

from arrestdamp.model import CrimeData, Params, spatial_weights


@dataclass
class World:
    """A study area: unit centres, background exposure and the spatial kernel."""

    nr: int
    nc: int
    xy: np.ndarray       # (K, 2) unit centres, in metres
    offset: np.ndarray   # (K,) background exposure, sums to one
    kernel: np.ndarray   # (K, K) row-normalised spatial weights
    _cum: np.ndarray     # (K, K) cumulative rows of ``kernel``, for sampling

    @property
    def n_units(self) -> int:
        return len(self.offset)

    def sample_units(self, rng: np.random.Generator, from_units: np.ndarray) -> np.ndarray:
        """Draw one destination unit for each entry of ``from_units``."""
        u = rng.random(len(from_units))
        pick = np.empty(len(from_units), dtype=int)
        for k, (src, q) in enumerate(zip(from_units, u)):
            pick[k] = int(np.searchsorted(self._cum[src], q))
        return np.minimum(pick, self.n_units - 1)


def grid_world(rng: np.random.Generator, nr: int = 20, nc: int = 20, cell: float = 500.0,
               phi: float = 600.0, hotspot_sd: float = 1.1, hotspot_scale: float = 3.0) -> World:
    """A square city of ``nr`` by ``nc`` cells with a smooth background hot spot field.

    ``cell`` is the cell size in metres, ``phi`` the spatial scale of the kernel
    in metres, and ``hotspot_sd`` / ``hotspot_scale`` set how uneven the
    background exposure is and over what distance it varies.
    """
    rr, cc = np.divmod(np.arange(nr * nc), nc)
    xy = np.column_stack([cc * cell + cell / 2.0, (nr - 1 - rr) * cell + cell / 2.0]).astype(float)
    field = gaussian_filter(rng.standard_normal((nr, nc)), sigma=hotspot_scale, mode="wrap")
    field = hotspot_sd * (field - field.mean()) / field.std()
    offset = np.exp(field.ravel())
    offset /= offset.sum()
    kernel = spatial_weights(phi, xy)
    return World(nr=nr, nc=nc, xy=xy, offset=offset, kernel=kernel, _cum=np.cumsum(kernel, axis=1))


@dataclass
class Truth:
    """The parameters a dataset was generated from, and the quantities to recover."""

    n: float
    beta: float
    rho: float
    phi: float
    mu: float
    clearance: float
    lag_median: float
    lag_sigma: float
    retention: float = np.nan
    r_eff: float = np.nan
    prevented_total: float = np.nan
    prevented_per_arrest: float = np.nan

    def params(self) -> Params:
        return Params(mu=self.mu, alpha=self.n * self.beta, beta=self.beta, rho=self.rho, phi=self.phi)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in
                ("n", "beta", "rho", "phi", "mu", "clearance", "lag_median", "lag_sigma",
                 "retention", "r_eff", "prevented_total", "prevented_per_arrest")}


def simulate(rng: np.random.Generator, world: World, truth: Truth, T: float = 730.0,
             max_events: int = 200_000) -> CrimeData:
    """Draw one arrest-linked series from the dampened self-exciting model."""
    n, beta, rho = truth.n, truth.beta, truth.rho
    if n >= 1:
        raise ValueError("the branching ratio n must be below 1 to simulate a stationary series")
    if rho > 1:
        raise ValueError("rho above 1 would make the dampened intensity negative")

    n_bg = rng.poisson(truth.mu * T)
    t = list(rng.uniform(0.0, T, size=n_bg))
    u = list(world.sample_units(rng, np.full(n_bg, -1)))  # placeholder, replaced below
    u = list(rng.choice(world.n_units, size=n_bg, p=world.offset))
    a = [np.inf] * n_bg

    i = 0
    while i < len(t):
        lag = (rng.lognormal(np.log(truth.lag_median), truth.lag_sigma)
               if rng.random() < truth.clearance else np.inf)
        if np.isfinite(lag):
            arr = t[i] + lag
            a[i] = arr if arr <= T else np.inf   # an arrest after the window is not observed
        # would-be descendants before and after the arrest
        p_before = 1.0 if not np.isfinite(lag) else -np.expm1(-beta * lag)
        share_after = 0.0 if not np.isfinite(lag) else np.exp(-beta * lag)
        m_before = n * p_before
        m_after = max(1.0 - rho, 0.0) * n * share_after
        k_before = rng.poisson(m_before)
        k_after = rng.poisson(m_after)
        if k_before:
            # exponential delays, truncated to fall before the arrest
            q = 1.0 - np.exp(-beta * lag)
            s = -np.log(1.0 - rng.random(k_before) * q) / beta
            t.extend(t[i] + s)
            u.extend(world.sample_units(rng, np.full(k_before, u[i])))
            a.extend([np.inf] * k_before)
        if k_after:
            s = lag - np.log(rng.random(k_after)) / beta   # memoryless: restart at the arrest
            t.extend(t[i] + s)
            u.extend(world.sample_units(rng, np.full(k_after, u[i])))
            a.extend([np.inf] * k_after)
        i += 1
        if len(t) > max_events:  # pragma: no cover - guards a mis-specified supercritical world
            raise RuntimeError("the simulated process appears supercritical")

    t_arr = np.asarray(t, dtype=float)
    u_arr = np.asarray(u, dtype=int)
    a_arr = np.asarray(a, dtype=float)
    keep = t_arr < T   # a descendant can land after the window closes
    t_arr, u_arr, a_arr = t_arr[keep], u_arr[keep], a_arr[keep]
    a_arr = np.where((a_arr <= T), a_arr, np.inf)
    order = np.argsort(t_arr, kind="stable")
    data = CrimeData(t=t_arr[order], unit=u_arr[order], a=a_arr[order], xy=world.xy, T=T,
                     offset=world.offset)
    _fill_truth(data, truth)
    return data


def _fill_truth(data: CrimeData, truth: Truth) -> None:
    """Record the retention and the prevented counts implied by the truth."""
    lags = data.lags()
    retention = float(np.exp(-truth.beta * lags).sum()) / data.n_events if data.n_events else 0.0
    r_eff = truth.n * (1.0 - truth.rho * retention)
    truth.retention = retention
    truth.r_eff = r_eff
    if truth.n < 1 and r_eff < 1:
        truth.prevented_total = float(truth.mu * data.T * (1.0 / (1.0 - truth.n) - 1.0 / (1.0 - r_eff)))
    else:
        truth.prevented_total = np.nan
    truth.prevented_per_arrest = (float(np.mean(truth.rho * truth.n * np.exp(-truth.beta * lags) / (1.0 - truth.n)))
                                 if len(lags) else np.nan)


# Calibrations used in the paper.  They are hypothetical, not estimated: a
# target that the literature suggests and that the data could plausibly show.

VEHICLE = dict(n=0.60, beta=1 / 9.0, rho=0.85, phi=700.0, mu=2.2, clearance=0.25,
               lag_median=2.0, lag_sigma=1.4)
SHOOTING = dict(n=0.55, beta=1 / 21.0, rho=-0.35, phi=900.0, mu=0.35, clearance=0.45,
                lag_median=21.0, lag_sigma=0.9)


def demo_truth(kind: str) -> Truth:
    """The calibration for one of the paper's two demonstrations."""
    spec = {"vehicle": VEHICLE, "shooting": SHOOTING}[kind]
    return Truth(**spec)
