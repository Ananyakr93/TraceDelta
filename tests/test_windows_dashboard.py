import mimetypes
import re
from fastapi.testclient import TestClient
from tracedelta.api import make_app

def test_dashboard_modules_have_browser_compatible_mime(tmp_path):
    # Reproduce Windows machines where the registered MIME type is text/plain.
    mimetypes.add_type("text/plain", ".js", strict=True)
    with TestClient(make_app("fixture", tmp_path)) as client:
        page=client.get("/index.html")
        assert page.status_code==200
        assert "no-store" in page.headers["cache-control"]
        assert "td-startup-message" in page.text
        module=re.search(r'src="(/assets/[^"]+?\.js(?:\?[^"]+)?)"', page.text)
        assert module, "Built module missing"
        response=client.get(module.group(1))
        assert response.status_code==200
        assert response.headers["content-type"].split(";")[0] in ("text/javascript","application/javascript")
        assert len(response.content)>1000
