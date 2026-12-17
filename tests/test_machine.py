import io
import json
import sqlite3
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from backroom.catalog import load_catalog
from backroom.client import make_proxy
from backroom.demo import write_demo
from backroom.machine import Machine, MachineError, ask_machine, load_machine, prepare_machine, save_machine
from backroom.service import Counter
from backroom.shopdb import publish, shop_db_path
from backroom.web import make_server


def _ask(text: str) -> Machine:
    return ask_machine(io.StringIO(text), io.StringIO())


def test_first_answers_choose_a_role(tmp_path: Path):
    alone = _ask("1\n\n")
    assert alone.role == "standalone"
    assert alone.host == "127.0.0.1"
    assert alone.data_dir == ""

    server = _ask("2\nD:\\SHOP\\DATA\n")
    assert server.role == "server"
    assert server.host == "0.0.0.0"
    assert server.data_dir == "D:\\SHOP\\DATA"

    client = _ask("nope\n3\n192.168.1.20\n")
    assert client.role == "client"
    assert client.server_url == "http://192.168.1.20:8471"
    assert client.host == "127.0.0.1"

    with pytest.raises(MachineError):
        _ask("")


def test_saved_choice_is_reused(tmp_path: Path):
    path = tmp_path / "machine.json"
    first = prepare_machine(path, io.StringIO("3\nhttp://10.0.0.5:9000/extra\n"), io.StringIO())
    assert first.server_url == "http://10.0.0.5:9000"
    again_in = io.StringIO("1\n\n")
    again = prepare_machine(path, again_in, io.StringIO())
    assert again.role == "client"
    assert again_in.read() == "1\n\n"
    forced = prepare_machine(path, io.StringIO("1\nC:\\DATA\n"), io.StringIO(), force=True)
    assert forced.role == "standalone"
    assert load_machine(path).data_dir == "C:\\DATA"


def test_server_publishes_sqlite_and_leaves_the_dbf(tmp_path: Path):
    write_demo(tmp_path)
    dbf = tmp_path / "HARDWARE.DBF"
    before = dbf.read_bytes()
    catalog = load_catalog(tmp_path)
    database = shop_db_path(tmp_path)
    journal = publish(catalog, database)
    journal.add("count", "LAG-14-2", {"qty": 4})
    publish(catalog, database)
    conn = sqlite3.connect(database)
    try:
        count = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        sku = conn.execute("SELECT sku FROM items WHERE sku = 'NOZZLE'").fetchone()[0]
        engine = conn.execute("SELECT value FROM meta WHERE key = 'engine'").fetchone()[0]
        logged = conn.execute("SELECT sku FROM events").fetchone()[0]
    finally:
        conn.close()
    journal.close()
    assert count == 40
    assert sku == "NOZZLE"
    assert engine == "sqlite"
    assert logged == "LAG-14-2"
    assert dbf.read_bytes() == before

    counter = Counter(catalog, journal=publish(catalog, database))
    counter.database = "sqlite"
    try:
        assert counter.status()["database"] == "sqlite"
        assert counter.command("hose nozzle")["hits"][0]["sku"] == "NOZZLE"
    finally:
        counter.close()


def test_client_reaches_the_server(tmp_path: Path):
    write_demo(tmp_path)
    catalog = load_catalog(tmp_path)
    counter = Counter(catalog, journal=publish(catalog, shop_db_path(tmp_path)))
    counter.database = "sqlite"
    server = make_server(counter, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    upstream = f"http://127.0.0.1:{server.server_address[1]}"
    proxy = make_proxy(upstream, "127.0.0.1", 0)
    proxy_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    proxy_thread.start()
    port = proxy.server_address[1]
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status") as response:
            status = json.loads(response.read().decode("utf-8"))
        assert status["shop_name"] == "Main Street Hardware"
        assert status["database"] == "sqlite"
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/command",
            data=json.dumps({"text": "hose nozzle"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            body = json.loads(response.read().decode("utf-8"))
        assert body["hits"][0]["sku"] == "NOZZLE"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as response:
            page = response.read().decode("utf-8")
        assert "cmd" in page
        missing = urllib.request.Request(f"http://127.0.0.1:{port}/static/../secret")
        try:
            urllib.request.urlopen(missing)
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
        else:
            raise AssertionError("path traversal was served")
    finally:
        proxy.shutdown()
        proxy.server_close()
        server.shutdown()
        server.server_close()
        counter.close()


def test_client_reports_a_missing_server():
    proxy = make_proxy("http://127.0.0.1:1", "127.0.0.1", 0)
    thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    thread.start()
    port = proxy.server_address[1]
    try:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status")
        except urllib.error.HTTPError as exc:
            assert exc.code == 502
            body = json.loads(exc.read().decode("utf-8"))
            assert "Cannot reach the shop server" in body["error"]
        else:
            raise AssertionError("a closed server answered")
    finally:
        proxy.shutdown()
        proxy.server_close()


def test_broken_setup_file(tmp_path: Path):
    path = tmp_path / "machine.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(MachineError):
        load_machine(path)
    save_machine(Machine(role="client", server_url=""), path)
    with pytest.raises(MachineError):
        load_machine(path)
