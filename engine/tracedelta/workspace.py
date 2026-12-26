"""Local, read-only HTTP regression workbench. No remote fetching or source execution."""
from __future__ import annotations
import concurrent.futures, hashlib, http.client, json, math, os, platform, random, re, shutil, socket, statistics, subprocess, threading, time, uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, FileResponse
from pydantic import BaseModel, Field
from .stats import percentile

MAX_BODY=1024*1024
class Route(BaseModel):
    path:str=Field(min_length=1,max_length=512)
    expected:int=Field(default=200,ge=200,le=299)
    exact:bool=True
class Comparison(BaseModel):
    name:str=Field(default="My API",min_length=1,max_length=100)
    demo_session:str=Field(default='',max_length=80)
    baseline:str=Field(max_length=200)
    candidate:str=Field(max_length=200)
    routes:list[Route]=Field(min_length=1,max_length=6)
    pairs:int=Field(default=6,ge=4,le=12)
    requests:int=Field(default=8,ge=4,le=20)
    warmup:int=Field(default=2,ge=0,le=4)
    min_ms:float=Field(default=20,ge=1,le=10000)
    min_percent:float=Field(default=10,ge=1,le=1000)
    timeout:float=Field(default=2,ge=.2,le=5)
    seconds:int=Field(default=180,ge=15,le=300)
    authorized:bool=False
    client_id:str=Field(default='',max_length=80)
class Variant(BaseModel):
    label:str=Field(min_length=1,max_length=90)
    url:str=Field(max_length=200)
    restores:list[str]=Field(min_length=1,max_length=5)
    cost:float=Field(default=1,gt=0,le=100)
class Diagnosis(BaseModel):
    variants:list[Variant]=Field(min_length=1,max_length=8)
    route:str=Field(max_length=512)
    budget:int=Field(default=3,ge=1,le=5)
    seconds:int=Field(default=180,ge=15,le=300)
    authorized:bool=False
    client_id:str=Field(default='',max_length=80)
class Fix(BaseModel):
    url:str=Field(max_length=200)
    authorized:bool=False
    client_id:str=Field(default='',max_length=80)
class GitInfo(BaseModel):
    folder:str=Field(min_length=1,max_length=500)
    baseline:str=Field(min_length=1,max_length=100)
    candidate:str=Field(min_length=1,max_length=100)

def target(value, forbidden=()):
    try:
        u=urlsplit(value.strip())
        if u.scheme!='http' or u.hostname not in ('127.0.0.1','localhost') or u.username or u.password or u.query or u.fragment or u.path not in ('','/') or not u.port or u.port<1024 or u.port in forbidden:
            raise ValueError()
        return 'http://127.0.0.1:'+str(u.port)
    except (ValueError,TypeError):
        raise ValueError("Use an explicitly running local test server: http://127.0.0.1:PORT (not TraceDelta's port). Remote hosts, credentials, redirects and production URLs are not allowed.")
def path_valid(value):
    if not value.startswith('/') or value.startswith('//') or any(c in value for c in ('\\','\r','\n','#','?',' ')) or len(value)>512:
        raise ValueError("Use a relative read-only route such as /api/products/42, without query parameters, credentials or fragments.")
    return value
def require_authorized(b):
    if not b.authorized:raise ValueError("Confirm that both versions are authorized, isolated test servers and these GET routes are read-only.")
def check_deadline(deadline, cancel):
    if cancel.is_set():raise RuntimeError("Cancelled by user; incomplete results were not classified.")
    if time.monotonic()>=deadline:raise RuntimeError("Time budget reached; incomplete results were not classified. Reduce routes/requests or increase budget.")

def observe(base, route, timeout, deadline, cancel, rng):
    check_deadline(deadline,cancel); port=urlsplit(base).port
    tid=uuid.uuid4().hex; sid=uuid.uuid4().hex[:16]
    end=min(deadline,time.monotonic()+timeout)
    # Retry only local pre-send bind collisions, never retry an issued HTTP request.
    for _ in range(25):
        remain=end-time.monotonic()
        if remain<=0:break
        conn=http.client.HTTPConnection('127.0.0.1',port,timeout=remain,source_address=('127.0.0.1',rng.randrange(33000,48000)) if os.name=='nt' else None)
        t=time.perf_counter_ns()
        try:conn.connect()
        except OSError as exc:
            conn.close()
            if getattr(exc,'winerror',None) in (10048,10013,10049,10055):continue
            return dict(ms=(time.perf_counter_ns()-t)/1e6,status=0,hash=None,trace=tid,error="connection failed")
        try:
            conn.sock.settimeout(max(.01,end-time.monotonic()))
            conn.request('GET',route,headers={'Connection':'close','Accept':'*/*','Accept-Encoding':'identity','traceparent':f'00-{tid}-{sid}-01','User-Agent':'TraceDelta/2 local test'})
            res=conn.getresponse()
            # Read bounded chunks and enforce a total elapsed deadline, not just a per-read timeout.
            digest=hashlib.sha256(); count=0; truncated=False
            while True:
                left=end-time.monotonic()
                if left<=0:raise TimeoutError()
                if conn.sock:conn.sock.settimeout(max(.01,left))
                chunk=res.read1(16384)
                if not chunk:break
                count+=len(chunk)
                if count>MAX_BODY:truncated=True;break
                digest.update(chunk)
            return dict(ms=(time.perf_counter_ns()-t)/1e6,status=res.status,hash=None if truncated else digest.hexdigest(),trace=tid,error="response exceeded 1 MiB" if truncated else None)
        except (OSError,http.client.HTTPException,ValueError):
            return dict(ms=(time.perf_counter_ns()-t)/1e6,status=0,hash=None,trace=tid,error="request failed or timed out")
        finally:conn.close()
    return dict(ms=timeout*1000,status=0,hash=None,trace=tid,error="local port allocation failed")

def run_block(urls,route,cfg,deadline,cancel,seed,progress=lambda x:None):
    rng=random.Random(seed); rows={k:[] for k in urls}; keys=list(urls)
    for k,u in urls.items():
        for _ in range(cfg.warmup):observe(u,route.path,cfg.timeout,deadline,cancel,rng)
    for i in range(cfg.pairs):
        # Alternating randomized round order; each round measures every version at matched sample counts.
        order=keys[:] if i%2==0 else keys[::-1]
        if i//2%2:order=order[1:]+order[:1]
        for k in order:
            batch=[]
            for _ in range(cfg.requests):
                batch.append(observe(urls[k],route.path,cfg.timeout,deadline,cancel,rng))
                if batch[-1]['status']==0 and sum(x['status']==0 for x in batch)>=3:
                    raise RuntimeError(f"{k}: repeated connection failures on {route.path}. Check the local test server and retry.")
                if cancel.wait(.015):check_deadline(deadline,cancel)
            rows[k].append(batch)
        progress(f"{route.path} · paired block {i+1}/{cfg.pairs}")
    return rows

def compare_rows(rows,a,b,route,cfg,alpha=.05):
    aa,bb=rows[a],rows[b]; flat=lambda x:[v for p in x for v in p]
    left,right=flat(aa),flat(bb)
    invalid=lambda samples:sum(v['status']!=route.expected or v['error'] is not None for v in samples)
    errors_a,errors_b=invalid(left),invalid(right)
    hashes_a={v['hash'] for v in left};hashes_b={v['hash'] for v in right}
    exact_ok=(len(hashes_a)==1 and hashes_a==hashes_b and None not in hashes_a) if route.exact else None
    p=lambda batch:percentile([v['ms'] for v in batch],.95)
    x=[p(batch) for batch in aa]; y=[p(batch) for batch in bb]
    d=[v-u for u,v in zip(x,y)]; mean=statistics.mean(x); new=statistics.mean(y)
    rng=random.Random(134); res=[statistics.mean(rng.choices(d,k=len(d))) for _ in range(2400)]
    ci=[percentile(res,alpha/2),percentile(res,1-alpha/2)]; threshold=max(cfg.min_ms,mean*cfg.min_percent/100)
    jitter=statistics.stdev(x)/max(mean,.001) if len(x)>1 else 0
    if errors_a or errors_b: verdict='functional failure'
    elif exact_ok is False:verdict='response mismatch'
    elif ci[0]>threshold:verdict='regression'
    elif ci[1]<-threshold:verdict='improvement'
    elif ci[0]>=-threshold and ci[1]<=threshold:verdict='within tolerance'
    else:verdict='inconclusive'
    return dict(status=verdict,baseline=mean,candidate=new,delta=new-mean,delta_pct=100*(new-mean)/max(mean,.001),ci=ci,threshold=threshold,pairs=len(x),samples=len(left),base_blocks=x,cand_blocks=y,invalid_base=errors_a,invalid_candidate=errors_b,exact_match=exact_ok,baseline_jitter=jitter,confidence=1-alpha)

def clean_compare(body, forbidden):
    require_authorized(body)
    body.baseline=target(body.baseline,forbidden);body.candidate=target(body.candidate,forbidden)
    if body.baseline==body.candidate:raise ValueError("Supply two distinct local ports; use the built-in Demo for practice.")
    if len({r.path for r in body.routes})!=len(body.routes):raise ValueError("Remove duplicate routes.")
    for r in body.routes:path_valid(r.path)
    return body

def compare_project(cfg,deadline,cancel,progress):
    results=[]
    for i,r in enumerate(cfg.routes):
        rows=run_block({'baseline':cfg.baseline,'candidate':cfg.candidate},r,cfg,deadline,cancel,917+i,progress)
        result=compare_rows(rows,'baseline','candidate',r,cfg,.05/len(cfg.routes))
        # A single independent confirmation if first estimate straddles threshold.
        # Keep both results separate; do not pool adaptively selected runs.
        confirm=None
        if result['status']=='inconclusive' and time.monotonic()+max(5, sum(sum(v['ms'] for v in b) for blocks in rows.values() for b in blocks)/1000+cfg.requests*cfg.pairs*.04)<deadline:
            progress(f"{r.path} · independent confirmation")
            try:
                extra=run_block({'baseline':cfg.baseline,'candidate':cfg.candidate},r,cfg,deadline,cancel,303+i,progress)
                confirm=compare_rows(extra,'baseline','candidate',r,cfg,.05/len(cfg.routes)); result['confirmation']=confirm
                # Report confirmation separately; initial inconclusive not silently replaced.
                result['confirmation_samples']=extra
            except RuntimeError:
                if cancel.is_set():raise
                result['confirmation_note']='Confirmation not completed within available budget.'
        results.append(dict(path=r.path,comparison=result,measurements=rows))
    return dict(schema=2,source='local application',created=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),config=cfg.model_dump(exclude={'authorized','client_id'}),environment={'system':platform.system(),'architecture':platform.machine(),'logical_cpu':os.cpu_count(),'runtime':platform.python_version()},routes=results,limitations=['Read-only GET; request-level latency includes local client/network and bounded response reading.','Intervals are bootstrap estimates over matched blocks; small samples are exploratory.','Status-only mode does not establish semantic equivalence. Same-host testing reduces but does not eliminate noise.','No production changes, external requests, source execution, or remote data upload.'])

def collect_traces(report,obj):
    mapping={}
    for route in report['routes']:
        for version,blocks in route['measurements'].items():
            for batch in blocks:
                for v in batch:mapping[v['trace']]=(route['path'],version)
    grouped={}; count=0; seen=set()
    def attr(items):
        return {x.get('key'):x.get('value',{}).get('stringValue','') for x in items if isinstance(x,dict) and isinstance(x.get('value'),dict)}
    for resource in obj.get('resourceSpans',[]):
        svc=str(attr(resource.get('resource',{}).get('attributes',[])).get('service.name','unknown'))[:100]
        for scope in resource.get('scopeSpans',[]):
            for span in scope.get('spans',[]):
                tid=str(span.get('traceId','')).lower(); sid=str(span.get('spanId','')).lower()
                if tid not in mapping or not re.fullmatch('[0-9a-f]{16}',sid) or (tid,sid) in seen:continue
                try:start=int(span['startTimeUnixNano']);end=int(span['endTimeUnixNano'])
                except (ValueError,TypeError,KeyError):continue
                if not 0<=end-start<=300_000_000_000:continue
                seen.add((tid,sid)); count+=1
                if count>10000:raise ValueError("Only up to 10,000 matching spans can be imported.")
                props=attr(span.get('attributes',[]))
                source=str(props.get('code.file.path',props.get('code.filepath','')))[:240].replace('\\','/')
                # Only keep a source basename; names are provided by the instrumented application.
                source=source.rsplit('/',1)[-1]
                grouped.setdefault(tid,[]).append(dict(id=sid,parent=str(span.get('parentSpanId','')).lower(),start=start,end=end,op=str(span.get('name','unnamed'))[:150],service=svc,source=source))
    # Per-trace operation self-time: subtract the union of direct children only when
    # intervals are within the same service clock. Do not assert a global critical path.
    agg={}; coverage={}
    for tid,spans in grouped.items():
        route,version=mapping[tid]; coverage.setdefault(route,{}).setdefault(version,0);coverage[route][version]+=1
        ops={}
        for s in spans:
            intervals=sorted((max(s['start'],c['start']),min(s['end'],c['end'])) for c in spans if c['parent']==s['id'] and c['service']==s['service'] and c['start']>=s['start'] and c['end']<=s['end'])
            union=0; last=s['start']
            for lo,hi in intervals:
                if hi>max(lo,last):union+=hi-max(lo,last)
                last=max(last,hi)
            key=(s['service'],s['op'],s['source']);ops[key]=ops.get(key,0)+(s['end']-s['start']-union)/1e6
        for key,ms in ops.items():agg.setdefault((route,*key),{}).setdefault(version,[]).append(ms)
    output=[]
    for (route,svc,op,source),sides in agg.items():
        a=sides.get('baseline',[]);b=sides.get('candidate',[])
        if not a or not b:continue
        output.append(dict(route=route,service=svc,operation=op,source=source,baseline=statistics.median(a),candidate=statistics.median(b),delta=statistics.median(b)-statistics.median(a),samples=[len(a),len(b)]))
    return dict(matched_spans=count,matched_traces=len(grouped),coverage=coverage,operations=sorted(output,key=lambda x:x['delta'],reverse=True)[:100],note='Only injected trace IDs matched. Per-operation self-time is same-service approximation, not causal proof; unequal trace coverage can bias ranks.')

def git_metadata(info):
    p=Path(info.folder).expanduser()
    if str(p).startswith(('\\\\','//')) or not p.is_absolute() or not p.is_dir():raise ValueError("Select an absolute local Git checkout folder.")
    git=shutil.which('git') or (r'C:\Program Files\Git\cmd\git.exe' if os.name=='nt' else None)
    if not git:raise ValueError("Git isn't installed. The URL comparison still works without Git.")
    def run(args):
        cp=subprocess.run([git,'--no-optional-locks','-C',str(p),'-c','core.fsmonitor=false',*args],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15)
        if cp.returncode:raise ValueError("Unable to read Git revisions. Use valid local commits in a trusted checkout.")
        return cp.stdout
    def sha(ref):
        if not re.fullmatch(r'[A-Za-z0-9_./~^-]{1,100}',ref) or ref.startswith('-'):raise ValueError("Use a commit hash or normal local Git reference.")
        return run(['rev-parse','--verify','--end-of-options',ref+'^{commit}']).strip()
    a,b=sha(info.baseline),sha(info.candidate)
    files=run(['diff','--no-ext-diff','--no-textconv','--name-status',a,b,'--']).splitlines()
    return dict(baseline=a,candidate=b,files=files[:200],truncated=len(files)>200,note='Read-only metadata; TraceDelta does not run, check out, or change repository code.')

def variants_plan(report,body,cfg,forbidden,deadline,cancel,progress):
    require_authorized(body)
    route=next((r for r in cfg.routes if r.path==body.route),None)
    if not route:raise ValueError("Choose a measured route.")
    if len({v.label for v in body.variants})!=len(body.variants):raise ValueError("Variant names must be distinct.")
    if len({tuple(sorted(set(v.restores))) for v in body.variants})!=len(body.variants):raise ValueError("Each restoration set must be distinct.")
    for v in body.variants:
        v.url=target(v.url,forbidden)
        if v.url in (cfg.baseline,cfg.candidate):raise ValueError("Variant needs its own local test port.")
        if any(not s.strip() or len(s)>100 for s in v.restores):raise ValueError("Use short, nonempty restoration labels.")
    if len({v.url for v in body.variants})!=len(body.variants):raise ValueError("Variant servers must use distinct ports.")
    ops=[x for x in report.get('trace_analysis',{}).get('operations',[]) if x['route']==route.path and x['delta']>0]
    def weight(v):
        # Score by linked trace-change hints per user-estimated cost; ties prioritize
        # single restorations. No trace => cost-first, no invented confidence.
        hints=sum(x['delta'] for x in ops if any(t.lower() in (x['service']+' '+x['operation']+' '+x['source']).lower() for t in v.restores))
        return (1+hints)/v.cost/(1+.15*(len(v.restores)-1))
    ordered=sorted(body.variants,key=weight,reverse=True)
    trials=[];pending=[]
    # When two single restorations and their joint restoration are available,
    # share the expensive matched blocks across the whole 2x2 experiment.
    # This makes the interaction contrast directly paired, instead of
    # subtracting measurements from unrelated trials.
    selected=ordered[:body.budget]
    singles=[v for v in selected if len(set(v.restores))==1]
    pairset=None
    for i,a in enumerate(singles):
        for b in singles[i+1:]:
            both=set(a.restores)|set(b.restores)
            joint=next((v for v in selected if set(v.restores)==both),None)
            if joint and len(both)==2:pairset=(a,b,joint);break
        if pairset:break
    factorial=None;completed=set()
    if pairset:
        a,b,j=pairset
        progress('Running shared-block factorial experiment: '+a.label+' / '+b.label)
        try:
            rows=run_block({'baseline':cfg.baseline,'candidate':cfg.candidate,'restore_a':a.url,'restore_b':b.url,'joint':j.url},route,cfg,deadline,cancel,981,progress)
            alpha=.05/(2*body.budget+2)
            original=compare_rows(rows,'baseline','candidate',route,cfg,alpha)
            for v,k in zip(pairset,('restore_a','restore_b','joint')):
                c=compare_rows(rows,'candidate',k,route,cfg,alpha)
                residual=compare_rows(rows,'baseline',k,route,cfg,alpha)
                support='supported' if c['status']=='improvement' and original['status']=='regression' else 'not established'
                trials.append(dict(label=v.label,url=v.url,restores=v.restores,priority=weight(v),cost=v.cost,comparison=c,residual=residual,original=original,support=support,measurements=rows))
                completed.add(v.label)
            q=lambda batch:percentile([v['ms'] for v in batch],.95)
            contrasts=[q(ab)-q(a_only)-q(b_only)+q(neither) for ab,a_only,b_only,neither in zip(rows['candidate'],rows['restore_b'],rows['restore_a'],rows['joint'])]
            rng=random.Random(843)
            boot=[statistics.mean(rng.choices(contrasts,k=len(contrasts))) for _ in range(2400)]
            ci=[percentile(boot,alpha/2),percentile(boot,1-alpha/2)]
            tolerance=max(cfg.min_ms,statistics.mean(q(x) for x in rows['joint'])*cfg.min_percent/100)
            equivalent=all(compare_rows(rows,'joint',k,route,cfg,alpha)['status'] not in ('functional failure','response mismatch') for k in ('candidate','restore_a','restore_b')) and route.exact
            state='non-additive latency effect supported' if equivalent and (ci[0]>tolerance or ci[1]<-tolerance) else 'interaction inconclusive'
            factorial=dict(restorations=[a.restores[0],b.restores[0]],contrast=statistics.mean(contrasts),ci=ci,tolerance=tolerance,status=state,exact_equivalence=equivalent,blocks=len(contrasts),interpretation='AB − A − B + neither, using the same matched blocks. Positive suggests amplification; negative suggests overlapping/masking effects. Only valid if the supplied versions differ as declared; does not prove an arbitrary code cause.')
        except RuntimeError as ex:
            if cancel.is_set():raise
            pending.extend({'label':v.label,'reason':str(ex)} for v in pairset)
            completed.update(v.label for v in pairset)

    for i,v in enumerate(ordered):
        if v.label in completed:continue
        if i>=body.budget:
            pending.append({'label':v.label,'reason':'experiment budget'});continue
        if time.monotonic()+max(4,cfg.pairs*cfg.requests*.10)>deadline:
            pending.append({'label':v.label,'reason':'remaining estimated time'});continue
        progress('Testing restoration: '+v.label)
        try:
            rows=run_block({'baseline':cfg.baseline,'candidate':cfg.candidate,'restored':v.url},route,cfg,deadline,cancel,522+i,progress)
        except RuntimeError as exc:
            if cancel.is_set():raise
            pending.append({'label':v.label,'reason':str(exc)});break
        alpha=.05/(2*max(1,body.budget))
        c=compare_rows(rows,'candidate','restored',route,cfg,alpha)
        b=compare_rows(rows,'baseline','restored',route,cfg,alpha)
        original=compare_rows(rows,'baseline','candidate',route,cfg,alpha)
        support='supported' if c['status']=='improvement' and original['status']=='regression' else 'not established'
        trials.append(dict(label=v.label,url=v.url,restores=v.restores,priority=weight(v),cost=v.cost,comparison=c,residual=b,original=original,support=support,measurements=rows))
    joint=[]
    for t in trials:
        restore=set(t['restores'])
        if len(restore)<2 or t['support']!='supported':continue
        singles=[s for s in trials if len(s['restores'])==1 and set(s['restores'])<=restore]
        if len(singles)==len(restore) and all(s['support']!='supported' for s in singles):
            joint.append(t['label']+': joint restoration supported while tested single restorations were not established. Interaction remains a hypothesis; a full factorial test is needed.')
    return dict(route=body.route,budget=body.budget,trials=trials,untested=pending,joint_notes=joint,factorial=factorial,note='Variant servers are supplied by the developer. Ranking uses imported trace-name/source matches and cost, not proof of a code-level cause. All trials compare matching workloads; estimated time budget is bounded.')

def verify_fix(cfg,url,deadline,cancel,progress):
    results=[]
    for i,r in enumerate(cfg.routes):
        rows=run_block({'baseline':cfg.baseline,'candidate':cfg.candidate,'fixed':url},r,cfg,deadline,cancel,880+i,progress)
        alpha=.05/(3*len(cfg.routes))
        old=compare_rows(rows,'baseline','candidate',r,cfg,alpha);res=compare_rows(rows,'baseline','fixed',r,cfg,alpha);change=compare_rows(rows,'candidate','fixed',r,cfg,alpha)
        status='restored within tolerance' if old['status']=='regression' and change['status']=='improvement' and res['status'] in ('within tolerance','improvement') else 'not established'
        if old['status']=='within tolerance' and res['status']=='within tolerance':status='healthy route preserved'
        if res['status']=='regression' and old['status']!='regression':status='new regression'
        if res['status'] in ('functional failure','response mismatch'):status='functional check failed'
        results.append(dict(path=r.path,status=status,original=old,residual=res,change=change,measurements=rows))
    return dict(url=url,routes=results,note='Verified against the baseline on read-only endpoints. Not a substitute for application functional tests or memory profiling.')

def register_workspace(app,root,shared_executor,shared_lock,shared_jobs):
    root=Path(root)/'workspace';root.mkdir(exist_ok=True,parents=True)
    from .demo import DemoLab
    demo=DemoLab()
    from contextlib import asynccontextmanager
    previous_lifespan=app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(application):
        async with previous_lifespan(application):
            try:yield
            finally:demo.close()
    app.router.lifespan_context=lifespan
    states={}; cancellations={}; idempotency={}
    @app.post('/api/workspace/demo/{scenario}')
    def prepare_demo(scenario:str):
        with shared_lock:
            if any(not j.done() for j in shared_jobs.values()):raise HTTPException(409,'Wait for the ongoing investigation before preparing another scenario.')
            try:return demo.prepare(scenario)
            except (ValueError,OSError) as e:raise HTTPException(422,str(e))
    def read(id):
        try:uuid.UUID(id)
        except (ValueError,TypeError):raise HTTPException(404,'Unknown investigation')
        p=root/id/'report.json'
        if not p.is_file():raise HTTPException(404,'No completed result')
        return json.loads(p.read_text(encoding='utf-8'))
    def save(id,obj):
        folder=root/id;folder.mkdir(exist_ok=True)
        tmp=folder/'report.tmp';tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding='utf-8');tmp.replace(folder/'report.json')
    def forbidden(request):
        return (int(request.url.port or 80),)
    def launch(fn,action,report_id=None,seconds=180,key=''):
        with shared_lock:
            idem=(action,report_id,key)
            if key and idem in idempotency:return idempotency[idem]
            if any(not j.done() for j in shared_jobs.values()):raise HTTPException(409,'An investigation is already running.')
            id=uuid.uuid4().hex; cancel=threading.Event();cancellations[id]=cancel
            states[id]={'status':'running','progress':'Preparing matching test blocks','action':action,'report_id':report_id or id}
            def progress(note):states[id]['progress']=str(note)
            def work():
                try:
                    report=fn(time.monotonic()+seconds,cancel,progress)
                    if cancel.is_set():raise RuntimeError('Cancelled by user.')
                    save(report_id or id,report);states[id].update(status='complete',progress='Evidence saved')
                except Exception as ex:states[id].update(status='cancelled' if cancel.is_set() else 'failed',error=str(ex)[:400])
            shared_jobs[id]=shared_executor.submit(work)
            result={'job':id,'report_id':report_id or id}
            if key:idempotency[idem]=result
            return result
    def invalid(e):raise HTTPException(422,str(e))
    @app.post('/api/workspace/compare',status_code=202)
    def start(body:Comparison,request:Request):
        try:cfg=clean_compare(body,forbidden(request))
        except ValueError as e:invalid(e)
        setup=None
        if cfg.demo_session:
            try:
                setup=demo.get(cfg.demo_session)
                if (cfg.baseline,cfg.candidate)!=(setup['config']['baseline'],setup['config']['candidate']):raise ValueError('Demo must use its managed targets.')
                if any(r.path not in ('/catalogue','/health') for r in cfg.routes):raise ValueError('Choose a built-in demo endpoint.')
            except ValueError as e:invalid(e)
        def work(d,c,p):
            report=compare_project(cfg,d,c,p)
            if setup:
                report['source']='demo lab';report['demo']=setup
                report['limitations'].append('Built-in fictional catalogue and intentionally introduced delays; real loopback HTTP timings, not an independent production benchmark.')
                report['trace_analysis']=collect_traces(report,demo.traces(cfg.demo_session))
            return report
        return launch(work,'compare',seconds=cfg.seconds,key=cfg.client_id)
    @app.get('/api/workspace/jobs/{id}')
    def status(id:str):
        if id not in states:raise HTTPException(404,'Unknown job')
        return states[id]
    @app.post('/api/workspace/jobs/{id}/cancel')
    def cancel(id:str):
        if id not in cancellations:raise HTTPException(404,'Unknown job')
        cancellations[id].set();return {'status':'cancellation requested'}
    @app.get('/api/workspace/history')
    def history():
        entries=[]
        for folder in sorted(root.iterdir(),key=lambda p:p.stat().st_mtime,reverse=True)[:50]:
            try:
                r=read(folder.name);entries.append({'id':folder.name,'name':r['config']['name'],'created':r['created'],'source':r.get('source','local application'),'regressions':sum(x['comparison']['status']=='regression' for x in r['routes'])})
            except Exception:continue
        return entries
    @app.get('/api/workspace/reports/{id}')
    def get(id:str):return read(id)
    @app.get('/api/workspace/reports/{id}/export')
    def export(id:str):
        read(id);return FileResponse(root/id/'report.json',filename='tracedelta-evidence.json',media_type='application/json')
    @app.post('/api/workspace/reports/{id}/git')
    def git(id:str,body:GitInfo):
        report=read(id)
        with shared_lock:
            if any(not j.done() for j in shared_jobs.values()):raise HTTPException(409,'Wait for the ongoing investigation.')
            try:report['git']=git_metadata(body)
            except (ValueError,subprocess.TimeoutExpired,OSError) as e:invalid(e)
            save(id,report)
        return report['git']
    @app.post('/api/workspace/reports/{id}/traces')
    async def traces(id:str,request:Request):
        body=bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>8*1024*1024:raise HTTPException(413,'Maximum OTLP JSON upload is 8 MiB.')
        with shared_lock:
            if any(not j.done() for j in shared_jobs.values()):raise HTTPException(409,'Wait for the ongoing investigation.')
            report=read(id)
            try:report['trace_analysis']=collect_traces(report,json.loads(body))
            except (ValueError,KeyError,AttributeError,TypeError) as e:invalid(ValueError('Invalid OTLP JSON: '+str(e)[:150]))
            save(id,report)
        return report['trace_analysis']
    @app.post('/api/workspace/reports/{id}/diagnose',status_code=202)
    def diagnose(id:str,body:Diagnosis,request:Request):
        report=read(id);cfg=Comparison(**report['config']);blocked=forbidden(request)
        try:
            require_authorized(body)
            for v in body.variants:target(v.url,blocked)
            if cfg.demo_session:
                setup=demo.get(cfg.demo_session)
                allowed={v['url']:set(v['restores']) for v in setup['variants']}
                if any(v.url not in allowed or set(v.restores)!=allowed[v.url] for v in body.variants):raise ValueError('Use the provided demo restoration targets and labels.')
        except ValueError as e:invalid(e)
        def work(d,c,p):
            report['diagnosis']=variants_plan(report,body,cfg,blocked,d,c,p);return report
        return launch(work,'diagnose',id,body.seconds,key=body.client_id)
    @app.post('/api/workspace/reports/{id}/fix',status_code=202)
    def fix(id:str,body:Fix,request:Request):
        report=read(id);cfg=Comparison(**report['config'])
        try:
            require_authorized(body);url=target(body.url,forbidden(request))
            if url in (cfg.baseline,cfg.candidate):raise ValueError('Supply a distinct fixed-version server.')
            if cfg.demo_session and url!=demo.get(cfg.demo_session)['fix']:raise ValueError('Use the provided demo fixed version.')
        except ValueError as e:invalid(e)
        def work(d,c,p):report['fix']=verify_fix(cfg,url,d,c,p);return report
        return launch(work,'fix',id,cfg.seconds,key=body.client_id)
