"""An arrest-quenched self-exciting point process for crime.

``quench.model`` holds the intensity, the likelihood, the fit, and the
counterfactual quantities. ``quench.sim`` simulates arrest-quenched crime and
its no-arrest counterfactual. ``quench.panel`` pools the quench across
neighbourhoods, which is where ``rho`` becomes estimable.
"""

from . import model, panel, sim
from .model import (MODES, Fit, Incidents, Params, empirical_near_repeat, expected_events,
                    fit, loglik, mean_branching, near_repeat_reduction, near_repeat_risk,
                    prevented_direct, prevented_expected, prevented_total)
from .panel import Panel, PanelFit, fit_panel, panel_branching, panel_prevented, profile_mu

__all__ = [
    "model", "panel", "sim", "MODES", "Fit", "Incidents", "Params",
    "empirical_near_repeat", "expected_events", "fit", "loglik", "mean_branching",
    "near_repeat_reduction", "near_repeat_risk", "prevented_direct",
    "prevented_expected", "prevented_total", "Panel", "PanelFit", "fit_panel",
    "panel_branching", "panel_prevented", "profile_mu",
]
