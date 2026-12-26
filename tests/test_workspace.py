"""Real socket acceptance tests for the developer workspace."""
import sys, tempfile, threading, time, unittest, uuid, json, socket, os
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from tracedelta.workspace import (Comparison,Route,Diagnosis,Variant,target,path_valid,clean_compare,compare_project,variants_plan,verify_fix,collect_traces,compare_rows)
from tracedelta.api import make_app


used=set()
class ExclusiveServer(ThreadingHTTPServer):
    allow_reuse_address=False
    def server_bind(self):
        if os.name=='nt': self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()
def serve(delay,body=b'{"status":"ok"}'):
    class Handler(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def log_message(self,*a):pass
        def do_GET(self):
            if self.path=='/slow':time.sleep(delay)
            self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    # Bind a distinct explicit port because Windows ephemeral port reuse has occurred.
    for port in range(18811,18930):
        if port in used:continue
        try:server=ExclusiveServer(('127.0.0.1',port),Handler);used.add(port);break
        except OSError:continue
    else:raise RuntimeError('No test ports')
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server,'http://127.0.0.1:'+str(server.server_port)
class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servers=[];cls.urls=[]
        for delay,body in [(0,b'{"status":"ok"}'),(.075,b'{"status":"ok"}'),(.075,b'{"status":"ok"}'),(.075,b'{"status":"ok"}'),(0,b'{"status":"ok"}'),(0,b'{"bad":true}')]:
            s,u=serve(delay,body);cls.servers.append(s);cls.urls.append(u)
    @classmethod
    def tearDownClass(cls):
        for s in cls.servers:s.shutdown();s.server_close()
    def cfg(self,cand=None):
        return clean_compare(Comparison(name='tests',baseline=self.urls[0],candidate=cand or self.urls[1],routes=[Route(path='/slow')],pairs=4,requests=4,warmup=0,min_ms=15,min_percent=5,seconds=90,authorized=True),())
    def test_targets(self):
        for u in ('https://google.com','http://192.168.1.2:9000','http://127.0.0.1:9000/admin','http://user:pass@localhost:9000','http://127.0.0.1:8765'):
            with self.assertRaises(ValueError):target(u,(8765,))
        for p in ('//evil','https://example.com','/hi?token=abc','/hi#fragment'):
            with self.assertRaises(ValueError):path_valid(p)
        self.assertEqual(target('http://localhost:9000'),'http://127.0.0.1:9000')
    def test_measured_regression_diagnosis_fix(self):
        cfg=self.cfg();cancel=threading.Event()
        r=compare_project(cfg,time.monotonic()+60,cancel,lambda x:None)
        c=r['routes'][0]['comparison'];print('Actual baseline/candidate P95:',c['baseline'],c['candidate'],c['status'])
        self.assertEqual(c['status'],'regression');self.assertTrue(c['exact_match'])
        opts=Diagnosis(variants=[Variant(label='A only',url=self.urls[2],restores=['A']),Variant(label='B only',url=self.urls[3],restores=['B']),Variant(label='A + B',url=self.urls[4],restores=['A','B'])],route='/slow',budget=3,authorized=True)
        diag=variants_plan(r,opts,cfg,(),time.monotonic()+90,cancel,lambda x:None)
        self.assertEqual(len(diag['trials']),3)
        print('Actual trial support:',[(x['label'],x['support'],x['comparison']['delta']) for x in diag['trials']])
        self.assertEqual(diag['trials'][-1]['support'],'supported')
        self.assertTrue(diag['joint_notes'])
        self.assertIsNotNone(diag['factorial'])
        print('Factorial contrast:',diag['factorial']['contrast'],diag['factorial']['ci'],diag['factorial']['status'])
        self.assertEqual(diag['factorial']['status'],'non-additive latency effect supported')
        fix=verify_fix(cfg,self.urls[4],time.monotonic()+60,cancel,lambda x:None)
        print('Fix verification:',fix['routes'][0]['status'])
        self.assertEqual(fix['routes'][0]['status'],'restored within tolerance')
        sample=r['routes'][0]['measurements']
        ids=[sample['baseline'][0][0]['trace'],sample['candidate'][0][0]['trace']]
        spans=[dict(traceId=t,spanId='1111111111111111',name='query',startTimeUnixNano='1000000000',endTimeUnixNano=str(1000000000+dur),attributes=[{'key':'code.file.path','value':{'stringValue':'/home/test/query.py'}}]) for t,dur in zip(ids,[1000000,70000000])]
        x=collect_traces(r,{'resourceSpans':[{'resource':{'attributes':[{'key':'service.name','value':{'stringValue':'inventory'}}]},'scopeSpans':[{'spans':spans}]}]})
        self.assertEqual(x['matched_traces'],2);self.assertAlmostEqual(x['operations'][0]['delta'],69);self.assertEqual(x['operations'][0]['source'],'query.py')
    def test_response_mismatch(self):
        r=compare_project(self.cfg(self.urls[-1]),time.monotonic()+40,threading.Event(),lambda x:None)
        self.assertEqual(r['routes'][0]['comparison']['status'],'response mismatch')
    def test_api_and_history(self):
        import uvicorn,http.client,random
        with tempfile.TemporaryDirectory() as p:
            server=uvicorn.Server(uvicorn.Config(make_app('not required for real mode',p),host='127.0.0.1',port=18939,log_level='warning'))
            worker=threading.Thread(target=server.run,daemon=True);worker.start()
            rng=random.Random(31)
            def request(path,body=None):
                for _ in range(25):
                    con=http.client.HTTPConnection('127.0.0.1',18939,timeout=5,source_address=('127.0.0.1',rng.randrange(33000,48000)))
                    try:con.connect();break
                    except OSError:con.close()
                else:raise RuntimeError('Cannot connect to local test API')
                try:
                    con.request('POST' if body is not None else 'GET',path,json.dumps(body) if body is not None else None,{'Content-Type':'application/json','Connection':'close'})
                    res=con.getresponse();return res.status,res.read().decode()
                finally:con.close()
            try:
                for _ in range(80):
                    if server.started:break
                    time.sleep(.1)
                self.assertTrue(server.started)
                self.assertIn('Connect application',request('/')[1]);self.assertIn('TraceDelta',request('/index.html')[1])
                cfg=self.cfg().model_dump();cfg['authorized']=False
                self.assertEqual(request('/api/workspace/compare',cfg)[0],422)
                cfg['authorized']=True;cfg['client_id']='retry-id-test'
                status,body=request('/api/workspace/compare',cfg);self.assertEqual(status,202,body);job=json.loads(body)
                self.assertEqual(json.loads(request('/api/workspace/compare',cfg)[1]),job)
                for _ in range(120):
                    st=json.loads(request('/api/workspace/jobs/'+job['job'])[1])
                    if st['status']!='running':break
                    time.sleep(.15)
                self.assertEqual(st['status'],'complete',st)
                self.assertEqual(request('/api/workspace/reports/'+job['report_id'])[0],200)
                self.assertEqual(len(json.loads(request('/api/workspace/history')[1])),1)
                self.assertEqual(request('/api/workspace/reports/'+job['report_id']+'/export')[0],200)
            finally:
                server.should_exit=True;worker.join(timeout=5)
if __name__=='__main__':unittest.main(verbosity=2)
