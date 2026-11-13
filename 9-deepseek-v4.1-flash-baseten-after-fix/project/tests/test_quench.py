"""Tests for the quench model: kernels, compensator, profiling, and pricing.

These are the checks that would have caught the two bugs this code actually had:
a simulator that drew its arrest delays after the loop, so the simulated worlds
contained no quench, and a ``mode="none"`` fit that read a parameter it had not
been given. Both are covered below, the first by asserting that the likelihood
prefers the truth it was generated from.
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy import integrate

from quench import sim
from quench.model import (Incidents, Params, expected_events, loglik, mean_branching,
                          near_repeat_reduction, near_repeat_risk, prevented_direct,
                          rect_mass, trigger_mass, window_mass)
from quench.panel import Panel, fit_panel, profile_mu


@pytest.fixture(scope="module")
def small():
    """One small simulated neighbourhood with a real quench in it."""
    rng = np.random.default_rng(7)
    par = Params(0.4 / 12000.0 ** 2, 0.45, 1 / 14, 600.0, 0.6)
    kw = dict(quick_share=0.5, quick_mean=1.5, median_delay=25.0, sdlog=1.0)
    dat = sim.simulate(par, 12000.0, 400.0, 0.40, rng, kw)
    return par, dat


def test_rect_mass_is_one_well_inside():
    mass = rect_mass(np.array([5000.0]), np.array([5000.0]), 100.0, 10000.0)
    assert mass[0] == pytest.approx(1.0, abs=1e-9)


def test_rect_mass_handles_an_edge():
    # A source on the boundary keeps half of a symmetric kernel in each direction.
    mass = rect_mass(np.array([0.0]), np.array([5000.0]), 500.0, 10000.0)
    assert mass[0] == pytest.approx(0.5, abs=1e-6)


def test_window_mass_matches_numeric_integration(small):
    """The closed-form compensator is the integral of h(u) kappa(u)."""
    par, dat = small
    got = window_mass(par, dat, "dated")
    for i in range(0, dat.n, max(1, dat.n // 12)):
        rem = dat.T - dat.t[i]
        d = dat.delay[i]

        def kernel(u, d=d):
            kap = 1.0 if (not np.isfinite(d) or u < d) else 1.0 - par.rho
            return par.beta * np.exp(-par.beta * u) * kap

        want = integrate.quad(kernel, 0.0, rem, limit=200)[0]
        assert got[i] == pytest.approx(want, abs=1e-8)


def test_no_arrests_makes_birth_equal_none(small):
    """With every arrest censored, the two modes are the same model."""
    par, dat = small
    none = Incidents(dat.t, dat.x, dat.y, np.full(dat.n, np.inf), dat.side, dat.T)
    a = loglik(par.with_(mu=par.mu), none, "none")
    b = loglik(par.with_(mu=par.mu), none, "birth")
    assert a == pytest.approx(b, abs=1e-9)


def test_quench_lowers_the_likelihood_cost(small):
    """The compensator must shrink as rho rises, which is what the fit sees."""
    par, dat = small
    lo = window_mass(par.with_(rho=0.0), dat, "dated").sum()
    hi = window_mass(par.with_(rho=0.8), dat, "dated").sum()
    assert hi < lo


def test_profile_mu_satisfies_the_score(small):
    """The profiled background rate solves the first-order condition exactly."""
    par, dat = small
    mu, ll = profile_mu(dat, par)
    from quench.model import excitation

    exc, _ = excitation(par, dat, "dated")
    score = np.sum(1.0 / (mu + exc)) - dat.area * dat.T
    assert abs(score) < 1e-6
    assert np.isfinite(ll)


def test_branching_and_expected_events():
    par = Params(1e-10, 0.5, 1 / 20, 700.0, 0.7)
    t = np.array([0.0, 5.0, 9.0, 30.0])
    dat = Incidents(t, np.full(4, 500.0), np.full(4, 500.0),
                    np.array([2.0, np.inf, 40.0, np.inf]), 10000.0, 100.0)
    # Two of four cleared: the reproduction number must sit between alpha and 0.
    r = mean_branching(par, dat)
    assert 0.0 < r < par.alpha
    assert mean_branching(par, dat, 0.0) == pytest.approx(par.alpha)
    # Turning the quench off can only raise the expected count.
    assert expected_events(par, dat, 0.0) > expected_events(par, dat, par.rho)


def test_prevented_direct_is_bounded():
    """A direct prevention cannot exceed the trigger mass the source had left."""
    par = Params(1e-10, 0.4, 1 / 20, 700.0, 1.0)
    dat = Incidents(np.array([0.0]), np.array([500.0]), np.array([500.0]),
                    np.array([1.0]), 10000.0, 100.0)
    got = prevented_direct(par, dat)
    want = par.alpha * (np.exp(-par.beta * 1.0) - np.exp(-par.beta * 100.0))
    assert got == pytest.approx(want, rel=1e-9)


def test_near_repeat_reduction_is_positive_and_bounded():
    par = Params(1e-10, 0.5, 1 / 20, 700.0, 0.8)
    delays = np.array([1.0, 3.0, 10.0, np.inf])
    red = near_repeat_reduction(par, 14.0, delays, distance=1000.0)
    assert 0.0 < red < 1.0
    # An arrest after the window ends changes nothing.
    assert near_repeat_reduction(par, 14.0, np.array([np.inf]), 1000.0) == pytest.approx(0.0)


def test_trigger_mass_is_bounded():
    par = Params(1e-10, 0.5, 1 / 20, 700.0)
    assert trigger_mass(par, 0.0) == pytest.approx(0.0)
    assert trigger_mass(par, 1e6) == pytest.approx(1.0)


def test_simulated_quench_is_in_the_data(small):
    """The bug this guards: delays drawn after the loop leave no quench at all.

    With a real quench in the generator, the likelihood at the generating rho
    must beat the quench-free model. When the simulator drew its delays after
    the thinning loop, the truth was rho = 0.6 and the fit correctly returned
    zero, so this assertion fails on the broken simulator.
    """
    par, dat = small
    assert dat.n_arrested > 0
    with_quench = loglik(par, dat, "dated")
    without = loglik(par.with_(rho=0.0), dat, "none")
    assert with_quench > without


def test_panel_recovers_a_known_quench():
    """A pooled fit of a small city lands near the truth it was built from."""
    areas, _ = sim.panel_worlds(6, seed=3, name="quench", side=14000.0, T=500.0,
                                bg_per_day=0.35)
    fit = fit_panel(Panel(areas), mode="dated", maxiter=120)
    assert abs(fit.par.rho - 0.7) < 0.30
    assert len(fit.mu) == 6
    assert np.all(fit.mu > 0.0)
