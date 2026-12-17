"""Build a small hardware-store DBF folder so the counter can be opened immediately."""

from __future__ import annotations

import json
from pathlib import Path

from backroom.dbf import write_dbf

FIELDS = [
    ("SKU", "C", 12, 0),
    ("DESC", "C", 40, 0),
    ("ONHAND", "N", 8, 0),
    ("PRICE", "N", 8, 2),
    ("COST", "N", 8, 2),
    ("BIN", "C", 6, 0),
    ("VENDOR", "C", 10, 0),
]

# sku, description, on hand, price, cost, bin, vendor
STOCK = [
    ("HB-1420-1", "Hex bolt 1/4-20 x 1 zinc", 120, 0.18, 0.07, "A01", "BOLTCO"),
    ("HB-1420-2", "Hex bolt 1/4-20 x 2 zinc", 86, 0.28, 0.11, "A01", "BOLTCO"),
    ("HB-1420-3", "Hex bolt 1/4-20 x 3 zinc", 40, 0.42, 0.16, "A01", "BOLTCO"),
    ("HB-3816-4", "Hex bolt 3/8-16 x 4 zinc", 18, 1.25, 0.48, "A02", "BOLTCO"),
    ("CB-1420-2", "Carriage bolt 1/4-20 x 2", 24, 0.55, 0.20, "A02", "BOLTCO"),
    ("LAG-14-2", "Lag screw 1/4 x 2 zinc", 64, 0.38, 0.14, "A03", "BOLTCO"),
    ("LAG-516-3", "Lag screw 5/16 x 3 zinc", 12, 0.62, 0.24, "A03", "BOLTCO"),
    ("MS-832-1", "Machine screw 8-32 x 1", 200, 0.12, 0.04, "A04", "BOLTCO"),
    ("WD-14", "Wood screw #8 x 1-1/4", 4, 0.09, 0.03, "A04", "BOLTCO"),
    ("NUT-1420", "Hex nut 1/4-20", 300, 0.08, 0.02, "A05", "BOLTCO"),
    ("NUT-3816", "Hex nut 3/8-16", 2, 0.16, 0.05, "A05", "BOLTCO"),
    ("WASH-14", "Flat washer 1/4", 500, 0.05, 0.01, "A05", "BOLTCO"),
    ("HOSE-50", "Garden hose 50 ft", 6, 24.00, 11.50, "B01", "GREENCO"),
    ("HOSE-25", "Garden hose 25 ft", 0, 14.50, 7.00, "B01", "GREENCO"),
    ("NOZZLE", "Hose nozzle brass", 9, 8.75, 3.90, "B01", "GREENCO"),
    ("PVC-12", "PVC pipe 1/2 in x 10 ft", 15, 4.20, 1.80, "B02", "PIPECO"),
    ("PVC-34", "PVC pipe 3/4 in x 10 ft", 7, 6.10, 2.70, "B02", "PIPECO"),
    ("ELB-12", "PVC elbow 1/2 in", 40, 0.79, 0.22, "B02", "PIPECO"),
    ("TAPE-PTFE", "PTFE thread tape", 3, 1.15, 0.30, "B03", "PIPECO"),
    ("PAINT-W", "Interior paint white gallon", 11, 32.00, 18.00, "C01", "HUE"),
    ("PAINT-P", "Primer gallon", 5, 21.00, 12.00, "C01", "HUE"),
    ("BRUSH-2", "Paint brush 2 in", 14, 6.50, 2.40, "C02", "HUE"),
    ("ROLLER", "Paint roller 9 in", 8, 7.25, 2.80, "C02", "HUE"),
    ("SAND-120", "Sandpaper 120 grit 5 pack", 1, 4.40, 1.60, "C03", "HUE"),
    ("NAIL-8", "Common nail 8d 1 lb", 22, 4.95, 2.10, "D01", "NAILCO"),
    ("NAIL-16", "Common nail 16d 5 lb", 0, 18.00, 9.00, "D01", "NAILCO"),
    ("BRAD-18", "Brad nail 18 gauge box", 6, 9.80, 4.50, "D01", "NAILCO"),
    ("WIRE-14", "Electrical wire 14/2 50 ft", 4, 42.00, 26.00, "E01", "AMPCO"),
    ("WIRE-12", "Electrical wire 12/2 25 ft", 3, 28.00, 17.00, "E01", "AMPCO"),
    ("TAPE-E", "Electrical tape black", 30, 1.85, 0.40, "E02", "AMPCO"),
    ("BATT-AA", "Battery AA 8 pack", 16, 7.99, 3.20, "E03", "AMPCO"),
    ("BATT-9V", "Battery 9V single", 2, 3.49, 1.40, "E03", "AMPCO"),
    ("HINGE-3", "Door hinge 3 in pair", 10, 6.20, 2.50, "F01", "LOCKCO"),
    ("HASP-4", "Hasp and staple 4 in", 7, 5.40, 2.10, "F01", "LOCKCO"),
    ("LOCK-KEY", "Keyed entry lockset", 5, 19.00, 9.50, "F02", "LOCKCO"),
    ("KEY-BLANK", "House key blank", 25, 1.50, 0.25, "F02", "LOCKCO"),
    ("BLADE-10", "Circular saw blade 10 in", 3, 14.00, 6.50, "G01", "CUTCO"),
    ("HANDSAW", "Hand saw 15 in", 4, 16.50, 8.00, "G01", "CUTCO"),
    ("GLOVE-L", "Work gloves large", 12, 8.00, 3.25, "H01", "SAFECO"),
    ("GLOVE-M", "Work gloves medium", 1, 8.00, 3.25, "H01", "SAFECO"),
]


def write_demo(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "SKU": sku,
            "DESC": desc,
            "ONHAND": qty,
            "PRICE": price,
            "COST": cost,
            "BIN": bin_,
            "VENDOR": vendor,
        }
        for sku, desc, qty, price, cost, bin_, vendor in STOCK
    ]
    write_dbf(directory / "HARDWARE.DBF", FIELDS, rows)
    write_dbf(
        directory / "CUSTOMER.DBF",
        [("CUSTNO", "C", 6, 0), ("NAME", "C", 24, 0), ("PHONE", "C", 14, 0), ("CITY", "C", 16, 0)],
        [
            {"CUSTNO": "1001", "NAME": "Ada Martinez", "PHONE": "414-555-0101", "CITY": "Milwaukee"},
            {"CUSTNO": "1002", "NAME": "Ben Cho", "PHONE": "414-555-0144", "CITY": "West Allis"},
        ],
    )
    write_dbf(
        directory / "VENDOR.DBF",
        [("VENDNO", "C", 8, 0), ("NAME", "C", 16, 0), ("PHONE", "C", 14, 0)],
        [
            {"VENDNO": "BOLTCO", "NAME": "Boltco Supply", "PHONE": "800-555-0199"},
            {"VENDNO": "HUE", "NAME": "Hue Paint", "PHONE": "800-555-0170"},
        ],
    )
    config = directory / "backroom.json"
    if not config.exists():
        config.write_text(
            json.dumps(
                {
                    "shop_name": "Main Street Hardware",
                    "low_stock_at": 5,
                    "encoding": "cp1252",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return directory
