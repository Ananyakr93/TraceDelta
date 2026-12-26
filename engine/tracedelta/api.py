"""Local API. A single background lab job, bounded input, same-origin UI."""
import concurrent.futures,uuid,json,threading,mimetypes
from pathlib import Path
from fastapi import FastAPI,HTTPException,Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse,HTMLResponse
from pydantic import BaseModel,Field
from .runner import validate_faults
from .report import create
class Investigation(BaseModel):
    faults:dict[str,int]=Field(default_factory=lambda:{"network":2})
    pairs:int=Field(default=4,ge=3,le=6)
    requests:int=Field(default=18,ge=8,le=60)
    rate:int=Field(default=40,ge=1,le=80)
    budget:int=Field(default=2,ge=0,le=5)
    seconds:int=Field(default=120,ge=20,le=300)
    seed:int=Field(default=42,ge=0,le=100000)
def make_app(binary,data):
    # The Windows MIME registry can associate .js with text/plain.
    # Register correct web MIME types in this Python process only.
    for extension, media in {
        ".js": "text/javascript", ".mjs": "text/javascript",
        ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml",
    }.items():
        mimetypes.add_type(media, extension, strict=True)
    app=FastAPI(title="TraceDelta",version="2.1.0")
    root=Path(data).resolve();root.mkdir(parents=True,exist_ok=True)
    root=(root/"investigations");root.mkdir(exist_ok=True)
    executor=concurrent.futures.ThreadPoolExecutor(max_workers=1);jobs={};lock=threading.Lock()
    @app.middleware("http")
    async def restrict(request:Request,call_next):
        # Prevent DNS rebinding and drive-by cross-origin POSTs.
        host=request.headers.get("host","").split(":")[0]
        if host not in ("127.0.0.1","localhost","testserver"):return __import__("fastapi").responses.JSONResponse({"detail":"local access only"},403)
        origin=request.headers.get("origin")
        if origin and origin not in ("http://"+request.headers.get("host",""),"https://"+request.headers.get("host","")):
            return __import__("fastapi").responses.JSONResponse({"detail":"same origin required"},403)
        response=await call_next(request)
        if request.url.path in ("/", "/demo", "/index.html") or request.url.path.startswith("/api/"):
            response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response
    def folder(id):
        try:uuid.UUID(id)
        except ValueError:raise HTTPException(404,"not found")
        p=root/id
        if not p.exists() and id not in jobs:raise HTTPException(404,"not found")
        return p
    @app.get("/api/history")
    def history():
        entries=[]
        for p in sorted(root.iterdir(),key=lambda p:p.stat().st_mtime,reverse=True)[:50]:
            try:
                r=json.loads((p/"report.json").read_text(encoding="utf-8"))
                entries.append({"id":p.name,"status":r["comparison"]["status"],"delta_ms":r["comparison"]["delta_ms"],"source":r["source"]})
            except (OSError,ValueError,KeyError):continue
        return entries
    @app.post("/api/investigations",status_code=202)
    def start(body:Investigation):
        if not Path(binary).is_file():raise HTTPException(503,"Build the fixture first (see README)")
        try:faults=validate_faults(body.faults)
        except ValueError as e:raise HTTPException(422,str(e))
        with lock:
            if any(not j.done() for j in jobs.values()):raise HTTPException(409,"A lab job is already running")
            id=uuid.uuid4().hex;params=body.model_dump(exclude={"faults"})
            jobs[id]=executor.submit(create,binary,root/id,faults,**params)
        return {"id":id,"status":"running"}
    @app.get("/api/investigations/{id}")
    def status(id:str):
        p=folder(id);f=jobs.get(id)
        if f is not None:
            if not f.done():return {"status":"running"}
            if f.exception():return {"status":"failed","error":str(f.exception())}
        try:return {"status":"complete","report":json.loads((p/"report.json").read_text(encoding="utf-8"))}
        except OSError:raise HTTPException(404,"report missing")
    @app.get("/api/investigations/{id}/export/{fmt}")
    def export(id:str,fmt:str):
        if fmt not in ("json","md","html"):raise HTTPException(404,"invalid format")
        path=folder(id)/("report."+fmt)
        if not path.is_file():raise HTTPException(404,"report unavailable")
        return FileResponse(path,filename="tracedelta-report."+fmt)
    @app.get("/api/model")
    def model():
        p=Path(data)/"model"/"evaluation.json"
        if not p.is_file():return {"status":"No local model evaluation. Run collect and train."}
        return json.loads(p.read_text(encoding="utf-8"))
    from .workspace import register_workspace
    register_workspace(app, Path(data), executor, lock, jobs)
    @app.get('/demo')
    @app.get('/')
    def workspace_home():
        static=Path(__file__).parent / 'static'
        html=(static/'workspace.html').read_text(encoding='utf-8-sig')
        html=html.replace('<link rel="stylesheet" href="/workspace.css?v=2">','<style>'+ (static/'workspace.css').read_text(encoding='utf-8-sig')+'</style>')
        html=html.replace('<script defer src="/workspace.js?v=2"></script>','')
        html=html.replace('</body>','<script>'+ (static/'workspace.js').read_text(encoding='utf-8-sig')+'</script></body>')
        html=html.replace('</head>','<link rel="icon" href="data:,"></head>')
        return HTMLResponse(html)
    app.mount("/",StaticFiles(directory=Path(__file__).parent/"static",html=True),name="dashboard")
    return app
