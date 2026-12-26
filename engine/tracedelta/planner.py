"""Budget-constrained experimental selection; likelihoods are explicit approximations."""
import math,random,time
from .rank import CANDIDATES
from .stats import compare,paired_ci
from .runner import paired,validate_faults
def entropy(p):return -sum(x*math.log2(x) for x in p.values() if x>0)
def normalize(p):
    total=sum(p.values())
    if total<=0:return {k:1/len(p) for k in p}
    return {k:v/total for k,v in p.items()}
def priors(ranking):
    weights={x["hypothesis"]:max(1,x["heuristic"]) for x in ranking}
    weights["unknown"]=max(4,sum(weights.values())*.12)
    return normalize(weights)
def likelihood(h,e):
    # Transparent, conservatively smoothed rule model (not calibrated probabilities).
    return .82 if h==e else .18 if h=="unknown" else .10
def posterior(p,e,outcome):
    return normalize({h:v*(likelihood(h,e) if outcome else 1-likelihood(h,e)) for h,v in p.items()})
def gain(p,e):
    chance=sum(v*likelihood(h,e) for h,v in p.items())
    return entropy(p)-chance*entropy(posterior(p,e,True))-(1-chance)*entropy(posterior(p,e,False))
def choose(p,remaining,costs,strategy="adaptive",rng=None):
    if not remaining:return None
    if strategy=="random":return (rng or random.Random(42)).choice(sorted(remaining))
    if strategy=="fixed":return max(remaining,key=lambda e:p[e])
    if strategy=="cheapest":return min(remaining,key=lambda e:costs[e])
    if strategy=="gain":return max(remaining,key=lambda e:gain(p,e))
    return max(remaining,key=lambda e:gain(p,e)/costs[e])
def investigate(binary,out,faults,baseline,candidate,ranking,*,budget=3,seconds=180,requests=24,rate=40,pairs=3,seed=601,strategy="adaptive",database=None,postgres_dsn=None):
    if not 0<=budget<=5 or not 1<=seconds<=900:raise ValueError("invalid budget")
    original=validate_faults(faults);p=priors(ranking);initial=p.copy();remaining=set(CANDIDATES);trials=[]
    # With an independent fresh fixture per run, cost estimates use observed candidate runtime.
    avg=sum(r["runtime_seconds"] for r in candidate)/len(candidate)
    costs={e:max(.1,2*pairs*avg)*(1.25 if e in ("db-fault","pool") else 1) for e in CANDIDATES}
    start=time.monotonic();rng=random.Random(seed);fixed_initial=initial.copy()
    while remaining and len(trials)<budget:
        eligible={e for e in remaining if costs[e]<=seconds-(time.monotonic()-start)}
        if not eligible:break
        e=choose(fixed_initial if strategy=="fixed" else p,eligible,costs,strategy,rng)
        if strategy=="adaptive" and gain(p,e)/costs[e]<.0001:break
        before=p.copy();ig=gain(p,e);remaining.remove(e);trial_start=time.monotonic()
        # Access fault configuration ONLY in executor; the selector sees priors and cost.
        restored=dict(original);restored[e]=0
        # Each pair alternates fresh original candidate versus fresh single reversion.
        # No persisted setting is ever modified.
        original_runs=[];restored_runs=[]
        from .runner import one_run
        for i in range(pairs):
            if (time.monotonic()-start)+2*avg>seconds:break
            specs=[(original_runs,original),(restored_runs,restored)]
            if i%2:specs.reverse()
            for dest,config in specs:
                dest.append(one_run(binary,out,config,seed=seed+i,requests=requests,rate=rate,database=database,postgres_dsn=postgres_dsn))
        if len(original_runs)<3:break
        comparison=compare(restored_runs,original_runs,pct=5,absolute=8)
        ci=comparison["confidence_interval"];improvement=comparison["delta_ms"]
        supported=ci is not None and ci[0]>comparison["threshold_ms"]
        inconclusive=ci is None or ci[0]<=comparison["threshold_ms"]<ci[1]
        if not inconclusive:p=posterior(p,e,supported)
        trials.append({"intervention":e,"prior":before,"posterior":p.copy(),"information_gain_bits":ig,
            "estimated_seconds":costs[e],"runtime_seconds":time.monotonic()-trial_start,"improvement_ms":improvement,
            "confidence_interval":ci,"supported":supported,"inconclusive":inconclusive,
            "residual_ms":comparison["baseline_p95"]-sum(r["p95"] for r in baseline)/len(baseline),
            "original_p95":comparison["candidate_p95"],"restored_p95":comparison["baseline_p95"],
            "original_ids":[r["manifest"]["id"] for r in original_runs],"restored_ids":[r["manifest"]["id"] for r in restored_runs]})
        if supported and max(p.values())>.94:break
    return {"initial":initial,"posterior":p,"trials":trials,"budget":budget,"budget_seconds":seconds,"runtime_seconds":time.monotonic()-start,
            "remaining_entropy_bits":entropy(p),"strategy":strategy,"likelihood_model":"heuristic single-primary-cause approximation; multi-fault evidence is intervention-specific"}
