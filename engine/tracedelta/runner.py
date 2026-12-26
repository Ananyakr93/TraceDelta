"""Isolated process-based lab. No caller-supplied remote endpoint or shell commands."""
import concurrent.futures as cf
import http.client
import hashlib,json,os,random,socket,subprocess,sys,time,uuid,signal
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlparse
from urllib.error import HTTPError,URLError
from .stats import summary
from .store import dump
FAULTS=("network","retry","db-fault","pool","cpu")
ROLES=("inventory","payment","shipping","proxy","checkout")

def digest(value):return hashlib.sha256(dump(value).encode()).hexdigest()
def validate_faults(faults):
    if not isinstance(faults,dict) or set(faults)-set(FAULTS):raise ValueError("unknown fault")
    if any(type(v) is not int or not 0<=v<=3 for v in faults.values()):raise ValueError("severity must be 0..3")
    return {k:faults.get(k,0) for k in FAULTS}
def reserve_ports(roles):
    """Hold all sockets until distinct loopback listener ports are allocated."""
    held=[]
    ports={}
    rng=random.SystemRandom()
    try:
        for role in roles:
            for _ in range(128):
                sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
                try:
                    # Use a bounded, nonprivileged listener range on Windows so
                    # test listeners do not compete with the ephemeral client pool.
                    sock.bind(("127.0.0.1",rng.randrange(18000,32000) if os.name=="nt" else 0))
                    held.append(sock)
                    ports[role]=sock.getsockname()[1]
                    break
                except OSError:
                    sock.close()
            else:raise RuntimeError("Could not reserve distinct localhost fixture ports")
        return ports
    finally:
        for sock in held:sock.close()
def windows_fetch(url,timeout=4):
    """Avoid automatic ephemeral-port collisions, retrying only before sending a request."""
    parsed=urlparse(url)
    if parsed.scheme!="http" or parsed.hostname!="127.0.0.1" or parsed.port is None:
        raise ValueError("Windows fixture requests must use loopback HTTP")
    deadline=time.monotonic()+timeout
    rng=random.SystemRandom()
    target=parsed.path or "/"
    if parsed.query:target+="?"+parsed.query
    # Separate the short-lived client sockets from the service-listener range.
    # Each connection binds a random nonprivileged local port and lets Windows
    # reject occupied/reserved choices. Never alter the OS port configuration.
    for _ in range(24):
        remaining=deadline-time.monotonic()
        if remaining<=0:break
        conn=http.client.HTTPConnection(parsed.hostname,parsed.port,
            timeout=remaining,source_address=("127.0.0.1",rng.randrange(33000,48000)))
        try:
            conn.connect()
        except OSError as exc:
            conn.close()
            if getattr(exc,"winerror",None) in (10013,10048,10049,10055):continue
            return 0,{},None
        try:
            if conn.sock:conn.sock.settimeout(max(.01,deadline-time.monotonic()))
            conn.request("GET",target,headers={"Connection":"close"})
            response=conn.getresponse()
            raw=response.read(4096)
            try:body=json.loads(raw)
            except ValueError:body={}
            return response.status,body,response.getheader("X-Trace-ID")
        except (OSError,http.client.HTTPException,ValueError):
            # Once transmission begins, do not hide workload failures by retrying.
            return 0,{},None
        finally:conn.close()
    return 0,{},None

def fetch(url,timeout=4):
    if os.name=="nt":return windows_fetch(url,timeout)
    try:
        with urlopen(url,timeout=timeout) as r:return r.status,json.loads(r.read(4096)),r.headers.get("X-Trace-ID")
    except HTTPError as e:return e.code,{},e.headers.get("X-Trace-ID")
    except (OSError,URLError,ValueError):return 0,{},None
class Lab:
    def __init__(self,binary,folder,run,revision,faults,postgres_dsn=None,max_seconds=60):
        self.binary=str(Path(binary).resolve());self.folder=Path(folder)
        self.run=run;self.revision=revision;self.faults=validate_faults(faults)
        self.dsn=postgres_dsn;self.processes=[];self.ports={};self.logs=[];self.max_seconds=max_seconds
    def __enter__(self):
        self.folder.mkdir(parents=True,exist_ok=False)
        self.ports=reserve_ports(ROLES)
        try:
            for role in ROLES:
                args=[self.binary,"--role",role,"--bind",f"127.0.0.1:{self.ports[role]}","--output",str(self.folder.resolve()),"--run",self.run,"--revision",self.revision]
                for k,v in self.faults.items():args.extend(["--"+k,str(v)])
                args.extend(["--inventory",self.url("proxy"),"--payment",self.url("payment"),"--shipping",self.url("shipping"),"--upstream",self.url("inventory")])
                log=open(self.folder/(role+".log"),"wb");self.logs.append(log)
                env=os.environ.copy()
                if self.dsn:env["TD_PG_DSN"]=self.dsn
                else:env.pop("TD_PG_DSN",None)
                self.processes.append(subprocess.Popen(args,stdout=log,stderr=log,env=env))
            until=time.monotonic()+min(25,self.max_seconds)
            for role,p in zip(ROLES,self.processes):
                while fetch(self.url(role)+"/health",.2)[0]!=200:
                    if p.poll() is not None or time.monotonic()>until:raise RuntimeError(f"fixture {role} failed to start; see {role}.log")
                    time.sleep(.04)
            return self
        except BaseException:
            self.__exit__(None,None,None);raise
    def url(self,role):return f"http://127.0.0.1:{self.ports[role]}"
    def __exit__(self,*_):
        for p in self.processes:
            if p.poll() is None:
                if os.name=="nt":p.terminate()
                else:p.send_signal(signal.SIGTERM)
        for p in self.processes:
            try:p.wait(timeout=5)
            except subprocess.TimeoutExpired:p.kill();p.wait()
        for f in self.logs:f.close()
    def metrics(self):
        result={}
        for role in ROLES:
            code,d,_=fetch(self.url(role)+"/metrics")
            if code==200:result[role]=d
        # process CPU time and peak RSS are available on Linux; heap/goroutines on every platform.
        for role,p in zip(ROLES,self.processes):
            try:
                raw=Path(f"/proc/{p.pid}/stat").read_text().split(") ",1)[1].split()
                result[role]["cpu_seconds"]=(int(raw[11])+int(raw[12]))/os.sysconf("SC_CLK_TCK")
                for line in Path(f"/proc/{p.pid}/status").read_text().splitlines():
                    if line.startswith("VmHWM:"):result[role]["peak_rss_bytes"]=int(line.split()[1])*1024
            except (OSError,KeyError,ValueError,AttributeError):pass
        return result
def one_run(binary,out,faults,*,seed=1,requests=24,rate=40,mode="parallel",revision=None,database=None,postgres_dsn=None):
    if not 4<=requests<=400 or not 1<=rate<=100 or mode not in ("parallel","sequential"):raise ValueError("workload bounds exceeded")
    if postgres_dsn:
        parsed=urlparse(postgres_dsn)
        if parsed.scheme not in ("postgres","postgresql") or parsed.hostname not in ("localhost","127.0.0.1","::1") or parsed.path!="/tracedelta":raise ValueError("PostgreSQL lab requires loopback and dedicated tracedelta database")
    faults=validate_faults(faults);run=uuid.uuid4().hex
    folder=Path(out)/run;rev=revision or hashlib.sha256(Path(binary).read_bytes()).hexdigest()[:16]
    spec={"seed":seed,"requests":requests,"rate":rate,"mode":mode,"route":"/work","warmup":2,"database":"postgresql" if postgres_dsn else "sqlite"}
    rng=random.Random(seed);skus=[rng.randint(1,100000) for _ in range(requests+2)]
    def call(lab,sku):
        start=time.perf_counter()
        code,_,trace=fetch(lab.url("checkout")+f"/work?sku={sku}&mode={mode}")
        return {"ms":(time.perf_counter()-start)*1000,"status":code,"trace_id":trace}
    start_wall=time.monotonic()
    with Lab(binary,folder,run,rev,faults,postgres_dsn) as lab:
        for sku in skus[:2]:call(lab,sku)
        begin=time.monotonic();futures=[];dropped=0
        # Bound outstanding futures; arrivals are scheduled independently of completion.
        with cf.ThreadPoolExecutor(max_workers=24) as pool:
            for i,sku in enumerate(skus[2:]):
                wait=begin+i/rate-time.monotonic()
                if wait>0:time.sleep(wait)
                if sum(not f.done() for f in futures)>=24:dropped+=1;continue
                futures.append(pool.submit(call,lab,sku))
            results=[f.result() for f in futures]
        elapsed=time.monotonic()-begin
        resources=lab.metrics()
    if not results:raise RuntimeError("no completed requests")
    traces={r["trace_id"] for r in results if r["trace_id"]}
    if not traces:
        raise RuntimeError("The workload returned no trace IDs. Check the local service logs and retry the investigation.")
    rows=[]
    for role in ROLES:
        for line in (folder/(role+".jsonl")).read_text().splitlines():
            r=json.loads(line)
            if r["trace_id"] in traces:rows.append(r)
    if not rows:
        raise RuntimeError("No measured trace spans were exported; cannot rank causes from missing evidence.")
    metrics=summary([r["ms"] for r in results]);metrics.update({"error_rate":(sum(r["status"]!=200 for r in results)+dropped)/requests,
        "throughput":len(results)/elapsed,"successful_throughput":sum(r["status"]==200 for r in results)/elapsed,"dropped":dropped,
        "missing_trace":sum(not r["trace_id"] for r in results),"measurement_seconds":elapsed,"runtime_seconds":time.monotonic()-start_wall})
    manifest={"id":run,"revision":rev,"workload":spec,"workload_hash":digest(spec),"config_hash":digest(faults),
              "metrics":metrics,"resources":resources,"source":"measured controlled lab HTTP workload"}
    # Labels stay outside manifest and analysis inputs.
    (folder/"manifest.json").write_text(dump(manifest));(folder/"requests.json").write_text(dump(results))
    (folder/"spans.jsonl").write_text("".join(dump(r)+"\n" for r in rows))
    labels=Path(out)/"labels";labels.mkdir(exist_ok=True)
    (labels/(run+".json")).write_text(dump(faults))
    # bounded storage: remove duplicate role exporters and per-run seeded DB after services stop
    for role in ROLES:(folder/(role+".jsonl")).unlink(missing_ok=True)
    for path in folder.glob("inventory.sqlite*"):path.unlink(missing_ok=True)
    if database:database.ingest(manifest,rows)
    return {"manifest":manifest,"rows":rows,"requests":results,**metrics,"workload_hash":manifest["workload_hash"]}
def paired(binary,out,faults,*,pairs=4,seed=1,requests=24,rate=40,mode="parallel",database=None,postgres_dsn=None,base_binary=None,base_revision=None,candidate_revision=None):
    if not 1<=pairs<=12:raise ValueError("pairs must be 1..12")
    b=[];c=[]
    for i in range(pairs):
        params=dict(seed=seed+i,requests=requests,rate=rate,mode=mode,database=database,postgres_dsn=postgres_dsn)
        args=[(b,base_binary or binary,{},base_revision),(c,binary,faults,candidate_revision)]
        if i%2:args.reverse()
        for dest,exe,f,rev in args:dest.append(one_run(exe,out,f,revision=rev,**params))
    return b,c
def load_run(folder):
    folder=Path(folder);m=json.loads((folder/"manifest.json").read_text())
    return {"manifest":m,"rows":[json.loads(x) for x in (folder/"spans.jsonl").read_text().splitlines()],
            "requests":json.loads((folder/"requests.json").read_text()),**m["metrics"],"workload_hash":m["workload_hash"]}
