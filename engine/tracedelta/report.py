"""Self-contained evidence reports; measurements always link to run IDs."""
import json,html,hashlib
from pathlib import Path
from .stats import compare
from .graph import group_traces,Trace,InvalidTrace
from .rank import rank
from .planner import investigate
from .runner import paired
from .store import dump,Store
def create(binary,out,faults,*,pairs=4,requests=24,rate=40,seed=42,budget=3,seconds=180,db=None,postgres_dsn=None,base_binary=None,base_revision=None,candidate_revision=None,model=None):
    root=Path(out);root.mkdir(parents=True,exist_ok=True)
    store=Store(db or root/"telemetry.sqlite")
    try:
        base,cand=paired(binary,root/"runs",faults,pairs=pairs,seed=seed,requests=requests,rate=rate,database=store,postgres_dsn=postgres_dsn,base_binary=base_binary,base_revision=base_revision,candidate_revision=candidate_revision)
        result=compare(base,cand);ranking=rank(base,cand)
        alternatives={m:rank(base,cand,m) for m in ("longest","delta")}
        ml_info={"status":"heuristic fallback","ranking":None}
        if model:
            from .ml import predict
            ml_rank,why=predict(ranking,model);ml_info={"status":why,"ranking":ml_rank}
        active={"trials":[],"reason":"not run: no clear regression or no budget"}
        if result["status"]=="regression detected" and budget and base_binary is None:
            active=investigate(binary,root/"runs",faults,base,cand,ranking,budget=budget,seconds=seconds,requests=requests,rate=rate,pairs=3,seed=seed+1000,database=store,postgres_dsn=postgres_dsn)
        elif base_binary is not None:
            active["reason"]="cross-revision comparison; automated fault reversion is not authorized for arbitrary Git changes"
        # Representative trace sample, explicit approximate critical path.
        examples=[]
        for _,rows in list(group_traces(cand[0]["rows"]).items())[:10]:
            try:
                tr=Trace.build(rows); cp=tr.critical()
                t0=tr.spans[tr.root]["start_ns"]
                examples.append({"trace_id":rows[0]["trace_id"],"critical":cp,
                    "spans":[{"id":s["span_id"],"parent":s["parent_id"],"name":s["operation"],"service":s["service"],"start_ms":(s["start_ns"]-t0)/1e6,"duration_ms":s["duration_ns"]/1e6,"status":s["status"]} for s in sorted(rows,key=lambda s:s["start_ns"])]})
            except InvalidTrace:continue
        report={"schema_version":1,"source":"actual controlled lab measurements","mode":"git_revision" if base_binary else "controlled_configuration",
          "comparison":result,"hypotheses":ranking,"baselines":alternatives,"ml":ml_info,"active":active,"traces":examples,
          "runs":{"baseline":[r["manifest"] for r in base],"candidate":[r["manifest"] for r in cand]}}
        write_reports(root,report)
        fid=hashlib.sha256((base[0]["manifest"]["id"]+cand[0]["manifest"]["id"]).encode()).hexdigest()
        with (store.conn.transaction() if store.pg else store.conn):
            store.execute("INSERT INTO findings VALUES (?,?,?,?) ON CONFLICT DO NOTHING",(fid,base[0]["manifest"]["id"],cand[0]["manifest"]["id"],dump(result)))
            for h in ranking:store.execute("INSERT INTO hypotheses VALUES (?,?,?,?) ON CONFLICT DO NOTHING",(fid,h["operation"],h["heuristic"],dump(h)))
            for n,t in enumerate(active["trials"],1):store.execute("INSERT INTO trials VALUES (?,?,?,?) ON CONFLICT DO NOTHING",(fid,n,t["intervention"],dump(t)))
            for path in ("report.json","report.md","report.html"):
                store.execute("INSERT INTO artifacts VALUES (?,?,?) ON CONFLICT DO NOTHING",(fid,path,hashlib.sha256((root/path).read_bytes()).hexdigest()))
        return report
    finally:store.close()
def write_reports(root,report):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    (root/"report.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    c=report["comparison"];s=lambda v:f"{v:.2f}" if isinstance(v,(int,float)) else str(v)
    md=["# TraceDelta evidence report","",f"**{c['status'].upper()}** · {report['source']} · {report['mode']}",
        f"Baseline p95: {s(c.get('baseline_p95'))} ms | Candidate p95: {s(c.get('candidate_p95'))} ms",
        f"Delta: {s(c.get('delta_ms'))} ms; paired bootstrap CI: {c.get('confidence_interval')}; independent pairs: {c.get('pairs')}.","",
        "## Suspected operations","| Operation | Self-time change (ms) | Score |","|---|---:|---:|"]
    for h in report["hypotheses"]:md.append(f"| {h['operation']} | {s(h['self_ms_delta'])} | {s(h['heuristic'])} |")
    md+=["","## Controlled interventions","| Intervention | Improvement ms | CI | Supported | Residual ms |","|---|---:|---|---|---:|"]
    for t in report["active"]["trials"]:md.append(f"| {t['intervention']} | {s(t['improvement_ms'])} | {t['confidence_interval']} | {t['supported']} | {s(t['residual_ms'])} |")
    md+=["","The score is not proof of causation. Intervention evidence applies only to this isolated fixture. Critical paths are approximate and omit unattributed scheduling gaps.","","## Run IDs"]
    for role,runs in report["runs"].items():
        md.append(f"- {role}: "+", ".join(r["id"] for r in runs))
    text="\n".join(md)+"\n";(root/"report.md").write_text(text, encoding="utf-8")
    (root/"report.html").write_text("<!doctype html><html lang='en'><meta charset='utf-8'><title>TraceDelta evidence</title><style>body{max-width:1000px;margin:50px auto;padding:20px;font-family:system-ui;background:#f4f7fb;color:#162737}pre{white-space:pre-wrap;background:white;border:1px solid #dce6eb;border-radius:16px;padding:25px;line-height:1.55}</style><h1>TraceDelta · measured evidence</h1><pre>"+html.escape(text)+"</pre></html>", encoding="utf-8")
