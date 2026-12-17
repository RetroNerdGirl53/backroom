"""SQLite copy of the shop, shared by the Backroom server.

The .DBF stays where FoxPro left it. The server reads it and stores the
stock list, plus the count log, in one SQLite file. Clients never open
that file. They talk to the server.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from backroom.catalog import Catalog
from backroom.journal import Journal


def shop_db_path(data_dir: Path) -> Path:
    return data_dir / ".backroom" / "shop.sqlite"


def publish(catalog: Catalog, path: Path) -> Journal:
    """Replace the stock list in SQLite with the current DBF read. Keep the log."""

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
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
            "imported_at": stamp,
            "records": str(len(catalog.items)),
            "engine": "sqlite",
        }
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            list(meta.items()),
        )
        conn.commit()
    finally:
        conn.close()
    return Journal(path)
