"""Simulate the arrest-dampened process; see :mod:`arrest_hawkes.process`."""

from .process import Events, Params, kernel_matrix, simulate

__all__ = ["Events", "Params", "kernel_matrix", "simulate"]