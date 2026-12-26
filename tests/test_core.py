import json,math,random,os
from pathlib import Path
import pytest
from tracedelta.graph import merge_intervals,topological,longest_path,traverse,InvalidTrace,Trace
from tracedelta.stats import percentile,paired_ci,compare
from tracedelta.planner import entropy,gain,posterior,choose,priors
from tracedelta.runner import validate_faults,one_run,paired,load_run
from tracedelta.store import Store
from tracedelta.rank import rank
from tracedelta.report import create
from tracedelta.cli import app
from typer.testing import CliRunner

def row(sid,parent=None,op="checkout.request",service="checkout",start=0,ns=10000000):
    return {"run_id":"r","revision":"v","trace_id":"a"*32,"span_id":sid*16,"parent_id":parent*16 if parent else "", "service":service,"operation":op,"start_ns":start,"duration_ns":ns,"status":"Unset","attributes":{}}
def m():
    return {"id":"r","revision":"v","workload_hash":"w","config_hash":"f","workload":{},"metrics":{}}
def test_interval():
    assert merge_intervals([(0,5),(2,8),(10,12)])==[[0,8],[10,12]]
def test_dag():
    g={"pre":["a","b"],"a":["end"],"b":["end"],"end":[]}
    assert longest_path(g,{"pre":10,"a":30,"b":50,"end":5})==(65,["pre","b","end"])
    assert set(traverse(g,"pre"))==set(g)==set(traverse(g,"pre",True))
def test_cycle():
    with pytest.raises(InvalidTrace):topological({"a":["b"],"b":["a"]})
def test_random_dag():
    rng=random.Random(5)
    for n in range(2,9):
        g={i:[j for j in range(i+1,n) if rng.random()<.5] for i in range(n)};w={i:rng.randint(1,9) for i in g}
        def exhaustive(i):return w[i]+max([exhaustive(j) for j in g[i]]+[0])
        assert longest_path(g,w)[0]==max(exhaustive(i) for i in g)
def test_self_and_critical():
    r=[row("a",ns=100000000),row("b","a","checkout.prepare",start=0,ns=10000000),
       row("c","a","branch.inventory",start=10000000,ns=80000000),
       row("d","a","branch.payment",start=12000000,ns=40000000),
       row("e","a","branch.shipping",start=13000000,ns=20000000),
       row("f","a","checkout.finish",start=90000000,ns=10000000)]
    t=Trace.build(r);assert t.self_ms("a"*16)==0
    cp=t.critical();assert cp["duration_ms"]==100 and cp["path"]==["checkout.prepare","branch.inventory","checkout.finish"]
def test_missing():
    t=Trace.build([row("a"),row("b","f")]);assert t.warnings;assert t.critical()["status"]=="abstained"
def test_stats():
    assert percentile([1,2,3,4],.5)==2.5
    assert paired_ci([30,30,30])==[30,30]
    a=[{"workload_hash":"x","p95":10,"error_rate":0,"throughput":10}]*3
    b=[dict(a[0],p95=100)]*3
    assert compare(a,b)["status"]=="regression detected"
    assert compare(a,a)["status"]=="no meaningful regression detected"
    assert compare(a[:1],b[:1])["status"]=="insufficient evidence"
    assert compare(a,[dict(x,workload_hash="z") for x in b])["status"]=="invalid comparison"
def test_entropy():
    p={"network":.5,"retry":.5}
    assert entropy(p)==1
    assert gain(p,"network")>0
    assert posterior(p,"network",True)["network"]>.5
    assert math.isclose(sum(posterior(p,"network",True).values()),1)
    assert choose(p,{"network","retry"},{"network":1,"retry":10})=="network"
def test_fault_safety():
    for d in ({"shell":1},{"network":-1},{"network":4},{"network":True}):
        with pytest.raises(ValueError):validate_faults(d)
def test_transaction(tmp_path):
    s=Store(tmp_path/"db.sqlite");r=row("a")
    assert s.ingest(m(),[r])["trace_count"]==1;s.ingest(m(),[r]);assert len(s.spans("r"))==1
    with pytest.raises(ValueError):s.ingest(m(),[dict(r,duration_ns=2)])
    assert s.spans("r")[0]["duration_ns"]==10000000
    with pytest.raises(Exception):
        with s.conn:s.execute("INSERT INTO resource_metrics VALUES (?,?,?,?)",("unknown","x","m",0))
    assert len(s.spans("r"))==1;s.close()
def test_cli():
    assert CliRunner().invoke(app,["--help"]).exit_code==0
@pytest.fixture
def binary():
    b=os.environ.get("TD_FIXTURE")
    if not b:pytest.skip("set TD_FIXTURE for real lab tests")
    if not Path(b).is_file():pytest.fail("fixture binary not found")
    return b
def test_measured_network(binary,tmp_path):
    b,c=paired(binary,tmp_path,{"network":2},pairs=3,requests=10,rate=25)
    result=compare(b,c)
    assert result["status"]=="regression detected",result
    assert rank(b,c)[0]["hypothesis"]=="network"
    assert all(r["error_rate"]==0 for r in c)
    r=load_run(tmp_path/c[0]["manifest"]["id"]);assert r["rows"]
    trace=Trace.build([s for s in r["rows"] if s["trace_id"]==r["requests"][0]["trace_id"]])
    assert not trace.warnings
    assert trace.critical()["status"]=="approximate"
def test_api(tmp_path):
    from fastapi.testclient import TestClient
    from tracedelta.api import make_app
    client=TestClient(make_app("missing",tmp_path))
    assert client.get("/").status_code==200
    assert client.get("/api/history").json()==[]
    assert client.post("/api/investigations",json={"pairs":1}).status_code==422
    assert client.post("/api/investigations",json={}).status_code==503
    assert client.get("/api/history",headers={"host":"evil.example"}).status_code==403
def test_report_and_planner(binary,tmp_path):
    r=create(binary,tmp_path,{"network":2},pairs=3,requests=10,rate=25,budget=1,seconds=120)
    assert r["comparison"]["status"]=="regression detected"
    assert len(r["active"]["trials"])<=1
    assert r["active"]["trials"][0]["intervention"]=="network"
    assert (tmp_path/"report.html").is_file()
    assert json.loads((tmp_path/"report.json").read_text())["source"]=="actual controlled lab measurements"
def test_model_actual_dataset(tmp_path):
    from tracedelta.ml import train,predict
    dataset=Path(__file__).resolve().parents[1]/"benchmarks"/"pilot"/"dataset.jsonl"
    if not dataset.is_file():pytest.skip("full measured dataset absent")
    r=train(dataset,tmp_path)
    assert r["train_groups"]==30 and r["test_groups"]==24
    assert not set(r["train_scenarios"])&set(r["test_scenarios"])
    assert 0<=r["metrics"][r["selected"]]["hit_at_1"]<=1
    assert predict([],tmp_path/"no.joblib")[0] is None
