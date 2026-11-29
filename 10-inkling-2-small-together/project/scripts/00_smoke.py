import sys, time
sys.path.insert(0, "src")
from arrestdampen import simulate, SimParams, fit

t0 = time.time()
p = SimParams(seed=1)
sim = simulate(p)
print(f"simulated: {sim['n_events']} events, {sim['n_arrests']} arrests, "
      f"counts mean/day = {sim['counts'].sum(axis=1).mean():.2f}, {time.time()-t0:.1f}s")

t0 = time.time()
res = fit(sim)
print(f"fit in {time.time()-t0:.1f}s  converged={res.converged}")
for k, v in res.params.items():
    print(f"  {k:12s} {v: .4f}  (se {res.ses.get(k, float('nan')):.4f})")
print(f"  alpha true = {p.alpha}, rho true = {p.rho}")
print(f"  loglike      {res.loglike:.2f}")
print(f"  LRT rho      {res.lrt_rho:.2f}  p={res.lrt_p:.3g}")
print(f"  averted      {res.averted:.1f} crimes ({100*res.averted_pct:.1f}% of counterfactual)")
