"""Simulate crime worlds with self-excitation and arrest damping.

The generator follows the model in :mod:`arrestdamping.model` day by day.
An event's trigger acts from the following day onward, and so does an
arrest's damping. Arrests are drawn per event with a police "attention"
factor that drifts over time, and the arrest happens some days after the
crime. That delay is the whole reason the arrest term cannot be treated as
another covariate recorded with the crime.

The arrest is assumed to act at the location of the crime it cleared, not
at the place the arrest happened. Police data rarely record where a
suspect was taken into custody in a way that describes the place the
crime pattern would have continued, so the arrest is attached to the
crime's own location through the incident or case number.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .model import EventData, TypeParams, distance_matrix, spatial_kernel

# Parameters for the two illustrative crime types. The amplitudes are set so
# that the branching ratio (crimes caused by one crime) is about 0.35 for
# shootings and 0.25 for vehicle break-ins, and one arrest removes about
# 0.8 and 1.2 further crimes respectively.
SCENARIOS = {
    "shooting": dict(
        name="shooting",
        base_rate=0.020,
        exc_amp=0.0149,
        exc_rate=0.15,
        exc_gamma=3.0,
        arr_amp=0.0034,
        arr_rate=0.05,
        arr_gamma=1.5,
        arrest_prob=0.12,
        delay_mean=2.5,
        field_scale=3.0,
        field_sd=0.90,
    ),
    "vehicle": dict(
        name="vehicle break-in",
        base_rate=0.050,
        exc_amp=0.00113,
        exc_rate=0.08,
        exc_gamma=1.2,
        arr_amp=0.00090,
        arr_rate=0.03,
        arr_gamma=0.8,
        arrest_prob=0.18,
        delay_mean=1.5,
        field_scale=4.0,
        field_sd=0.90,
    ),
}


@dataclass
class World:
    """A simulated world: events, arrests, the true background and the truth."""

    grid: np.ndarray
    days: pd.DatetimeIndex
    type_names: list
    cell: np.ndarray
    day: np.ndarray
    typ: np.ndarray
    arrested: np.ndarray
    arrest_day: np.ndarray
    baseline: np.ndarray
    truth: list
    prevented_true: np.ndarray
    attention: np.ndarray
    n_arrests: np.ndarray

    @property
    def n_types(self) -> int:
        return len(self.type_names)

    def events(self) -> pd.DataFrame:
        """One row per event, with the arrest date where there is one."""
        n = self.cell.size
        arrest_dates = np.full(n, np.datetime64("NaT"), dtype="datetime64[ns]")
        seen = self.arrested & (self.arrest_day >= 0)
        if seen.any():
            aday = np.clip(self.arrest_day[seen], 0, len(self.days) - 1)
            arrest_dates[seen] = self.days.to_numpy()[aday]
        return pd.DataFrame(
            {
                "event_id": np.arange(n),
                "type": [self.type_names[k] for k in self.typ],
                "cell": self.cell,
                "date": self.days.to_numpy()[self.day],
                "arrested": self.arrested,
                "arrest_date": arrest_dates,
                "arrest_lag_days": np.where(self.arrested, self.arrest_day - self.day, -1),
            }
        )

    def to_event_data(self) -> EventData:
        """The world as the flat event table the estimator takes."""
        return EventData(
            grid=self.grid,
            cell=self.cell,
            day=self.day,
            typ=self.typ,
            arrested=self.arrested,
            arrest_day=self.arrest_day,
            n_days=len(self.days),
            type_names=list(self.type_names),
            days=self.days,
        )


def smooth_field(rng: np.random.Generator, nr: int, nc: int, scale: float) -> np.ndarray:
    """A standardized Gaussian random field on a grid, flattened."""
    from scipy.ndimage import gaussian_filter

    f = gaussian_filter(rng.standard_normal((nr, nc)), sigma=scale, mode="wrap")
    f = (f - f.mean()) / f.std()
    return f.ravel()


def police_attention(rng: np.random.Generator, n_days: int, rho: float = 0.97,
                      sd: float = 0.25, base: float = 1.0) -> np.ndarray:
    """A slowly drifting multiplier on the arrest probability."""
    x = np.zeros(n_days)
    e = rng.normal(0.0, sd * np.sqrt(1.0 - rho ** 2), size=n_days)
    for d in range(1, n_days):
        x[d] = rho * x[d - 1] + e[d]
    return base * np.exp(x)


def make_grid(n_side: int, spacing: float = 0.5) -> np.ndarray:
    """Cell centers of a square grid. Spacing is in kilometres."""
    rr, cc = np.divmod(np.arange(n_side * n_side), n_side)
    return np.column_stack([cc * spacing + spacing / 2, rr * spacing + spacing / 2]).astype(float)


def build_specs(scenario: str, rng: np.random.Generator, n_side: int = 12,
                spacing: float = 0.5, types: tuple = ("shooting", "vehicle")):
    """Parameter sets and grid for one or more crime types.

    Each type gets its own spatially smooth log-rate field, so the hot spots
    are not in the same place.
    """
    grid = make_grid(n_side, spacing)
    specs = []
    for key in types:
        s = dict(SCENARIOS[key])
        field = s.pop("field_sd") * smooth_field(rng, n_side, n_side, s.pop("field_scale"))
        specs.append({**s, "field": field})
    return grid, specs


def simulate_world(rng: np.random.Generator, grid: np.ndarray, specs: list,
                   n_days: int = 365, start: str = "2023-01-01",
                   weekday_effects: list | None = None,
                   attention: np.ndarray | None = None) -> World:
    """Simulate one world with several crime types.

    Each entry of ``specs`` carries the keys ``name``, ``base_rate``,
    ``field`` (log-rates), ``exc_amp``, ``exc_rate``, ``exc_gamma``,
    ``arr_amp``, ``arr_rate``, ``arr_gamma``, ``arrest_prob`` and
    ``delay_mean``.
    """
    days = pd.date_range(start, periods=n_days, freq="D")
    dow = days.dayofweek.to_numpy()
    K = len(specs)
    G = grid.shape[0]
    dist = distance_matrix(grid)
    if attention is None:
        attention = police_attention(rng, n_days)

    baseline = np.zeros((K, G, n_days))
    for k, spec in enumerate(specs):
        we = np.zeros(n_days)
        if weekday_effects is not None:
            we = np.asarray(weekday_effects[k])[dow]
        base = np.exp(np.asarray(spec["field"], dtype=float)) * spec["base_rate"]
        baseline[k] = base * np.exp(we)[None, :]

    keys = ("exc_amp", "exc_rate", "exc_gamma", "arr_amp", "arr_rate", "arr_gamma")
    truth = [TypeParams.from_dict({k: spec[k] for k in keys}) for spec in specs]
    W_exc = [spatial_kernel(dist, t.exc_gamma) for t in truth]
    W_arr = [spatial_kernel(dist, t.arr_gamma) for t in truth]

    exc_state = np.zeros((K, G))
    inh_state = np.zeros((K, G))
    pending: dict[int, list] = {}

    cells: list[int] = []
    day: list[int] = []
    typ: list[int] = []
    arrested: list[bool] = []
    arrest_day: list[int] = []
    prevented = np.zeros(K)
    n_arrests = np.zeros(K, dtype=int)

    for d in range(n_days):
        # Decay the two histories, then let today's arrests start working.
        for k in range(K):
            exc_state[k] *= np.exp(-truth[k].exc_rate)
            inh_state[k] *= np.exp(-truth[k].arr_rate)
        for k, g in pending.pop(d, ()):
            inh_state[k][g] += 1.0

        for k, spec in enumerate(specs):
            phi = W_exc[k] @ exc_state[k]
            psi = W_arr[k] @ inh_state[k]
            lam = baseline[k, :, d] * np.exp(truth[k].exc_amp * phi - truth[k].arr_amp * psi)
            lam_nodamp = baseline[k, :, d] * np.exp(truth[k].exc_amp * phi)
            prevented[k] += float((lam_nodamp - lam).sum())
            counts = rng.poisson(lam)
            nz = np.flatnonzero(counts)
            if nz.size == 0:
                continue
            n = int(counts.sum())
            exc_state[k] += counts
            cells.extend(nz.tolist())
            day.extend([d] * n)
            typ.extend([k] * n)
            p = min(0.95, spec["arrest_prob"] * attention[d])
            hit = rng.random(n) < p
            delays = rng.geometric(1.0 / max(spec["delay_mean"], 1e-6), size=n)
            for j in range(n):
                if hit[j]:
                    a = d + int(delays[j])
                    arrested.append(True)
                    arrest_day.append(a)
                    n_arrests[k] += 1
                    if a < n_days:
                        pending.setdefault(a, []).append((k, int(nz[j])))
                else:
                    arrested.append(False)
                    arrest_day.append(-1)

    return World(
        grid=grid,
        days=days,
        type_names=[s["name"] for s in specs],
        cell=np.asarray(cells, dtype=int),
        day=np.asarray(day, dtype=int),
        typ=np.asarray(typ, dtype=int),
        arrested=np.asarray(arrested, dtype=bool),
        arrest_day=np.asarray(arrrest_day_safe(arrest_day), dtype=int),
        baseline=baseline,
        truth=truth,
        prevented_true=prevented,
        attention=attention,
        n_arrests=n_arrests,
    )


def arrest_day_safe(arrest_day: list) -> list:
    """Arrest days as a list, with -1 for events that were never arrested."""
    return list(arrest_day)


def simulate_process(rng: np.random.Generator, grid: np.ndarray, background: np.ndarray,
                     beta_e: float, beta_a: float, exc_rate: float, exc_gamma: float,
                     arr_rate: float, arr_gamma: float, n_days: int,
                     arrest_cells=None, arrest_days=None, use_arrests: bool = True,
                     spatial: np.ndarray | None = None) -> np.ndarray:
    """Simulate the crime process day by day with a fixed arrest schedule.

    ``background`` is a (cells, days) array of expected counts with no
    triggering and no arrests. The arrest schedule is a list of cells and
    days; with ``use_arrests=False`` the arrests are ignored, which gives
    the counterfactual world where the arrest never happened.
    """
    G = grid.shape[0]
    if spatial is None:
        spatial = distance_matrix(grid)
    W_e = spatial_kernel(spatial, exc_gamma)
    W_a = spatial_kernel(spatial, arr_gamma)
    state = np.zeros(G)
    inh = np.zeros(G)
    pending: dict[int, list] = {}
    if arrest_cells is not None:
        for c, d in zip(arrest_cells, arrest_days):
            if 0 <= d < n_days:
                pending.setdefault(int(d), []).append(int(c))
    counts = np.zeros((G, n_days), dtype=np.int64)
    for d in range(n_days):
        state *= np.exp(-exc_rate)
        inh *= np.exp(-arr_rate)
        for c in pending.pop(d, ()):
            inh[c] += 1.0
        phi = W_e @ state
        psi = W_a @ inh if use_arrests else np.zeros(G)
        lam = background[:, d] * np.exp(np.clip(beta_e * phi - beta_a * psi, -30.0, 30.0))
        n = rng.poisson(lam)
        counts[:, d] = n
        state += n
    return counts
