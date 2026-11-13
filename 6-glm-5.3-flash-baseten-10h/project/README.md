# selfdamp

Crime is self-exciting: a shooting makes the next shooting nearby more
likely for days, and someone who is not caught keeps breaking into cars
(Mohler et al. 2011; Mohler et al. 2014). But an arrest does the opposite.
Wheeler, Riddell, and Haberman (2021) show that arresting the offender after
a crime cuts the chance of a near repeat by 20% to 40%. This repository
implements a temporal Hawkes process for crimes with an arrest dampening
term: arrests are a second point process observed alongside crimes, and each
arrest multiplies the residual self-excitation by `exp(-theta)`, decaying at
rate `delta`. The arrest series is treated as exogenous in the likelihood
(the arrest date of crime X is known, arrests after the event are exactly
the kind of endogenous feedback the model wants), and each crime's arrest
lag is observed, not simulated, when fitting to real data.

The paper is `paper.pdf`, built from `paper.qmd` and `references.bib`. It
writes up the model, simulates series with known parameters and recovers
them, shows what ignoring arrests does (it inflates `alpha`), and forecasts
with and without the arrest series. It ends with which cities' open data
portals actually carry an arrest (and its date) linked to the incident
record, and demo pairings for shootings and vehicle break-ins.

## Layout

- `paper.qmd`, `references.bib` -- paper source and bibliography.
- `src/selfdamp/model.py` -- simulation by thinning, the likelihood
  (Gauss-Legendre quadrature over inter-event intervals), maximum
  likelihood fitting (L-BFGS-B, multiple starts), intensity plots, and
  seeded forecasts.
- `scripts/01_demo.py` -- simulate one series, fit all three models, plot
  the intensity, forecast the held-out year.
- `results/` -- fitted tables and figures the paper reads.

## Reproducing

```bash
uv sync
uv run python scripts/01_demo.py
quarto render paper.qmd --to pdf
```

## Using the model

```python
from selfdamp.model import Params, simulate, fit_models, forecast_counts

p = Params(mu=2.0, alpha=0.6, beta=0.2, theta=0.7, delta=1/45)
crimes, arrests = simulate(p, horizon=730, p_arrest=0.25, lag_scale=30,
                           rng=np.random.default_rng(0))
fits = fit_models(crimes, arrests, horizon=730)   # Poisson, Hawkes, Full
```

`fit_models` returns a table of the Poisson (`alpha = theta = 0`), the plain
Hawkes (`theta = 0`), and the full dampened model, with log likelihoods and
AIC. A positive fitted `theta` with a lower AIC than the Hawkes model is the
evidence that arrests suppress follow-on crime in the data.

## License

MIT, see `LICENSE`.
