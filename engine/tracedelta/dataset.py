"""Resumable collection of actual labeled controlled experiments."""
import csv,json,random,time
from pathlib import Path
from .runner import paired,FAULTS
from .rank import features
from .store import dump
def collect(binary,out,profile="pilot",database=None,postgres_dsn=None):
    root=Path(out);root.mkdir(parents=True,exist_ok=True);progress=root/"dataset.jsonl"
    completed={json.loads(x)["group"] for x in progress.read_text().splitlines()} if progress.exists() else set()
    if profile not in ("smoke","pilot","research"):raise ValueError("invalid profile")
    reps={"smoke":1,"pilot":3,"research":5}[profile];levels=[2] if profile=="smoke" else [1,2,3]
    scenarios=[({f:l},f"{f}-{l}") for f in FAULTS for l in levels]+[({},"control")]
    if profile!="smoke":scenarios += [({"network":2,"retry":2},"multi-network-retry"),({"pool":2,"cpu":2},"multi-pool-cpu")]
    jobs=[(f,scenario,i) for f,scenario in scenarios for i in range(reps)]
    random.Random(812).shuffle(jobs)
    for f,scenario,i in jobs:
        group=f"{scenario}-{i}"
        if group in completed:continue
        # independent fresh processes; seed/rate vary by replicate, matching within each pair
        b,c=paired(binary,root/"runs",f,pairs=1,seed=100+i*101+levels[-1],requests=18,rate=35+i*8,database=database,postgres_dsn=postgres_dsn)
        rows=features(b,c)
        result={"group":group,"scenario":scenario,"base_id":b[0]["manifest"]["id"],"candidate_id":c[0]["manifest"]["id"],
                "truth":[k for k,v in f.items() if v],"features":rows,"baseline_p95":b[0]["p95"],"candidate_p95":c[0]["p95"]}
        with progress.open("a") as fh:fh.write(dump(result)+"\n");fh.flush()
        print(group,round(result["candidate_p95"]-result["baseline_p95"],1),flush=True)
    data=[json.loads(x) for x in progress.read_text().splitlines()]
    with (root/"features.csv").open("w",newline="") as fh:
        flat=[{"group":d["group"],"scenario":d["scenario"],**r,"label":int(r["hypothesis"] in d["truth"])} for d in data for r in d["features"]]
        writer=csv.DictWriter(fh,fieldnames=list(flat[0]));writer.writeheader();writer.writerows(flat)
    return data
