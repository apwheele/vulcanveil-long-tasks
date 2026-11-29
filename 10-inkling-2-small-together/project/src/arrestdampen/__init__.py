"""arrestdampen: self-exciting point processes with an arrest-dampening term.

A Hawkes process (self-exciting) for crime events with an additional
suppressing mark: crimes whose offenders are arrested reduce the expected
rate of near-repeat crimes, per Wheeler, Riddell & Haberman (2021).
"""

from .simulate import SimParams, TRUE, simulate, kernel_matrix, smooth_covariate, arrest_days_dict, counts_by_day_from
from .estimate import fit, FitResult

__all__ = [
    "SimParams", "TRUE", "simulate", "kernel_matrix", "smooth_covariate",
    "arrest_days_dict", "counts_by_day_from",
    "fit", "FitResult",
]
__version__ = "0.1.0"
