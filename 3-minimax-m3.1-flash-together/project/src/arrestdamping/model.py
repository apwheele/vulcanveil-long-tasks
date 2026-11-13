"""Spatial and temporal kernels for a crime model with arrest damping.

The model is a marked, space-time point process on a daily grid. For crime
type ``k``, grid cell ``g`` and day ``d`` the conditional intensity is

    lambda_k(d, g) = mu_k(d, g) * exp(beta_e * Phi_k(d, g) - beta_a * Psi_k(d, g)),

where ``Phi`` is self-excitation from earlier crimes of the same type and
``Psi`` is damping from arrests that have already happened. Both histories
are sums of an exponential decay in time and an exponential decay in
distance:

    Phi_k(d, g) = sum_{i: k_i = k, t_i < d} exp(-w_e (d - t_i)) exp(-gamma_e dist(g, g_i))
    Psi_k(d, g) = sum_{i: k_i = k, a_i < d} exp(-w_a (d - a_i)) exp(-gamma_a dist(g, g_i))

The amplitudes ``beta_e`` and ``beta_a`` are on the log scale, so one
recent crime one cell over multiplies the expected count by
``exp(beta_e * exp(-w_e))`` and one recent arrest multiplies it by
``exp(-beta_a * exp(-w_a))``.

Timing is the point of the exercise. An arrest cannot damp crime before it
happens, and an arrest happens after the crime. The ``deferred`` variant
starts the arrest's effect the day after the arrest, which is what the data
support. The ``immediate`` variant starts it at the crime's own day, which
is the error an analyst makes by treating an arrest as if it were a
covariate recorded with the crime.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

VARIANTS = ("deferred", "immediate", "none")


@dataclass(frozen=True)
class TypeParams:
    """Kernel parameters for one crime type.

    ``exc_*`` set the self-excitation kernel and ``arr_*`` the arrest
    damping kernel. The amplitudes are on the log scale; the rates are
    exponential decay rates per day and the gammas are exponential decay
    rates per distance unit (kilometres in the simulations).
    """

    exc_amp: float = 0.015
    exc_rate: float = 0.15
    exc_gamma: float = 3.0
    arr_amp: float = 0.006
    arr_rate: float = 0.05
    arr_gamma: float = 1.5

    def as_dict(self) -> dict:
        return {
            "exc_amp": self.exc_amp,
            "exc_rate": self.exc_rate,
            "exc_gamma": self.exc_gamma,
            "arr_amp": self.arr_amp,
            "arr_rate": self.arr_rate,
            "arr_gamma": self.arr_gamma,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TypeParams":
        names = set(cls.__dataclass_fields__)
        return cls(**{k: float(v) for k, v in d.items() if k in names})


@dataclass
class EventData:
    """A flat event table plus the grid it lives on.

    ``cell`` and ``day`` give the event's grid cell and day. ``arrested`` is
    a boolean and ``arrest_day`` the day of the arrest, which may fall past
    the end of the study window: an arrest that happens after the window
    closes cannot damp anything inside it.
    """

    grid: np.ndarray
    cell: np.ndarray
    day: np.ndarray
    typ: np.ndarray
    arrested: np.ndarray
    arrest_day: np.ndarray
    n_days: int
    type_names: list
    days: pd.DatetimeIndex | None = None
    _counts: np.ndarray | None = field(default=None, repr=False)
    _dist: np.ndarray | None = field(default=None, repr=False)

    @property
    def n_events(self) -> int:
        return int(self.cell.size)

    @property
    def n_cells(self) -> int:
        return int(self.grid.shape[0])

    @property
    def n_types(self) -> int:
        return len(self.type_names)

    @property
    def dist(self) -> np.ndarray:
        """Pairwise distance between grid cells."""
        if self._dist is None:
            self._dist = distance_matrix(self.grid)
        return self._dist

    @property
    def counts(self) -> np.ndarray:
        """Event counts as a (types, cells, days) array."""
        if self._counts is None:
            self._counts = counts_array(self)
        return self._counts

    def reset_cache(self) -> None:
        self._counts = None
        self._dist = None


def distance_matrix(grid: np.ndarray) -> np.ndarray:
    """Pairwise distance between grid points."""
    diff = grid[:, None, :] - grid[None, :, :]
    return np.sqrt((diff ** 2).sum(axis=-1))


def spatial_kernel(dist: np.ndarray, gamma: float) -> np.ndarray:
    """Exponential decay in distance, 1 on the diagonal."""
    return np.exp(-gamma * dist)


def tail_matrix(times: np.ndarray, n_days: int, rate: float) -> np.ndarray:
    """Exponential decay from each event to each day, zero up to and including it.

    The result is an ``(n_events, n_days)`` matrix: an event on day ``t``
    contributes ``exp(-rate * (d - t))`` on day ``d`` and nothing on days up
    to and including ``t``. That "from the next day on" rule is what lets a
    daily model avoid having to order events within a day.
    """
    times = np.asarray(times, dtype=float)
    lags = np.arange(n_days)[None, :] - times[:, None]
    return np.where(lags > 0, np.exp(-rate * np.maximum(lags, 0.0)), 0.0)


def aggregate_cells(tails: np.ndarray, cells: np.ndarray, n_cells: int) -> np.ndarray:
    """Sum event contributions by grid cell."""
    out = np.zeros((n_cells, tails.shape[1]))
    np.add.at(out, cells, tails)
    return out


def counts_array(ev: EventData) -> np.ndarray:
    """Event counts as a (types, cells, days) array."""
    out = np.zeros((ev.n_types, ev.n_cells, ev.n_days))
    np.add.at(out, (ev.typ, ev.cell, ev.day), 1.0)
    return out


def histories(ev: EventData, params: list, variant: str = "deferred"):
    """The excitation and arrest-damping histories, as (types, cells, days) arrays.

    ``params`` is a list of :class:`TypeParams`, one per type. With
    ``variant="none"`` the arrest term is dropped; with ``variant="immediate"``
    the arrest's effect starts at the crime's own day instead of the day
    after the arrest.
    """
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}, expected one of {VARIANTS}")
    K, G, D = ev.n_types, ev.n_cells, ev.n_days
    dist = ev.dist
    phi = np.zeros((K, G, D))
    psi = np.zeros((K, G, D))
    for k in range(K):
        p = params[k]
        sel = ev.typ == k
        if sel.any():
            tails = tail_matrix(ev.day[sel], D, p.exc_rate)
            W = spatial_kernel(dist, p.exc_gamma)
            phi[k] = W @ aggregate_cells(tails, ev.cell[sel], G)
        if variant == "none":
            continue
        sel = (ev.typ == k) & ev.arrested
        if not sel.any():
            continue
        times = ev.day[sel] if variant == "immediate" else ev.arrest_day[sel]
        keep = (times >= 0) & (times < D)
        if not keep.any():
            continue
        tails = tail_matrix(times[keep], D, p.arr_rate)
        W = spatial_kernel(dist, p.arr_gamma)
        psi[k] = W @ aggregate_cells(tails, ev.cell[sel][keep], G)
    return phi, psi


def kernel_mass(grid: np.ndarray, gamma: float, rate: float) -> float:
    """The multiplier from one event to its expected number of offspring.

    One event adds ``exp(-rate * lag) * exp(-gamma * dist)`` to the history
    of every cell. Summing that over future days and over cells gives the
    expected number of crimes one crime causes, per unit of amplitude.
    """
    dist = distance_matrix(grid)
    spatial = float(np.exp(-gamma * dist).sum(axis=1).mean())
    temporal = float(1.0 / np.expm1(rate))
    return spatial * temporal


def intensity(mu: np.ndarray, phi: np.ndarray, psi: np.ndarray,
              beta_e: float, beta_a: float) -> np.ndarray:
    """Conditional intensity from a background and the two histories."""
    return mu * np.exp(np.clip(beta_e * phi - beta_a * psi, -30.0, 30.0))
