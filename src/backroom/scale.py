"""Time the counter on a synthetic FoxPro-sized inventory."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from backroom.dbf import write_dbf
from backroom.embed import HashEmbedder
from backroom.service import Counter

FIELDS = [
    ("SKU", "C", 12, 0),
    ("DESC", "C", 40, 0),
    ("ONHAND", "N", 8, 0),
    ("PRICE", "N", 8, 2),
    ("BIN", "C", 6, 0),
    ("VENDOR", "C", 10, 0),
]


def run_scale(rows: int = 50_000, repeats: int = 20) -> dict[str, float | int | str]:
    if rows < 200:
        raise ValueError("scale test needs at least 200 rows")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        payload = []
        for index in range(rows):
            payload.append(
                {
                    "SKU": f"SKU{index:06d}",
                    "DESC": f"Widget type {index % 97} size {index % 13}",
                    "ONHAND": index % 20,
                    "PRICE": round((index % 50) * 0.37, 2),
                    "BIN": f"A{index % 40:02d}",
                    "VENDOR": f"V{index % 15}",
                }
            )
        plant = rows // 2
        payload[plant] = {
            "SKU": "PLANT-1",
            "DESC": "Lag screw 1/4 x 2 zinc",
            "ONHAND": 7,
            "PRICE": 0.38,
            "BIN": "A03",
            "VENDOR": "BOLTCO",
        }
        started = time.perf_counter()
        write_dbf(folder / "STOCK.DBF", FIELDS, payload)
        counter = Counter.open(folder, embedder=HashEmbedder())
        index_seconds = time.perf_counter() - started
        samples = []
        rank = -1
        try:
            for turn in range(repeats):
                query = "lag skrew zinc" if turn % 2 == 0 else "widget type 3"
                t0 = time.perf_counter()
                result = counter.command(query)
                samples.append(time.perf_counter() - t0)
                if query.startswith("lag") and rank < 0:
                    ranked = counter.index.search("lag skrew zinc")
                    skus = [hit.item.sku for hit in ranked[:10]]
                    rank = skus.index("PLANT-1") + 1 if "PLANT-1" in skus else -1
        finally:
            counter.close()
        samples.sort()
        p95_index = min(len(samples) - 1, max(0, int(len(samples) * 0.95) - 1))
        return {
            "rows": rows,
            "index_seconds": round(index_seconds, 3),
            "p95_seconds": round(samples[p95_index], 4),
            "max_seconds": round(samples[-1], 4),
            "plant_rank": rank,
            "model": "ngram-hash-384",
        }
