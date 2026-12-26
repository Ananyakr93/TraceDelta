"""Observable features only. Fault labels/configuration never enter ranking."""
from collections import defaultdict
from statistics import mean
from .graph import Trace,group_traces,InvalidTrace
from .stats import percentile

OPERATIONS={
 "network":"proxy.delay","retry":"payment.authorize","db-fault":"inventory.query",
 "pool":"inventory.pool","cpu":"shipping.calculate"}
CANDIDATES=list(OPERATIONS)
def extract(runs):
    result=defaultdict(list)
    for run in runs:
        for rows in group_traces(run["rows"]).values():
            try:trace=Trace.build(rows)
            except InvalidTrace:continue
            cp=trace.critical();path=cp.get("path",[])
            by=defaultdict(list)
            for sid,s in trace.spans.items():
                by[s["operation"]].append((s,trace.self_ms(sid)))
            for label,op in OPERATIONS.items():
                spans=by[op]
                if label=="pool":spans=spans+by["inventory.connection_hold"]
                if not spans:continue
                durations=[s["duration_ns"]/1e6 for s,_ in spans]
                target={"network":"inventory","retry":"payment","db-fault":"inventory","pool":"inventory","cpu":"shipping"}[label]
                result[label].append({
                    "self_ms":sum(t for _,t in spans),"total_ms":sum(durations),"calls":len(spans),
                    "error_rate":mean(s["status"]=="Error" for s,_ in spans),
                    "critical":float("branch."+target in path),
                    "retry_count":sum(s["attributes"].get("retry.count",0) for s,_ in by["branch."+target]),
                    "wait_ratio":max(0,1-sum(t for _,t in spans)/max(sum(durations),1e-9)),
                })
    return {label:{k:(percentile([r[k] for r in values],.95) if k.endswith("_ms") else mean(r[k] for r in values)) for k in values[0]} for label,values in result.items()}
def features(base,cand):
    b,c=extract(base),extract(cand);rows=[]
    for label in CANDIDATES:
        old,new=b.get(label,{}),c.get(label,{})
        f={k+"_delta":new.get(k,0)-old.get(k,0) for k in ["self_ms","total_ms","calls","error_rate","critical","retry_count","wait_ratio"]}
        f["candidate_ms"]=new.get("total_ms",0);f["path_fraction"]=new.get("critical",0)
        f["missing"]=int(not old or not new)
        # A slow waiting parent is not itself listed as a root operation.
        f["heuristic"]=max(0,f["self_ms_delta"])*(0.35+0.65*f["path_fraction"])+12*max(0,f["retry_count_delta"])+8*max(0,f["error_rate_delta"])
        rows.append({"hypothesis":label,"operation":OPERATIONS[label],**f})
    return rows
def rank(base,cand,method="heuristic"):
    key={"heuristic":"heuristic","longest":"candidate_ms","delta":"total_ms_delta"}[method]
    return sorted(features(base,cand),key=lambda x:x[key],reverse=True)
