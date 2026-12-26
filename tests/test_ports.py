from tracedelta.runner import reserve_ports

def test_reservation_returns_unique_ports():
    roles=("checkout","inventory","payment","shipping","proxy")
    ports=reserve_ports(roles)
    assert set(ports)==set(roles)
    assert len(set(ports.values()))==len(roles)
    assert all(1024<=p<=65535 for p in ports.values())


def test_windows_client_retries_only_before_request(monkeypatch):
    from tracedelta import runner
    calls={"connect":0,"request":0}
    class Response:
        status=200
        def read(self,n): return b'{"ok":true}'
        def getheader(self,name): return "trace-id"
    class Connection:
        sock=None
        def __init__(self,*args,**kwargs): pass
        def connect(self):
            calls["connect"]+=1
            if calls["connect"]==1:
                error=OSError("simulated Windows source-port collision")
                error.winerror=10048
                raise error
        def request(self,*args,**kwargs): calls["request"]+=1
        def getresponse(self): return Response()
        def close(self): pass
    monkeypatch.setattr(runner.http.client,"HTTPConnection",Connection)
    assert runner.windows_fetch("http://127.0.0.1:8765/health",1)==(200,{"ok":True},"trace-id")
    assert calls=={"connect":2,"request":1}
