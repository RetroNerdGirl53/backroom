import hashlib
from pathlib import Path

from backroom.demo import STOCK, write_demo
from backroom.embed import HashEmbedder
from backroom.service import Counter


def shop(tmp_path: Path) -> Counter:
    write_demo(tmp_path)
    return Counter.open(tmp_path, embedder=HashEmbedder())


def test_customer_file_is_not_the_inventory(tmp_path: Path):
    counter = shop(tmp_path)
    try:
        status = counter.status()
        assert status["file"] == "HARDWARE.DBF"
        assert status["records"] == len(STOCK)
        assert status["columns"]["sku"] == "SKU"
        assert status["read_only"] is True
        assert {flow["name"] for flow in status["flows"]} >= {"cycle_count", "price_check", "receive_note"}
    finally:
        counter.close()


def test_typo_and_price_filter(tmp_path: Path):
    counter = shop(tmp_path)
    try:
        typo = counter.command("lag skrew")
        skus = [hit["sku"] for hit in typo["hits"][:5]]
        assert "LAG-14-2" in skus
        assert len(typo["hits"]) < 15
        cheap = counter.command("hex bolts under $1")
        skus = [hit["sku"] for hit in cheap["hits"]]
        assert "HB-1420-1" in skus
        assert "HB-3816-4" not in skus
        assert "HOSE-50" not in skus
        assert all(hit["price"] <= 1 for hit in cheap["hits"])
    finally:
        counter.close()


def test_fastener_synonym_ranks_bolts_over_hose(tmp_path: Path):
    counter = shop(tmp_path)
    try:
        result = counter.command("fastener")
        top = [hit["sku"] for hit in result["hits"][:5]]
        assert any(sku.startswith(("HB-", "MS-", "LAG-", "CB-", "WD-")) for sku in top)
        assert result["hits"][0]["sku"] != "HOSE-50"
    finally:
        counter.close()


def test_reorder_sentence_is_low_stock(tmp_path: Path):
    counter = shop(tmp_path)
    try:
        result = counter.command("what should i reorder")
        skus = [hit["sku"] for hit in result["hits"]]
        assert "NUT-3816" in skus
        assert "HB-1420-1" not in skus
        assert result["mode"] == "low"
    finally:
        counter.close()


def test_price_sentence_finds_the_hose(tmp_path: Path):
    counter = shop(tmp_path)
    try:
        result = counter.command("how much is the garden hose")
        assert result["intent"] == "price_check"
        assert result["hits"][0]["sku"] in {"HOSE-50", "HOSE-25"}
    finally:
        counter.close()


def test_cycle_count_does_not_change_the_dbf(tmp_path: Path):
    counter = shop(tmp_path)
    target = tmp_path / "HARDWARE.DBF"
    before = hashlib.sha256(target.read_bytes()).hexdigest()
    try:
        started = counter.command("start cycle count")
        assert started["flow"]["waiting"] == "ask"
        found = counter.command("LAG-14-2")
        assert found["hits"][0]["sku"] == "LAG-14-2"
        assert found["flow"]["waiting"] == "ask"
        rejected = counter.command("lots")
        assert "number" in rejected["message"].lower()
        saved = counter.command("4")
        assert saved["flow"] is None
        assert saved["journal"][0]["sku"] == "LAG-14-2"
        assert saved["journal"][0]["kind"] == "count"
    finally:
        counter.close()
    assert hashlib.sha256(target.read_bytes()).hexdigest() == before


def test_ambiguous_find_asks_for_a_number(tmp_path: Path):
    counter = shop(tmp_path)
    try:
        counter.command("start cycle count")
        picked = counter.command("bolt")
        assert picked["flow"]["waiting"] == "pick"
        assert len(picked["hits"]) > 1
        chosen = counter.command("1")
        assert chosen["flow"]["waiting"] == "ask"
        assert chosen["hits"][0]["sku"] == picked["hits"][0]["sku"]
    finally:
        counter.close()


def test_bad_flow_file_does_not_block_the_shop(tmp_path: Path):
    write_demo(tmp_path)
    flows = tmp_path / "flows"
    flows.mkdir()
    (flows / "broken.flow").write_text("not a flow\n", encoding="utf-8")
    counter = Counter.open(tmp_path, embedder=HashEmbedder())
    try:
        assert any("broken.flow" in warning for warning in counter.status()["warnings"])
        assert counter.command("hex bolt")["hits"]
    finally:
        counter.close()


def test_folder_without_inventory_explains_itself(tmp_path: Path):
    from backroom.catalog import CatalogError, load_catalog
    from backroom.dbf import write_dbf

    write_dbf(
        tmp_path / "CUSTOMER.DBF",
        [("NAME", "C", 12, 0), ("PHONE", "C", 12, 0)],
        [{"NAME": "Ada", "PHONE": "555"}],
    )
    try:
        load_catalog(tmp_path)
    except CatalogError as exc:
        assert "inventory" in str(exc).lower()
    else:
        raise AssertionError("customer file was treated as inventory")
