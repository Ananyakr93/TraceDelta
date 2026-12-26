"""Managed demonstration APIs. Real loopback HTTP, fictional catalogue, injected delays."""
from __future__ import annotations
import json, os, re, socket, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCENARIOS = {
    "interaction": ("Query + cache interaction", "Two individually small changes amplify each other only when both are enabled."),
    "query": ("Slow database query", "A query change adds latency even without the cache change."),
    "clean": ("Healthy release", "Both versions respond identically; evaluate a no-regression control."),
}
class Server(ThreadingHTTPServer):
    allow_reuse_address=False
    daemon_threads=True
    def server_bind(self):
        if os.name=="nt": self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()

class DemoLab:
    def __init__(self):
        self.sessions={}; self.scenarios={}; self.lock=threading.Lock()
    def prepare(self, scenario):
        if scenario not in SCENARIOS: raise ValueError("Choose a built-in scenario.")
        with self.lock:
            if scenario in self.scenarios: return self.sessions[self.scenarios[scenario]]["setup"]
            token=uuid.uuid4().hex
            servers=[]; spans=[]; guard=threading.Lock()
            def make_handler(query,cache):
                class Handler(BaseHTTPRequestHandler):
                    protocol_version="HTTP/1.1"
                    def log_message(self,*a): pass
                    def do_GET(self):
                        begin=time.time_ns(); child_start=None
                        if self.path=="/catalogue":
                            child_start=time.time_ns()
                            delay=.105 if scenario=="interaction" and query and cache else .004 if scenario=="interaction" and (query or cache) else .085 if scenario=="query" and query else 0
                            if delay: time.sleep(delay)
                            child_end=time.time_ns()
                            data={"items":[{"id":1,"price":250},{"id":2,"price":499}],"currency":"INR"}; code=200
                        elif self.path=="/health": data={"status":"ok"}; code=200
                        else: data={"error":"unknown endpoint"}; code=404
                        body=json.dumps(data,sort_keys=True).encode()
                        # Span times describe actual work; record before returning the body.
                        parts=self.headers.get("traceparent","").split("-")
                        if len(parts)==4 and re.fullmatch("[0-9a-f]{32}",parts[1]) and re.fullmatch("[0-9a-f]{16}",parts[2]):
                            parent=uuid.uuid4().hex[:16]
                            def span(name,start,end,sid,par,source):
                                return dict(traceId=parts[1],spanId=sid,parentSpanId=par,name=name,startTimeUnixNano=str(start),endTimeUnixNano=str(end),attributes=[{"key":"code.file.path","value":{"stringValue":source}}])
                            with guard:
                                spans.append(span("GET "+self.path,begin,time.time_ns(),parent,parts[2],"demo.py"))
                                if child_start is not None: spans.append(span("query.cache.lookup",child_start,child_end,uuid.uuid4().hex[:16],parent,"demo.py"))
                                if len(spans)>6000: del spans[:-6000]
                        self.send_response(code); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers()
                        try:self.wfile.write(body)
                        except OSError:pass
                return Handler
            try:
                for q,c in [(False,False),(True,True),(False,True),(True,False),(False,False),(False,False)]:
                    server=Server(("127.0.0.1",0),make_handler(q,c));servers.append(server);threading.Thread(target=server.serve_forever,daemon=True).start()
            except OSError:
                for s in servers:s.shutdown();s.server_close()
                raise
            urls=["http://127.0.0.1:"+str(s.server_port) for s in servers]
            name,description=SCENARIOS[scenario]
            setup=dict(id=token,scenario=scenario,name=name,description=description,config=dict(name="Demo: "+name,baseline=urls[0],candidate=urls[1],routes=[dict(path="/catalogue",expected=200,exact=True),dict(path="/health",expected=200,exact=True)],pairs=6,requests=4,warmup=1,min_ms=35,min_percent=10,timeout=2,seconds=180,demo_session=token),variants=[dict(label="Restore query",url=urls[2],restores=["query"],cost=1),dict(label="Restore cache",url=urls[3],restores=["cache"],cost=1),dict(label="Restore both",url=urls[4],restores=["query","cache"],cost=1)],fix=urls[5])
            self.sessions[token]=dict(setup=setup,servers=servers,spans=spans,guard=guard);self.scenarios[scenario]=token
            return setup
    def get(self,token):
        if token not in self.sessions: raise ValueError("This demo session is no longer running. Start a fresh demo comparison; past reports are still readable.")
        return self.sessions[token]["setup"]
    def traces(self,token):
        data=self.sessions[token]
        with data["guard"]: snapshot=list(data["spans"])
        return {"resourceSpans":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"demo-catalogue-api"}}]},"scopeSpans":[{"spans":snapshot}]}]}
    def close(self):
        for session in self.sessions.values():
            for s in session["servers"]:s.shutdown();s.server_close()
