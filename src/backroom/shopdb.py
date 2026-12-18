"""SQLite shop database. The modern home for a FoxPro, Clipper, or dBase stock list.

Import copies the readable inventory out of the .DBF into one SQLite file.
The .DBF is not modified. After import, the counter opens the SQLite file.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from backroom.catalog import Catalog, Item, ShopConfig, load_catalog as load_dbf_catalog, load_config
from backroom.dbf import DbfField, DbfTable
from backroom.journal import Journal


class ShopDbError(Exception):
    """The SQLite shop file cannot be opened."""


def shop_db_path(data_dir: Path) -> Path:
    return data_dir / ".backroom" / "shop.sqlite"


def import_folder(data_dir: Path, path: Path | None = None, *, seed_sales: bool = True) -> Path:
    """Read the shop .DBF files and write (or refresh) the SQLite shop database."""

    data_dir = data_dir.resolve()
    config = load_config(data_dir)
    catalog = load_dbf_catalog(data_dir, config)
    target = path or shop_db_path(data_dir)
    publish(catalog, target, seed_sales=seed_sales)
    return target


def publish(catalog: Catalog, path: Path, *, seed_sales: bool = True) -> Journal:
    """Replace the stock list in SQLite with the current catalog. Keep the count log."""

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        _ensure_schema(conn)
        conn.execute("DELETE FROM items")
        conn.executemany(
            """
            INSERT INTO items (idx, sku, description, qty, price, cost, bin, vendor, recno, source, raw)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    item.index,
                    item.sku,
                    item.description,
                    item.qty,
                    item.price,
                    item.cost,
                    item.bin,
                    item.vendor,
                    item.recno,
                    item.source,
                    json.dumps(item.raw, default=str, sort_keys=True),
                )
                for item in catalog.items
            ],
        )
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        meta = {
            "shop_name": catalog.config.shop_name,
            "source_file": Path(catalog.table.path).name,
            "source_path": str(catalog.table.path),
            "data_dir": str(catalog.data_dir),
            "imported_at": stamp,
            "records": str(len(catalog.items)),
            "deleted": str(catalog.table.deleted),
            "truncated": "1" if catalog.table.truncated else "0",
            "low_stock_at": str(catalog.config.low_stock_at),
            "encoding": catalog.config.encoding,
            "columns": json.dumps(catalog.columns, sort_keys=True),
            "engine": "sqlite",
        }
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            list(meta.items()),
        )
        conn.commit()
    finally:
        conn.close()
    if seed_sales:
        from backroom.forecast import seed_demo_sales

        seed_demo_sales(path, catalog.items)
    return Journal(path)


def load_shop(path: Path) -> Catalog:
    """Open a shop that already lives in SQLite."""

    path = path.resolve()
    if not path.is_file():
        raise ShopDbError(f"{path} is not a shop database")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn)
        meta = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}
        if not meta:
            raise ShopDbError(f"{path} has no shop metadata. Run: backroom import --dir <folder>")
        rows = conn.execute(
            """
            SELECT idx, sku, description, qty, price, cost, bin, vendor, recno, source, raw
            FROM items ORDER BY idx
            """
        ).fetchall()
    finally:
        conn.close()

    try:
        columns = json.loads(meta.get("columns") or "{}")
    except json.JSONDecodeError as exc:
        raise ShopDbError(f"{path} has a broken columns record") from exc
    if not isinstance(columns, dict):
        raise ShopDbError(f"{path} has a broken columns record")

    data_dir = Path(meta.get("data_dir") or path.parent.parent)
    source_name = meta.get("source_file") or path.name
    source_path = meta.get("source_path") or str(path)
    try:
        low_stock_at = float(meta.get("low_stock_at") or 5)
    except ValueError:
        low_stock_at = 5.0
    deleted = int(meta.get("deleted") or 0)
    truncated = meta.get("truncated") == "1"

    items: list[Item] = []
    for row in rows:
        try:
            raw = json.loads(row["raw"] or "{}")
        except json.JSONDecodeError:
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        items.append(
            Item(
                index=int(row["idx"]),
                sku=str(row["sku"] or ""),
                description=str(row["description"] or ""),
                qty=None if row["qty"] is None else float(row["qty"]),
                price=None if row["price"] is None else float(row["price"]),
                cost=None if row["cost"] is None else float(row["cost"]),
                bin=str(row["bin"] or ""),
                vendor=str(row["vendor"] or ""),
                recno=int(row["recno"] or 0),
                source=str(row["source"] or source_name),
                raw=raw,
            )
        )

    fields = [
        DbfField(name=str(name), type="C", length=1, decimals=0)
        for name in columns.values()
        if name
    ]
    table = DbfTable(
        path=source_path,
        version=0x03,
        fields=fields or [DbfField("SKU", "C", 12, 0), DbfField("DESC", "C", 40, 0)],
        records=[],
        deleted=deleted,
        truncated=truncated,
        encoding=str(meta.get("encoding") or "cp1252"),
    )
    config = ShopConfig(
        shop_name=str(meta.get("shop_name") or "Shop inventory"),
        inventory_file=source_name,
        encoding=str(meta.get("encoding") or "cp1252"),
        low_stock_at=low_stock_at,
        columns={str(key): str(value) for key, value in columns.items() if value},
    )
    warnings: list[str] = []
    if truncated:
        warnings.append(f"{source_name} ended early when it was imported.")
    if deleted:
        warnings.append(f"{source_name} had {deleted} deleted records, and they stay hidden.")
    return Catalog(
        config=config,
        data_dir=data_dir,
        table=table,
        items=items,
        columns={key: (str(value) if value else None) for key, value in columns.items()},
        scores=[(source_name, 16, [field.name for field in table.fields])],
        warnings=warnings,
    )


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS items (
            idx INTEGER PRIMARY KEY,
            sku TEXT NOT NULL,
            description TEXT NOT NULL,
            qty REAL,
            price REAL,
            cost REAL,
            bin TEXT NOT NULL,
            vendor TEXT NOT NULL,
            recno INTEGER NOT NULL,
            source TEXT NOT NULL,
            raw TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sales_daily (
            sku TEXT NOT NULL,
            day TEXT NOT NULL,
            units REAL NOT NULL,
            PRIMARY KEY (sku, day)
        )
        """
    )
    from backroom.forecast import ensure_sales_schema

    ensure_sales_schema(conn)
    conn.commit()
