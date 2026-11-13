"""Unit tests for the arrest-dampened Hawkes model."""

import numpy as np
import pytest

from arrest_hawkes import Events, Params, expected_counts, fit, loglik, simulate

DELTA = 0.1  # arrest hazard for every test simulation


def cent_grid(C):
    n = int(np.sqrt(C))
    return np.column_stack(np.divmod(np.arange(C), n)).astype(float)


def make_params(C=16):
    rng = np.random.default_rng(0)
    mu = rng.uniform(0.2, 1.0, C)
    return Params(mu, alpha=0.8, beta=0.3, kappa=0.6, sigma=1.5)


def test_simulate_shapes():
    p = make_params()
    cent = cent_grid(len(p.mu))
    ev = simulate(p, DELTA, 120, cent, rng=1)
    assert len(ev) > 0
    assert np.all(np.diff(ev.t) >= 0)
    assert ev.cell.min() >= 0 and ev.cell.max() < len(p.mu)
    assert np.all(ev.arrest > ev.t) | np.isinf(ev.arrest)


def test_kappa_reduces_offspring():
    # same background, two kappas: the observed series should shrink as kappa rises
    C = 16
    rng = np.random.default_rng(2)
    mu = np.full(C, 0.5)
    cent = cent_grid(C)
    counts = []
    for kappa in (0.0, 0.9):
        p = Params(mu, alpha=0.7, beta=0.5, kappa=kappa, sigma=1.5)
        n = np.mean([len(simulate(p, DELTA, 365, cent, rng=rng)) for _ in range(3)])
        counts.append(n)
    assert counts[1] < counts[0]


def test_loglik_finite_and_peak():
    p = make_params()
    cent = cent_grid(len(p.mu))
    ev = simulate(p, DELTA, 120, cent, rng=3)
    ll0 = loglik(ev, p, DELTA, 120, cent)
    assert np.isfinite(ll0)
    worse = Params(p.mu, p.alpha * 3, p.beta, p.kappa, p.sigma)
    assert loglik(ev, worse, DELTA, 120, cent) < ll0


def test_expected_counts_consistent():
    p = make_params()
    cent = cent_grid(len(p.mu))
    ev = simulate(p, DELTA, 100, cent, rng=4)
    whole = expected_counts(ev, p, np.array([0.0, 100.0]))[0]
    parts = expected_counts(ev, p, np.array([0.0, 50.0, 100.0])).sum()
    assert abs(whole - parts) < 1e-6 * max(1.0, abs(whole))
    # a forecast horizon beyond the data must be positive
    fut = expected_counts(ev, p, np.array([100.0, 130.0]))[0]
    assert fut > 0


def test_prevented_nonnegative():
    p = make_params()
    cent = cent_grid(len(p.mu))
    ev = simulate(p, DELTA, 180, cent, rng=5)
    from arrest_hawkes import prevented_cumulative
    v = prevented_cumulative(ev, p, np.array([90.0, 180.0]))
    assert np.all(v >= 0) and v[1] >= v[0]


@pytest.mark.slow
def test_fit_recovers_on_small_world():
    C = 16
    mu = np.full(C, 0.3)
    cent = cent_grid(C)
    p = Params(mu, alpha=0.8, beta=0.5, kappa=0.7, sigma=1.4)
    ev = simulate(p, DELTA, 365, cent, rng=6)
    res = fit(ev, 365, cent)
    assert abs(res.params.alpha - 0.8) < 0.4
    assert abs(res.params.kappa - 0.7) < 0.35