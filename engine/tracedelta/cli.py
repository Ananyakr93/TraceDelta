"""Installable CLI and local developer workflows."""
import json,os
from pathlib import Path
from typing import Optional
import typer
from .runner import FAULTS,load_run
from .store import Store
from .report import create,write_reports
from .stats import compare as comparison
from .rank import rank
app=typer.Typer(no_args_is_help=True,help="TraceDelta: trace, compare, diagnose, verify.")
def fault_spec(fault):
    if fault=="none":return {}
    f={}
    for token in fault.split(","):
        key,sep,value=token.partition(":")
        if not sep or key not in FAULTS:raise typer.BadParameter("use network:2,retry:1 or none")
        try:f[key]=int(value)
        except ValueError:raise typer.BadParameter("invalid severity")
        if not 0<=f[key]<=3:raise typer.BadParameter("severity must be 0..3")
    return f
def checked_binary(path):
    if not Path(path).is_file():raise typer.BadParameter("build fixture binary first; see README")
    return path
@app.command()
def init(database:str="data/telemetry.sqlite"):
    if not database.startswith(("postgresql://","postgres://")):Path(database).parent.mkdir(parents=True,exist_ok=True)
    s=Store(database);s.close();typer.echo("Initialized telemetry schema")
@app.command()
def ingest(folder:Path,database:str="data/telemetry.sqlite"):
    r=load_run(folder);s=Store(database)
    try:typer.echo(json.dumps(s.ingest(r["manifest"],r["rows"]),indent=2))
    finally:s.close()
@app.command("ingest-otlp")
def ingest_otlp(source:Path,manifest:Path,database:str="data/telemetry.sqlite"):
    from .otlp import decode
    m=json.loads(manifest.read_text());s=Store(database)
    try:typer.echo(json.dumps(s.ingest(m,decode(source,m["id"],m["revision"])),indent=2))
    finally:s.close()
@app.command()
def collect(binary:str="bin/fixture",out:Path=Path("data/dataset"),profile:str="pilot"):
    from .dataset import collect as go
    go(checked_binary(binary),out,profile)
@app.command()
def train(dataset:Path=Path("data/dataset/dataset.jsonl"),out:Path=Path("data/model")):
    from .ml import train as go
    typer.echo(json.dumps(go(dataset,out),indent=2))
@app.command()
def compare(base:list[Path]=typer.Option(...),candidate:list[Path]=typer.Option(...)):
    typer.echo(json.dumps(comparison([load_run(p) for p in base],[load_run(p) for p in candidate]),indent=2))
@app.command()
def diagnose(base:list[Path]=typer.Option(...),candidate:list[Path]=typer.Option(...)):
    typer.echo(json.dumps(rank([load_run(p) for p in base],[load_run(p) for p in candidate]),indent=2))
@app.command()
def investigate(binary:str="bin/fixture",out:Path=Path("data/investigation"),fault:str="network:2",pairs:int=4,requests:int=24,rate:int=40,budget:int=3,seconds:int=180,seed:int=42,model:Optional[Path]=None,base_binary:Optional[Path]=None,base_revision:Optional[str]=None,candidate_revision:Optional[str]=None,database:Optional[str]=None,postgres_dsn:Optional[str]=None):
    """Run real lab traffic and allowlisted interventions. No external endpoints."""
    result=create(checked_binary(binary),out,fault_spec(fault),pairs=pairs,requests=requests,rate=rate,budget=budget,seconds=seconds,seed=seed,model=model,base_binary=base_binary,base_revision=base_revision,candidate_revision=candidate_revision,db=database,postgres_dsn=postgres_dsn)
    typer.echo(json.dumps(result["comparison"],indent=2));typer.echo(str(out/"report.html"))
@app.command()
def report(source:Path,out:Path=Path("data/export")):
    write_reports(out,json.loads(source.read_text()));typer.echo(str(out/"report.html"))
@app.command()
def benchmark(binary:str="bin/fixture",out:Path=Path("data/benchmark")):
    from .evaluation import evaluate
    typer.echo(json.dumps(evaluate(checked_binary(binary),out),indent=2))
@app.command()
def serve(binary:str="bin/fixture",data:Path=Path("data"),port:int=8765):
    import uvicorn
    from .api import make_app
    uvicorn.run(make_app(binary,data),host="127.0.0.1",port=port,timeout_keep_alive=120)
if __name__=="__main__":app()
