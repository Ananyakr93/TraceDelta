"""Materialize actual version source files and a fixture Git history, then launch six independent local HTTP processes."""
import argparse,json,os,random,sqlite3,subprocess,sys,time,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parent
QUERY_BASE="""def select_items(db, skus):
    slots = ','.join('?' for _ in skus)
    return db.execute('SELECT sku,name,quantity FROM inventory WHERE sku IN ('+slots+') ORDER BY sku', tuple(skus)).fetchall()
"""
QUERY_NEW="""def select_items(db, skus):
    slots = ','.join('?' for _ in skus)
    return db.execute('SELECT sku,name,quantity FROM inventory WHERE lower(sku) IN ('+slots+') ORDER BY sku', tuple(s.lower() for s in skus)).fetchall()
"""
QUERY_FIXED="""def select_items(db, skus):
    # Stockroom stores canonical uppercase SKU identifiers. Normalize inputs once.
    slots = ','.join('?' for _ in skus)
    return db.execute('SELECT sku,name,quantity FROM inventory WHERE sku IN ('+slots+') ORDER BY sku', tuple(s.upper() for s in skus)).fetchall()
"""
SERVICE_BASE="""from query import select_items
SKUS = ['SKU%06d' % i for i in (123, 1234, 5000, 18000, 22000, 40000, 65000, 90000, 120000, 150000, 175000, 195000)]
def inventory(db, span):
    rows = span('query.select','query.py',select_items,db,SKUS)
    return [dict(sku=s,name=n,quantity=q) for s,n,q in rows]
"""
SERVICE_NEW="""from query import select_items
SKUS = ['SKU%06d' % i for i in (123, 1234, 5000, 18000, 22000, 40000, 65000, 90000, 120000, 150000, 175000, 195000)]
def inventory(db, span):
    # New per-item detail pipeline accidentally replaces one batched lookup.
    rows = []
    for sku in SKUS:
        rows.extend(span('query.select','query.py',select_items,db,[sku]))
    rows.sort()
    return [dict(sku=s,name=n,quantity=q) for s,n,q in rows]
"""
VERSIONS=[('baseline',QUERY_BASE,SERVICE_BASE),('candidate',QUERY_NEW,SERVICE_NEW),('restore-query',QUERY_BASE,SERVICE_NEW),('restore-batch',QUERY_NEW,SERVICE_BASE),('restore-both',QUERY_BASE,SERVICE_BASE),('fixed',QUERY_FIXED,SERVICE_BASE)]
def files(dst,query,service):
    dst.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(ROOT/'api_server.py',dst/'api_server.py');(dst/'query.py').write_text(query,encoding='utf-8');(dst/'service.py').write_text(service,encoding='utf-8')
def git_run(repo,*args):
    return subprocess.run(['git','-C',str(repo),'-c','user.name=Stockroom Test Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','-c','core.autocrlf=false','-c','core.hooksPath='+str(repo/'no-hooks'),*args],check=True,capture_output=True,text=True).stdout.strip()
def main():
    p=argparse.ArgumentParser();p.add_argument('--run',type=Path,required=True);p.add_argument('--base-port',type=int,default=19121);args=p.parse_args()
    run=args.run.resolve();run.mkdir(parents=True,exist_ok=True);(run/'STOP').unlink(missing_ok=True)
    db=run/'stockroom.sqlite3'
    if not db.exists():
        with sqlite3.connect(db) as c:
            c.execute('CREATE TABLE inventory(sku TEXT PRIMARY KEY,name TEXT NOT NULL,quantity INTEGER NOT NULL)')
            c.executemany('INSERT INTO inventory VALUES(?,?,?)',(('SKU%06d'%i,'Part %06d'%i,i%97) for i in range(200000)))
            c.commit()
    repo=run/'git-repo';repo.mkdir(exist_ok=True)
    if not (repo/'.git').exists():
        git_run(repo,'init','-q');files(repo,QUERY_BASE,SERVICE_BASE);git_run(repo,'add','api_server.py','query.py','service.py');git_run(repo,'commit','-qm','Baseline: indexed batched inventory lookup');git_run(repo,'tag','baseline')
        files(repo,QUERY_NEW,SERVICE_NEW);git_run(repo,'add','query.py','service.py');git_run(repo,'commit','-qm','Candidate: case-insensitive matching and item details');git_run(repo,'tag','candidate')
        files(repo,QUERY_FIXED,SERVICE_BASE);git_run(repo,'add','query.py','service.py');git_run(repo,'commit','-qm','Fix: canonical lookup and batched fetching');git_run(repo,'tag','fixed')
    plans=[];children=[]
    try:
        for i,(name,q,s) in enumerate(VERSIONS):
            dst=run/name;files(dst,q,s);log=run/(name+'.jsonl');log.write_text('',encoding='utf-8')
            port=args.base_port+i;proc=subprocess.Popen([sys.executable,'-B',str(dst/'api_server.py'),'--port',str(port),'--db',str(db),'--spans',str(log)],cwd=dst)
            children.append(proc);plans.append({'name':name,'url':'http://127.0.0.1:'+str(port),'trace':str(log)})
        meta={'name':'Stockroom inventory release','repo':str(repo),'baseline_ref':'baseline','candidate_ref':'candidate','versions':plans,'trace_file':str(run/'stockroom-otlp.json'),'rows':200000}
        (run/'connection.json').write_text(json.dumps(meta,indent=2),encoding='utf-8')
        config=dict(name=meta['name'],baseline=plans[0]['url'],candidate=plans[1]['url'],routes=[dict(path='/api/inventory',expected=200,exact=True),dict(path='/api/health',expected=200,exact=True)],pairs=6,requests=4,warmup=1,min_ms=45,min_percent=10,timeout=3,seconds=180,authorized=False)
        (run/'tracedelta-config.json').write_text(json.dumps(config,indent=2),encoding='utf-8')
        print(json.dumps(meta,indent=2),flush=True)
        while not (run/'STOP').exists():
            time.sleep(.65)
            if any(c.poll() is not None for c in children):raise RuntimeError('One or more API versions exited.')
            spans=[]
            for v in plans:
                for line in Path(v['trace']).read_text(encoding='utf-8').splitlines()[-3500:]:
                    try:spans.append(json.loads(line))
                    except ValueError:pass
            obj={'resourceSpans':[{'resource':{'attributes':[{'key':'service.name','value':{'stringValue':'stockroom-api'}}]},'scopeSpans':[{'spans':spans[-9000:]}]}]}
            tmp=run/'stockroom-otlp.tmp';tmp.write_text(json.dumps(obj),encoding='utf-8')
            try:tmp.replace(run/'stockroom-otlp.json')
            except OSError:pass
    except KeyboardInterrupt:pass
    finally:
        for c in children:
            if c.poll() is None:c.terminate()
        for c in children:
            try:c.wait(timeout=5)
            except subprocess.TimeoutExpired:c.kill()
if __name__=='__main__':main()
