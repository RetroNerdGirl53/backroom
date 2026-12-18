import hashlib
from pathlib import Path

from backroom.demo import write_demo
from backroom.embed import HashEmbedder
from backroom.service import Counter
from backroom.shopdb import import_folder, load_shop, shop_db_path


def test_import_moves_the_shop_into_sqlite(tmp_path: Path):
    write_demo(tmp_path)
    before = (tmp_path / "HARDWARE.DBF").read_bytes()
    database = import_folder(tmp_path)
    assert database == shop_db_path(tmp_path)
    assert database.is_file()
    catalog = load_shop(database)
    assert catalog.config.shop_name == "Main Street Hardware"
    assert len(catalog.items) == 40
    assert any(item.sku == "NOZZLE" for item in catalog.items)
    assert (tmp_path / "HARDWARE.DBF").read_bytes() == before

    counter = Counter.open_sqlite(database, embedder=HashEmbedder())
    try:
        assert counter.database == "sqlite"
        assert counter.status()["file"] == "HARDWARE.DBF"
        assert counter.command("hose nozzle")["hits"][0]["sku"] == "NOZZLE"
        counter.command("start cycle count")
        counter.command("LAG-14-2")
        counter.command("4")
        assert any(event["sku"] == "LAG-14-2" for event in counter.journal.recent())
    finally:
        counter.close()
    assert (tmp_path / "HARDWARE.DBF").read_bytes() == before
    assert hashlib.sha256(before).hexdigest() == hashlib.sha256(
        (tmp_path / "HARDWARE.DBF").read_bytes()
    ).hexdigest()


def test_open_prefers_the_imported_database(tmp_path: Path):
    write_demo(tmp_path)
    import_folder(tmp_path)
    counter = Counter.open(tmp_path, embedder=HashEmbedder())
    try:
        assert counter.database == "sqlite"
        assert counter.command("lag skrew")["hits"][0]["sku"] in {"LAG-14-2", "LAG-516-3"}
    finally:
        counter.close()
