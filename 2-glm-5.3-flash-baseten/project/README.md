# ArrestHawkes

Self-exciting point process models for crime, extended with a dampening
term driven by arrests. In the standard self-exciting model of Mohler et
al. (2011), every crime keeps triggering offspring forever, so an arrest
that actually breaks the chain (Wheeler, Riddell, and Haberman 2021) is
invisible to the model. Here each crime's remaining triggering is reduced
by a share `kappa` when the crime is arrested, so the model can say how
many repeat crimes arrests prevented.

The paper is `paper.pdf` (also built as `paper.html` and `paper.md`), built
from `paper.qmd` and `references.bib`. It develops the model and the
likelihood, demonstrates the estimator on simulated data (a
shooting/reciprocating-violence world and a vehicle-burglary spree world),
and lists open data sources with the per-incident arrest dates the model
needs.

## The model

Crime intensity on a grid of cells:

```
lambda(t, c) = mu_c + alpha * beta * sum_j exp(-beta (t - t_j)) K[c, c_j]
               * (1 - kappa * 1{t > a_j})
```

`mu_c` is the background rate, `alpha` the expected offspring per crime
absent arrest, `beta` the decay of the triggering kernel, `kappa` the share
of remaining triggering an arrest removes, and `a_j` the arrest time of
crime `j`. With arrests arriving at constant hazard `delta` for unresolved
crimes, the expected offspring per crime is

```
R = alpha * (1 - kappa * delta / (beta + delta)),
```

and the observed arrests' first-order counterfactual (how many triggered
crimes they removed) has a closed form the code reports directly.

## Reproducing

This project uses [uv](https://docs.astral.sh/uv/) and
[Quarto](https://quarto.org/).

```bash
uv sync
uv run python scripts/01_demo.py        # simulate the two worlds -> results/
uv run python scripts/02_fit.py shootings   # fits -> results/shootings_*.csv
uv run python scripts/02_fit.py vehicle
quarto render paper.qmd --to html       # or --to pdf
uv run pytest                           # unit tests
```

The scripts save their outputs to `results/`; the paper only reads
`results/`, so rendering does not refit anything.

## Using the model

Inputs are arrays: crime times in days, cell indices, and arrest times
(`np.inf` where no arrest was observed). Cells come from a grid; `centroids`
is one point per cell, in cell units.

```python
import numpy as np
from arrest_hawkes import Params, fit, simulate

cent = ...  # (C, 2) cell centroids
params = Params(mu=np.full(C, 0.02), alpha=1.2, beta=1/7, kappa=0.9, sigma=1.6)
ev = simulate(params, T=365, centroids=cent, rng=0)

res = fit(ev, T=365, centroids=cent)
res.params.alpha, res.params.kappa   # fitted values
res.r()                              # expected offspring per crime
```

## Layout

- `paper.qmd`, `references.bib` -- paper source and bibliography.
- `src/arrest_hawkes/` -- the package:
  - `process.py` -- the model, exact simulation, exact likelihood, and the
    prevented-crimes counter.
  - `fit.py` -- profiled maximum likelihood (EM for the background rates,
    L-BFGS-B for the outer parameters, Hessian standard errors).
- `scripts/` -- the numbered pipeline.
- `results/` -- simulated events and fit outputs read by the paper.

## License

MIT, see `LICENSE`.
