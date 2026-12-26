"""Convert OpenTelemetry ExportTraceServiceRequest JSON or protobuf to canonical spans."""
import json
from pathlib import Path
from .store import validate
def decode(path,run_id,revision):
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
    from google.protobuf.json_format import Parse
    msg=ExportTraceServiceRequest()
    path=Path(path)
    if path.suffix==".json":
        # OTLP JSON IDs are hex; protobuf JSON bytes expect base64.
        import base64
        def adjust(v):
            if isinstance(v,dict):
                for k,x in v.items():
                    if k in ("traceId","spanId","parentSpanId") and isinstance(x,str):
                        try:v[k]=base64.b64encode(bytes.fromhex(x)).decode()
                        except ValueError:pass
                    else:adjust(x)
            elif isinstance(v,list):
                for x in v:adjust(x)
        raw=json.loads(path.read_text());adjust(raw);Parse(json.dumps(raw),msg)
    else:msg.ParseFromString(path.read_bytes())
    def val(kv):
        v=kv.value;kind=v.WhichOneof("value")
        return getattr(v,kind) if kind in ("string_value","bool_value","int_value","double_value") else None
    out=[]
    for resource in msg.resource_spans:
        attrs={kv.key:val(kv) for kv in resource.resource.attributes}
        service=attrs.get("service.name","unknown_service")
        for scope in resource.scope_spans:
            for s in scope.spans:
                out.append(validate({"run_id":run_id,"revision":revision,"trace_id":s.trace_id.hex(),"span_id":s.span_id.hex(),
                    "parent_id":s.parent_span_id.hex(),"service":service,"operation":s.name,"start_ns":s.start_time_unix_nano,
                    "duration_ns":s.end_time_unix_nano-s.start_time_unix_nano,"status":{0:"Unset",1:"Ok",2:"Error"}.get(s.status.code,"Unset"),
                    "attributes":{kv.key:val(kv) for kv in s.attributes}}))
    return out
