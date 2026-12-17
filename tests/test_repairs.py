import json
from pathlib import Path

from backroom.catalog import CatalogError, load_catalog
from backroom.dbf import DbfField, _decode_value, write_dbf
from backroom.demo import write_demo
from backroom.embed import HashEmbedder
from backroom.nl import IntentIndex, interpret
from backroom.flows import parse_flow
from backroom.service import Counter


def test_integer_stock_number_stays_an_integer(tmp_path: Path):
    path = tmp_path / "PARTS.DBF"
    write_dbf(path, [("SKU", "N", 8, 0), ("DESC", "C", 12, 0), ("ONHAND", "N", 6, 0), ("PRICE", "N", 8, 2)], [{"SKU": 1001, "DESC": "Hex bolt", "ONHAND": 4, "PRICE": 0.5}])
    counter = Counter.open(tmp_path, embedder=HashEmbedder())
    try:
        hit = counter.command("1001")["hits"][0]
        assert hit["sku"] == "1001"
        assert hit["qty"] == 4
    finally:
        counter.close()


def test_foxpro_binary_numbers():
    assert _decode_value(DbfField("QTY", "I", 4, 0), (120).to_bytes(4, "little", signed=True), "cp1252") == 120
    assert _decode_value(DbfField("PRICE", "Y", 8, 0), (12500).to_bytes(8, "little", signed=True), "cp1252") == 1.25


def test_false_logical_is_not_written_as_true(tmp_path: Path):
    path = tmp_path / "FLAG.DBF"
    write_dbf(path, [("OPEN", "L", 1, 0)], [{"OPEN": "F"}])
    from backroom.dbf import read_dbf

    assert read_dbf(path).records[0].values["OPEN"] is False


def test_nan_is_not_a_count(tmp_path: Path):
    write_demo(tmp_path)
    counter = Counter.open(tmp_path, embedder=HashEmbedder())
    try:
        counter.command("start cycle count")
        counter.command("LAG-14-2")
        rejected = counter.command("nan")
        assert "number" in rejected["message"].lower()
        assert rejected["journal"] in (None, [])
    finally:
        counter.close()


def test_duplicate_sku_asks_which_row(tmp_path: Path):
    write_dbf(
        tmp_path / "STOCK.DBF",
        [("SKU", "C", 6, 0), ("DESC", "C", 16, 0), ("ONHAND", "N", 4, 0), ("PRICE", "N", 8, 2)],
        [
            {"SKU": "BOLT", "DESC": "zinc bolt", "ONHAND": 5, "PRICE": 0.2},
            {"SKU": "BOLT", "DESC": "brass bolt", "ONHAND": 9, "PRICE": 0.4},
        ],
    )
    counter = Counter.open(tmp_path, embedder=HashEmbedder())
    try:
        counter.command("start cycle count")
        picked = counter.command("BOLT")
        assert picked["flow"]["waiting"] == "pick"
        assert len(picked["hits"]) == 2
    finally:
        counter.close()


def test_journal_bearing_searches_and_cancel_leaves_a_count(tmp_path: Path):
    write_demo(tmp_path)
    counter = Counter.open(tmp_path, embedder=HashEmbedder())
    try:
        bearing = counter.command("journal bearing")
        assert bearing["intent"] != "journal"
        counter.command("start cycle count")
        counter.command("LAG-14-2")
        cleared = counter.command("cancel cycle count")
        assert cleared["flow"] is None
        assert cleared["message"] == "Cleared."
    finally:
        counter.close()


def test_null_column_falls_back_to_detection(tmp_path: Path):
    write_demo(tmp_path)
    config = json.loads((tmp_path / "backroom.json").read_text(encoding="utf-8"))
    config["columns"] = {"price": None}
    (tmp_path / "backroom.json").write_text(json.dumps(config), encoding="utf-8")
    catalog = load_catalog(tmp_path)
    assert catalog.columns["price"] == "PRICE"


def test_bad_encoding_is_a_catalog_error(tmp_path: Path):
    write_demo(tmp_path)
    config = json.loads((tmp_path / "backroom.json").read_text(encoding="utf-8"))
    config["encoding"] = "banana"
    (tmp_path / "backroom.json").write_text(json.dumps(config), encoding="utf-8")
    try:
        load_catalog(tmp_path)
    except CatalogError as exc:
        assert "banana" in str(exc)
    else:
        raise AssertionError("bad encoding was accepted")


def test_under_is_strict_and_money_can_use_a_comma():
    flow = parse_flow('flow cycle_count "Cycle count"\n  say "Hi"\n')
    intents = IntentIndex(HashEmbedder(), [flow])
    under = interpret("washers under $5", intents, [flow])
    assert under.max_price == 5
    assert under.max_inclusive is False
    inclusive = interpret("washers at most $5", intents, [flow])
    assert inclusive.max_inclusive is True
    comma = interpret("paint under $1,000", intents, [flow])
    assert comma.max_price == 1000
    assert "paint" in comma.text
    sheet = interpret("where is the cycle count sheet", intents, [flow])
    assert sheet.intent != "flow"
