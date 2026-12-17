from datetime import date
from pathlib import Path

import pytest

from backroom.dbf import DbfError, read_dbf, write_dbf


def test_round_trip(tmp_path: Path):
    path = tmp_path / "STOCK.DBF"
    write_dbf(
        path,
        [("SKU", "C", 8, 0), ("ONHAND", "N", 6, 0), ("PRICE", "N", 8, 2), ("SEEN", "D", 8, 0), ("OPEN", "L", 1, 0)],
        [{"SKU": "HB-1", "ONHAND": 12, "PRICE": 0.18, "SEEN": date(2024, 5, 6), "OPEN": True}],
    )
    table = read_dbf(path)
    assert table.deleted == 0
    assert table.truncated is False
    row = table.records[0]
    assert row.recno == 1
    assert row.values["SKU"] == "HB-1"
    assert row.values["ONHAND"] == 12
    assert row.values["PRICE"] == pytest.approx(0.18)
    assert row.values["SEEN"] == "2024-05-06"
    assert row.values["OPEN"] is True


def test_cp437_text(tmp_path: Path):
    path = tmp_path / "HALF.DBF"
    write_dbf(path, [("DESC", "C", 12, 0)], [{"DESC": "½ inch"}], encoding="cp437")
    table = read_dbf(path, encoding="cp437")
    assert table.records[0].values["DESC"] == "½ inch"


def test_deleted_record_is_hidden(tmp_path: Path):
    path = tmp_path / "STOCK.DBF"
    write_dbf(path, [("SKU", "C", 4, 0)], [{"SKU": "AAAA"}, {"SKU": "BBBB"}])
    raw = bytearray(path.read_bytes())
    header = int.from_bytes(raw[8:10], "little")
    raw[header] = ord("*")
    path.write_bytes(raw)
    table = read_dbf(path)
    assert table.deleted == 1
    assert [record.values["SKU"] for record in table.records] == ["BBBB"]
    assert table.records[0].recno == 2


def test_truncated_file_keeps_intact_rows(tmp_path: Path):
    path = tmp_path / "STOCK.DBF"
    write_dbf(path, [("SKU", "C", 4, 0)], [{"SKU": "AAAA"}, {"SKU": "BBBB"}])
    path.write_bytes(path.read_bytes()[:-6])
    table = read_dbf(path)
    assert table.truncated is True
    assert len(table.records) == 1


def test_rejects_a_file_that_is_not_a_dbf(tmp_path: Path):
    path = tmp_path / "NOPE.DBF"
    path.write_bytes(b"this is not a database")
    with pytest.raises(DbfError):
        read_dbf(path)
