"""Stockroom, an independent read-only inventory API. No TraceDelta dependency."""
import argparse,json,os,re,socket,sqlite3,threading,time,uuid,sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parent))
from service import inventory
class Server(ThreadingHTTPServer):
    allow_reuse_address=False
    daemon_threads=True
    def server_bind(self):
        if os.name=='nt':self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,required=True);parser.add_argument('--db',type=Path,required=True);parser.add_argument('--spans',type=Path,required=True)
    args=parser.parse_args();lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def log_message(self,*a):pass
        def do_GET(self):
            start=time.time_ns();parent=uuid.uuid4().hex[:16];children=[]
            def span(name,source,fn,*args):
                begin=time.time_ns()
                try:return fn(*args)
                finally:children.append((name,source,begin,time.time_ns()))
            if self.path=='/api/health':
                content={'status':'healthy'};code=200
            elif self.path=='/api/inventory':
                connection=sqlite3.connect(args.db.resolve().as_uri()+'?mode=ro',uri=True)
                try:content={'warehouse':'Bengaluru','items':inventory(connection,span)};code=200
                finally:connection.close()
            elif self.path=='/api/version':
                content={'service':'stockroom'};code=200
            else:content={'error':'not found'};code=404
            encoded=json.dumps(content,sort_keys=True,separators=(',',':')).encode()
            parts=self.headers.get('traceparent','').split('-')
            if len(parts)==4 and re.fullmatch('[0-9a-f]{32}',parts[1]) and re.fullmatch('[0-9a-f]{16}',parts[2]):
                def record(name,source,a,b,sid,par):
                    return dict(traceId=parts[1],spanId=sid,parentSpanId=par,name=name,startTimeUnixNano=str(a),endTimeUnixNano=str(b),attributes=[{'key':'code.file.path','value':{'stringValue':source}}])
                rows=[record('GET '+self.path,'api_server.py',start,time.time_ns(),parent,parts[2])]
                rows.extend(record(n,s,a,b,uuid.uuid4().hex[:16],parent) for n,s,a,b in children)
                with lock:
                    with args.spans.open('a',encoding='utf-8') as f:
                        for row in rows:f.write(json.dumps(row)+'\n')
            self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(encoded)));self.end_headers()
            try:self.wfile.write(encoded)
            except OSError:pass
    with Server(('127.0.0.1',args.port),Handler) as server:server.serve_forever()
if __name__=='__main__':main()
