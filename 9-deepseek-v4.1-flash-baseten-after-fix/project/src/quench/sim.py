"""Simulate arrest-quenched crime, and the counterfactual with the quench off.

The simulator is an exact Ogata thinning sampler for the intensity in
``quench.model``: between events the integrated rate only falls, so the rate at
the last event bounds it, and a candidate is kept with probability equal to the
ratio. Each accepted incident immediately draws its arrest delay, which is a
mark of the process: the quench at a later time depends on the draw, never on
what happens afterwards.

Drawing the delay at the birth of the incident is what makes the quench real.
An earlier version of this module drew the whole delay vector after the loop
had finished, so every source ran at full strength throughout and the simulated
worlds contained no quench at all; a fit to those worlds correctly returned
``rho = 0``, which is how the bug was caught.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .model import Incidents, Params, rect_mass

#: One neighbourhood's worth of shootings: mostly quick clearances, a fifth of
#: incidents never cleared, and a branching ratio around a half.
BASE = dict(alpha=0.45, beta=1.0 / 21.0, sigma=700.0, side=30000.0, T=730.0,
            bg_per_day=0.60, p_arrest=0.40, quick_share=0.55, quick_mean=1.5,
            median_delay=30.0, sdlog=1.0)

#: Car break-ins: faster chains, a wider area, and clearance is rare and slow.
VEHICLE = dict(BASE, alpha=0.50, beta=1.0 / 10.0, sigma=1500.0,
               bg_per_day=0.50, p_arrest=0.08, quick_share=0.20, quick_mean=3.0,
               median_delay=90.0, sdlog=1.2)

SCENARIOS = {
    "quench": dict(BASE, rho=0.7),
    "null": dict(BASE, rho=0.0),
    "backlash": dict(BASE, rho=-0.4),
    "vehicle": dict(VEHICLE, rho=0.6),
}

LABELS = {
    "quench": "Shootings, arrests break the chain",
    "null": "Shootings, arrests do nothing",
    "backlash": "Shootings, arrests escalate (retaliation)",
    "vehicle": "Car break-ins, rare slow clearance",
}

DELAY_KEYS = ("quick_share", "quick_mean", "median_delay", "sdlog")


def one_delay(rng: np.random.Generator, p_arrest: float, quick_share: float = 0.55,
              quick_mean: float = 1.5, median_delay: float = 30.0,
              sdlog: float = 1.0) -> float:
    """A single incident's arrest delay in days, ``inf`` if none is made.

    A share ``quick_share`` is cleared almost at once (caught on the scene, a
    witness names the offender); the rest follow a lognormal. Delays longer than
    a year are cut at a year.
    """
    if rng.random() >= p_arrest:
        return np.inf
    if rng.random() < quick_share:
        d = rng.exponential(quick_mean)
    else:
        d = rng.lognormal(np.log(median_delay), sdlog)
    return float(min(d, 365.0))


def arrest_delays(rng: np.random.Generator, n: int, p_arrest: float,
                  quick_share: float = 0.55, quick_mean: float = 1.5,
                  median_delay: float = 30.0, sdlog: float = 1.0) -> np.ndarray:
    """Arrest delays for ``n`` incidents drawn one at a time, as in the process."""
    return np.array([one_delay(rng, p_arrest, quick_share, quick_mean, median_delay, sdlog)
                     for _ in range(n)], dtype=float)


@dataclass
class World:
    """A simulated neighbourhood: the incidents and what generated them."""

    dat: Incidents
    par: Params
    spec: dict
    meta: dict = field(default_factory=dict)

    @property
    def n(self) -> int:
        return self.dat.n


def simulate(par: Params, side: float, T: float, p_arrest: float,
             rng: np.random.Generator, delay_kw: dict | None = None,
             max_events: int = 20000) -> Incidents:
    """Draw one region's crime, with each incident's arrest delay as a mark."""
    delay_kw = {} if delay_kw is None else dict(delay_kw)
    area = side ** 2
    t = np.empty(0)
    xs = np.empty(0)
    ys = np.empty(0)
    delay = np.empty(0)
    lam_bar = par.mu * area     # integrated rate at the start: background only
    now = 0.0
    while now < T and t.size < max_events:
        cand = now + rng.exponential(1.0 / lam_bar)
        if cand > T:
            break
        dt = cand - t
        alive = dt > 0.0
        # the share of each source's trigger still standing at the candidate time
        kap = np.where(np.isfinite(delay) & (delay <= dt), 1.0 - par.rho, 1.0)
        w = par.alpha * par.beta * np.exp(-par.beta * dt) * kap * alive
        lam = par.mu * area + w.sum()
        if rng.random() * lam_bar <= lam:
            if rng.random() * lam <= par.mu * area:
                sx, sy = rng.random() * side, rng.random() * side
            else:
                j = int(rng.choice(t.size, p=w / w.sum()))
                for _ in range(1000):
                    sx = rng.normal(xs[j], par.sigma)
                    sy = rng.normal(ys[j], par.sigma)
                    if 0.0 <= sx <= side and 0.0 <= sy <= side:
                        break
                else:  # pragma: no cover - would need a source far outside
                    sx = min(max(sx, 0.0), side)
                    sy = min(max(sy, 0.0), side)
            t = np.append(t, cand)
            xs = np.append(xs, sx)
            ys = np.append(ys, sy)
            # the mark is drawn now, at birth, and never revised afterwards
            delay = np.append(delay, one_delay(rng, p_arrest, **delay_kw))
            m = float(rect_mass(np.array([sx]), np.array([sy]), par.sigma, side)[0])
            lam_bar = lam + par.alpha * par.beta * m
            now = cand
    # an arrest after the window ends is censored: it never quenches inside it
    delay = np.where(np.isfinite(delay) & (t + delay > T), np.inf, delay)
    return Incidents(t, xs, ys, delay, side, T)


def world(name: str = "quench", seed: int = 0, **override) -> World:
    """Build one world from a named scenario spec, with optional size overrides."""
    spec = dict(SCENARIOS[name])
    spec.update(override)
    rng = np.random.default_rng(seed)
    par = Params(spec["bg_per_day"] / spec["side"] ** 2, spec["alpha"],
                 spec["beta"], spec["sigma"], spec["rho"])
    delay_kw = {k: spec[k] for k in DELAY_KEYS}
    dat = simulate(par, spec["side"], spec["T"], spec["p_arrest"], rng, delay_kw)
    return World(dat, par, spec, {"name": name, "seed": seed})


def panel_worlds(n_areas: int = 8, seed: int = 0, name: str = "quench",
                 side: float = 20000.0, T: float = 730.0, bg_per_day: float = 0.30,
                 bg_sd: float = 0.5, **override) -> tuple[list[Incidents], np.ndarray]:
    """A city: neighbourhoods sharing the dynamics and differing in baseline.

    Every neighbourhood shares ``alpha, beta, sigma, rho`` -- the parameters the
    model is asked to recover -- and differs only in ``mu``, drawn lognormal with
    log standard deviation ``bg_sd`` around ``bg_per_day``. That is the design
    ``panel.fit_panel`` assumes, and it matches how a city looks: self-excitation
    is a property of how crime propagates, the background rate a property of the
    neighbourhood.

    Returns the incidents and the background rate that generated each one.
    """
    spec = dict(SCENARIOS[name])
    spec.update(override)
    rng = np.random.default_rng(seed + 101)
    base_mu = bg_per_day / side ** 2
    mult = np.exp(rng.normal(0.0, bg_sd, n_areas))
    delay_kw = {k: spec[k] for k in DELAY_KEYS}
    areas, mus = [], []
    for i in range(n_areas):
        mu = float(base_mu * mult[i])
        par = Params(mu, spec["alpha"], spec["beta"], spec["sigma"], spec["rho"])
        areas.append(simulate(par, side, T, spec["p_arrest"], rng, delay_kw))
        mus.append(mu)
    return areas, np.asarray(mus)


def city_panel(n_areas: int = 12, seed: int = 0, name: str = "quench",
               bg_sd: float = 0.6) -> list[Incidents]:
    """The full-size version of ``panel_worlds``: four miles across, two years."""
    return panel_worlds(n_areas, seed, name, side=30000.0, T=730.0,
                        bg_per_day=SCENARIOS[name]["bg_per_day"],
                        bg_sd=bg_sd)[0]


def counterfactual(par: Params, spec: dict, nsim: int = 40, seed: int = 0,
                   rho: float = 0.0) -> np.ndarray:
    """Incident counts in ``nsim`` worlds with the quench set to ``rho``.

    With ``rho = 0`` the arrests do nothing, so the counts are what the region
    would have had if no chain were ever broken.
    """
    rng = np.random.default_rng(seed + 987654321)
    off = Params(par.mu, par.alpha, par.beta, par.sigma, rho)
    delay_kw = {k: spec[k] for k in DELAY_KEYS}
    return np.array([simulate(off, spec["side"], spec["T"], spec["p_arrest"], rng,
                              delay_kw).n for _ in range(nsim)])


def observed_params(name: str = "quench") -> Params:
    """The true parameters of a scenario, for printing next to the fits."""
    spec = SCENARIOS[name]
    return Params(spec["bg_per_day"] / spec["side"] ** 2, spec["alpha"],
                  spec["beta"], spec["sigma"], spec["rho"])
