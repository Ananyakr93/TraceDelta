import os,threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import pytest
from tracedelta.runner import one_run

def test_actual_otlp_export(tmp_path,monkeypatch):
    proto=pytest.importorskip("opentelemetry.proto.collector.trace.v1.trace_service_pb2")
    binary=os.getenv("TD_FIXTURE")
    if not binary:pytest.skip("set TD_FIXTURE")
    received=[]
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            msg=proto.ExportTraceServiceRequest()
            msg.ParseFromString(self.rfile.read(int(self.headers["Content-Length"])))
            received.extend(msg.resource_spans)
            self.send_response(200);self.send_header("Content-Type","application/x-protobuf");self.end_headers()
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler);t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT",f"http://127.0.0.1:{server.server_port}")
    try:
        one_run(binary,tmp_path,{},requests=5,rate=15)
        services={a.value.string_value for rs in received for a in rs.resource.attributes if a.key=="service.name"}
        assert {"checkout","inventory","payment","shipping","proxy"}<=services
    finally:server.shutdown();server.server_close();t.join()
