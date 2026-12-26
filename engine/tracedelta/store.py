"""Relational, transactional and idempotent storage; PostgreSQL or portable SQLite."""
import json,sqlite3,re
from pathlib import Path
from .graph import group_traces,Trace,InvalidTrace

SCHEMA=Path(__file__).resolve().parent/"schema"
def dump(v):return json.dumps(v,separators=(",",":"),sort_keys=True,allow_nan=False)
def validate(row):
    required=("run_id","revision","trace_id","span_id","parent_id","service","operation","start_ns","duration_ns","status","attributes")
    if any(k not in row for k in required):raise ValueError("missing span fields")
    for k,n in [("trace_id",32),("span_id",16)]:
        if not isinstance(row[k],str) or not re.fullmatch(f"[0-9a-f]{{{n}}}",row[k]) or int(row[k],16)==0:raise ValueError("invalid ID")
    parent=row["parent_id"]
    if parent and (not isinstance(parent,str) or not re.fullmatch("[0-9a-f]{16}",parent)):raise ValueError("invalid parent")
    if type(row["duration_ns"]) is not int or row["duration_ns"]<0 or type(row["start_ns"]) is not int:raise ValueError("invalid timestamp")
    if not isinstance(row["attributes"],dict):raise ValueError("invalid attributes")
    for k in ("run_id","revision","service","operation","status"):
        if not isinstance(row[k],str) or not row[k] or len(row[k])>256:raise ValueError("invalid text")
    # Canonical import stores only explicitly allowed diagnostic attributes.
    row=dict(row);row["attributes"]={k:v for k,v in row["attributes"].items() if k in {"http.route","http.status_code","td.phase","td.target","attempt","retry.count","db.system","db.query.count","cpu.hash_iterations"}}
    return row
class Store:
    def __init__(self,url):
        self.pg=str(url).startswith(("postgresql://","postgres://"))
        if self.pg:
            import psycopg
            self.conn=psycopg.connect(url,client_encoding="UTF8")
        else:
            self.conn=sqlite3.connect(url,timeout=15)
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA journal_mode=WAL")
        sql=(SCHEMA/("001_postgresql.sql" if self.pg else "001_sqlite.sql")).read_text()
        with (self.conn.transaction() if self.pg else self.conn):
            if self.pg:
                for stmt in sql.split(";"):
                    if stmt.strip():self.conn.execute(stmt)
            else:self.conn.executescript(sql)
    def execute(self,sql,args=()):
        return self.conn.execute(sql.replace("?","%s") if self.pg else sql,args)
    def close(self):self.conn.close()
    def ingest(self,manifest,rows):
        rows=[validate(r) for r in rows]
        if any(r["run_id"]!=manifest["id"] or r["revision"]!=manifest["revision"] for r in rows):raise ValueError("manifest mismatch")
        grouped=group_traces(rows);warnings=[]
        with (self.conn.transaction() if self.pg else self.conn):
            self.execute("INSERT INTO revisions VALUES (?) ON CONFLICT DO NOTHING",(manifest["revision"],))
            self.execute("INSERT INTO workloads VALUES (?,?) ON CONFLICT DO NOTHING",(manifest["workload_hash"],dump(manifest["workload"])))
            self.execute("INSERT INTO runs(id,revision,workload_hash,config_hash,metrics) VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING",
                         (manifest["id"],manifest["revision"],manifest["workload_hash"],manifest["config_hash"],dump(manifest["metrics"])))
            current=self.execute("SELECT revision, workload_hash, config_hash FROM runs WHERE id=?",(manifest["id"],)).fetchone()
            if tuple(current)!=(manifest["revision"],manifest["workload_hash"],manifest["config_hash"]):raise ValueError("conflicting run ID")
            for (_,tid),spans in grouped.items():
                trace=Trace.build(spans);warnings.extend(trace.warnings);root=trace.spans[trace.root]
                self.execute("INSERT INTO traces VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING",(manifest["id"],tid,root["attributes"].get("http.route","unknown"),root["status"],root["duration_ns"]))
                for s in trace.spans.values():
                    existing=self.execute("SELECT parent_id,service,operation,start_ns,duration_ns,status,attributes FROM spans WHERE run_id=? AND trace_id=? AND span_id=?",(s["run_id"],tid,s["span_id"])).fetchone()
                    fields=(s["parent_id"] or None,s["service"],s["operation"],s["start_ns"],s["duration_ns"],s["status"],dump(s["attributes"]))
                    if existing:
                        normalized=(*existing[:6],dump(existing[6]) if self.pg else existing[6])
                        if normalized!=fields:raise ValueError("conflicting span")
                    else:self.execute("INSERT INTO spans VALUES (?,?,?,?,?,?,?,?,?,?)",(s["run_id"],tid,s["span_id"],*fields))
            for service,metrics in manifest.get("resources",{}).items():
                for metric,v in metrics.items():
                    if isinstance(v,(int,float)) and not isinstance(v,bool):
                        self.execute("INSERT INTO resource_metrics VALUES (?,?,?,?) ON CONFLICT DO NOTHING",(manifest["id"],service,metric,v))
        return {"trace_count":len(grouped),"warnings":warnings}
    def spans(self,run_id):
        rows=self.execute("SELECT s.run_id,r.revision,s.trace_id,s.span_id,s.parent_id,s.service,s.operation,s.start_ns,s.duration_ns,s.status,s.attributes FROM spans s JOIN runs r ON r.id=s.run_id WHERE s.run_id=? ORDER BY s.start_ns",(run_id,)).fetchall()
        keys=("run_id","revision","trace_id","span_id","parent_id","service","operation","start_ns","duration_ns","status","attributes")
        return [dict(zip(keys,(*r[:-1],r[-1] if self.pg else json.loads(r[-1])))) for r in rows]
    def retain(self,keep=200):
        if keep<1:raise ValueError("keep >=1")
        with (self.conn.transaction() if self.pg else self.conn):
            self.execute("DELETE FROM runs WHERE id IN (SELECT r.id FROM runs r WHERE NOT EXISTS (SELECT 1 FROM findings f WHERE f.baseline_run=r.id OR f.candidate_run=r.id) ORDER BY created_at DESC,id DESC LIMIT -1 OFFSET ?)" if not self.pg else "DELETE FROM runs WHERE id IN (SELECT r.id FROM runs r WHERE NOT EXISTS (SELECT 1 FROM findings f WHERE f.baseline_run=r.id OR f.candidate_run=r.id) ORDER BY created_at DESC,id DESC OFFSET ?)",(keep,))
