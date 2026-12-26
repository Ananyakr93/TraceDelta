"""TraceDelta example. Six independent local HTTP versions; fabricated catalogue data,
but actual HTTP and instrumented timings. OTLP JSON is written locally."""
import json, threading, time, socket, os, uuid, re
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
VERSIONS=[(18731,'Healthy',False,False),(18732,'Regressed',True,True),(18733,'Query reverted',False,True),(18734,'Cache reverted',True,False),(18735,'Both reverted',False,False),(18736,'Fixed',False,False)]
TRACE_PATH=Path(__file__).resolve().parents[1]/'data'/'api-example-traces.json'
spans=[];lock=threading.Lock();done=threading.Event()
def trace_writer():
    while not done.wait(.7):
        with lock:snapshot=spans[-4000:]
        payload={'resourceSpans':[{'resource':{'attributes':[{'key':'service.name','value':{'stringValue':'catalogue-api'}}]},'scopeSpans':[{'spans':snapshot}]}]}
        try:
            TRACE_PATH.parent.mkdir(exist_ok=True);tmp=TRACE_PATH.with_suffix('.tmp');tmp.write_text(json.dumps(payload),encoding='utf-8');tmp.replace(TRACE_PATH)
        except OSError:pass
def handler(query_change,cache_change):
    class Handler(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def log_message(self,*a):pass
        def do_GET(self):
            start=time.time_ns();query_start=None
            if self.path=='/health':data={'status':'ok'};code=200
            elif self.path=='/catalogue':
                query_start=time.time_ns()
                if query_change and cache_change:time.sleep(.105)
                elif query_change or cache_change:time.sleep(.004)
                query_end=time.time_ns()
                data={'items':[{'id':1,'price':250},{'id':2,'price':499}],'currency':'INR'};code=200
            else:data={'error':'unknown path'};code=404
            body=json.dumps(data,sort_keys=True).encode()
            self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            parts=self.headers.get('traceparent','').split('-')
            if len(parts)==4 and re.fullmatch('[0-9a-f]{32}',parts[1]):
                parent=uuid.uuid4().hex[:16]
                def span(name,s,e,sid,par):
                    return dict(traceId=parts[1],spanId=sid,parentSpanId=par,name=name,startTimeUnixNano=str(s),endTimeUnixNano=str(e),attributes=[{'key':'code.file.path','value':{'stringValue':'api_example.py'}}])
                with lock:
                    spans.append(span('GET '+self.path,start,time.time_ns(),parent,parts[2]))
                    if query_start is not None:spans.append(span('query.cache.lookup',query_start,query_end,uuid.uuid4().hex[:16],parent))
                    if len(spans)>4000:del spans[:-4000]
    return Handler
class ExclusiveServer(ThreadingHTTPServer):
    allow_reuse_address=False
    def server_bind(self):
        if os.name=='nt':self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()
def main():
    servers=[]
    try:
        for port,label,q,c in VERSIONS:
            http=ExclusiveServer(('127.0.0.1',port),handler(q,c));servers.append(http)
            threading.Thread(target=http.serve_forever,daemon=True).start()
            print(f'{label:<18} http://127.0.0.1:{port}/catalogue',flush=True)
        threading.Thread(target=trace_writer,daemon=True).start()
        print('\nAll six local test versions ready. Open TraceDelta, click Fill example, and authorize read-only testing.\nTrace export: '+str(TRACE_PATH)+'\nKeep this window open. Ctrl+C stops all example servers.',flush=True)
        while True:time.sleep(1)
    except KeyboardInterrupt:pass
    except OSError as e:print('Unable to start example:',e)
    finally:
        done.set()
        for s in servers:s.shutdown();s.server_close()
if __name__=='__main__':main()
