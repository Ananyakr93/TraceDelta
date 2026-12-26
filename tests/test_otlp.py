import pytest
from tracedelta.otlp import decode
def test_otlp(tmp_path):
    proto=pytest.importorskip("opentelemetry.proto.collector.trace.v1.trace_service_pb2")
    msg=proto.ExportTraceServiceRequest();r=msg.resource_spans.add();a=r.resource.attributes.add();a.key="service.name";a.value.string_value="checkout"
    sp=r.scope_spans.add().spans.add();sp.trace_id=b"a"*16;sp.span_id=b"b"*8;sp.name="operation";sp.start_time_unix_nano=10;sp.end_time_unix_nano=20
    path=tmp_path/"capture.pb";path.write_bytes(msg.SerializeToString());rows=decode(path,"r","v")
    assert rows[0]["service"]=="checkout" and rows[0]["duration_ns"]==10
