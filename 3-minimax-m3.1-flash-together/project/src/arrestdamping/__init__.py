"""Arrest-damped self-exciting point process models for crime.

The package holds a marked, space-time point process for crime in which an
arrest damps the intensity of later nearby crime, the discrete-time Poisson
estimator used to fit it, the simulator that generates data from it, and the
counterfactual that turns a fit into a count of crimes prevented.
"""

from .model import (EventData, TypeParams, VARIANTS, distance_matrix, histories,
                    inhibition_history, excitation_history, kernel_mass, space_mass,
                    space_time_sum, spatial_kernel, tail_matrix, time_mass)
from .simulate import (World, build_specs, make_grid, police_attention,
                       simulate_world, smooth_field)
from .estimate import (GlmFit, TypeModel, arrest_equivalent, branching_ratio,
                       counterfactual, fit_all, fit_type, fit_variants, near_repeat_mask,
                       poisson_irls, prevented_by_arrest)

__all__ = [
    "EventData", "TypeParams", "VARIANTS", "World", "GlmFit", "TypeModel",
    "distance_matrix", "histories", "excitation_history", "inhibition_history",
    "kernel_mass", "space_mass", "space_time_sum", "spatial_kernel", "tail_matrix",
    "time_mass", "build_specs", "make_grid", "simulate_world", "police_attention",
    "smooth_field", "arrest_equivalent", "branching_ratio", "counterfactual",
    "fit_all", "fit_type", "fit_variants", "near_repeat_mask", "poisson_irls",
    "prevented_by_arrest",
]
