import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from backroom.demo import write_demo
from backroom.embed import HashEmbedder
from backroom.service import Counter
from backroom.web import make_server


def test_screen_does_not_inject_html():
    root = Path(__file__).resolve().parents[1] / "src" / "backroom" / "static"
    script = (root / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "document.write" not in script


def test_package_compiles():
    import compileall

    root = Path(__file__).resolve().parents[1] / "src" / "backroom"
    assert compileall.compile_dir(root, quiet=1)


def test_http_counter(tmp_path: Path):
    write_demo(tmp_path)
    (tmp_path / "HARDWARE.DBF").write_bytes((tmp_path / "HARDWARE.DBF").read_bytes())
    counter = Counter.open(tmp_path, embedder=HashEmbedder())
    server = make_server(counter, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as response:
            page = response.read().decode("utf-8")
        assert "Inventory" in page or "INVENTORY" in page or "cmd" in page
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status") as response:
            status = json.loads(response.read().decode("utf-8"))
        assert status["shop_name"] == "Main Street Hardware"
        payload = json.dumps({"text": "open <img src=x onerror=alert(1)>"}).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/command",
            data=json.dumps({"text": "hose nozzle"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            body = json.loads(response.read().decode("utf-8"))
        assert body["hits"][0]["sku"] == "NOZZLE"
        missing = urllib.request.Request(f"http://127.0.0.1:{port}/static/../secret")
        try:
            urllib.request.urlopen(missing)
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
        else:
            raise AssertionError("path traversal was served")
        _ = payload
    finally:
        server.shutdown()
        server.server_close()
        counter.close()
