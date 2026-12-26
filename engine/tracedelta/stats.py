"""Paired run-level inference, not request-level pseudo-replication."""
import math,random,statistics
def percentile(vals,p):
    if not vals:raise ValueError("empty sample")
    v=sorted(vals);i=(len(v)-1)*p;a=int(i)
    return v[a]+(v[min(a+1,len(v)-1)]-v[a])*(i-a)
def summary(vals):
    return {"count":len(vals),"mean":statistics.mean(vals),"stdev":statistics.stdev(vals) if len(vals)>1 else 0,
            **{f"p{int(p*100)}":percentile(vals,p) for p in [.5,.9,.95,.99]}}
def paired_ci(deltas,seed=42,draws=2000):
    if len(deltas)<2:return None
    rng=random.Random(seed);n=len(deltas)
    sampled=[statistics.mean(rng.choices(deltas,k=n)) for _ in range(draws)]
    return [percentile(sampled,.025),percentile(sampled,.975)]
def compare(base,cand,pct=10,absolute=30):
    if len(base)!=len(cand) or not base:return {"status":"invalid comparison","reason":"unmatched run counts"}
    if any(a["workload_hash"]!=b["workload_hash"] for a,b in zip(base,cand)):
        return {"status":"invalid comparison","reason":"workload hashes differ"}
    a=[x["p95"] for x in base];b=[x["p95"] for x in cand]
    delta=[y-x for x,y in zip(a,b)];ma=statistics.mean(a);mb=statistics.mean(b);m=statistics.mean(delta)
    ci=paired_ci(delta);threshold=max(absolute,ma*pct/100)
    if len(delta)<3:status="insufficient evidence"
    elif ci[0]>threshold:status="regression detected"
    elif ci[1]<-threshold:status="performance improvement"
    elif ci[0]>=-threshold and ci[1]<=threshold:status="no meaningful regression detected"
    else:status="insufficient evidence"
    return {"status":status,"baseline_p95":ma,"candidate_p95":mb,"delta_ms":m,
        "delta_pct":100*m/max(ma,1e-9),"threshold_ms":threshold,"confidence_interval":ci,
        "paired_deltas":delta,"pairs":len(delta),"effect_size":m/statistics.stdev(delta) if len(delta)>1 and statistics.stdev(delta)>0 else None,
        "baseline":a,"candidate":b,"baseline_error_rate":statistics.mean(x["error_rate"] for x in base),
        "candidate_error_rate":statistics.mean(x["error_rate"] for x in cand),
        "baseline_throughput":statistics.mean(x["throughput"] for x in base),
        "candidate_throughput":statistics.mean(x["throughput"] for x in cand)}
