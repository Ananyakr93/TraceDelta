"""Measured benchmark collection and policy comparison via explicitly labeled replay."""
import json,statistics,time,random
from pathlib import Path
from .runner import paired,one_run,FAULTS
from .rank import rank
from .stats import compare
from .planner import priors,choose,posterior,entropy
from .store import dump,Store
from .graph import longest_path

def evaluate(binary,out):
    root=Path(out);root.mkdir(parents=True,exist_ok=True)
    results=[];scenarios=[("control",{}),("network-2",{"network":2}),("database-1",{"db-fault":1}),("multi",{"network":2,"retry":2})]
    for name,faults in scenarios:
        b,c=paired(binary,root/"runs",faults,pairs=3,requests=16,rate=30,seed=224)
        comp=compare(b,c);ranking=rank(b,c)
        trials={}
        if faults:
            # Every permissible intervention has a measured outcome; replays use identical
            # outcomes/costs for fair strategy comparison without rerunning redundant trials.
            for e in FAULTS:
                orig=[];rest=[]
                f=dict(faults);f[e]=0;started=time.monotonic()
                for i in range(3):
                    seq=[(orig,faults),(rest,f)]
                    if i%2:seq.reverse()
                    for dest,config in seq:dest.append(one_run(binary,root/"runs",config,seed=722+i,requests=16,rate=30))
                cm=compare(rest,orig,pct=5,absolute=8);ci=cm["confidence_interval"]
                trials[e]={"supported":ci[0]>cm["threshold_ms"],"inconclusive":ci[0]<=cm["threshold_ms"]<ci[1],
                    "improvement_ms":cm["delta_ms"],"ci":ci,"cost":time.monotonic()-started,
                    "original_ids":[r["manifest"]["id"] for r in orig],"restored_ids":[r["manifest"]["id"] for r in rest]}
        results.append({"scenario":name,"truth":list(faults),"comparison":comp,"ranking":ranking,"trials":trials,
            "baseline_ids":[r["manifest"]["id"] for r in b],"candidate_ids":[r["manifest"]["id"] for r in c]})
        (root/"partial.json").write_text(dump(results));print("evaluated",name,flush=True)
    policies=[]
    for s in results:
        if not s["trials"]:continue
        for budget in (1,2,3,5):
            for method in ("adaptive","random","fixed","cheapest","gain"):
                p=priors(s["ranking"]);initial=p.copy();remaining=set(FAULTS);costs={e:t["cost"] for e,t in s["trials"].items()};chosen=[];supported=[];rt=0
                for i in range(budget):
                    e=choose(initial if method=="fixed" else p,remaining,costs,method,random.Random(42+i))
                    remaining.remove(e);chosen.append(e);t=s["trials"][e];rt+=t["cost"]
                    if not t["inconclusive"]:p=posterior(p,e,t["supported"])
                    if t["supported"]:supported.append(e)
                policies.append({"scenario":s["scenario"],"budget":budget,"method":method,"chosen":chosen,"supported":supported,
                    "verified_any":bool(set(supported)&set(s["truth"])),"verified_all":set(s["truth"])<=set(supported),
                    "runtime_seconds":rt,"entropy":entropy(p)})
    perf=[]
    for n in (100,1000,10000):
        adj={i:[i+1] if i+1<n else [] for i in range(n)};weights={i:1 for i in adj}
        t=time.perf_counter();duration,path=longest_path(adj,weights)
        perf.append({"nodes":n,"runtime_ms":(time.perf_counter()-t)*1000,"path_nodes":len(path),"total":duration})
    evaluated={"source":"measured lab runs; policy replay reuses measured intervention outcomes, not independent online policy trials",
               "scenarios":results,"policy_replay":policies,"algorithm_benchmark":perf}
    (root/"evaluation.json").write_text(json.dumps(evaluated,indent=2));return evaluated
