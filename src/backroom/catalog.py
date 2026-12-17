"""Load a folder of shop DBFs and decide which file is the inventory."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from backroom.dbf import DbfError, DbfTable, read_dbf

SKU_NAMES = {
    "SKU",
    "ITEM",
    "ITEMNO",
    "ITEM_NO",
    "PART",
    "PARTNO",
    "PART_NO",
    "STOCK",
    "STOCKNO",
    "STOCK_NO",
    "CODE",
    "PRODUCT",
    "ITEMNUM",
}
DESC_NAMES = {"DESC", "DESCR", "DESCRIPT", "DESCRIPTION", "NAME", "ITEMNAME", "TITLE"}
QTY_NAMES = {"QTY", "ONHAND", "ON_HAND", "QOH", "QUANTITY", "STOCKQTY", "QTYOH", "UNITS"}
PRICE_NAMES = {"PRICE", "RETAIL", "UNITPRICE", "SELL", "LIST", "SELLPRICE"}
COST_NAMES = {"COST", "UNITCOST", "AVGCOST"}
BIN_NAMES = {"BIN", "LOCATION", "LOC", "AISLE", "SHELF"}
VENDOR_NAMES = {"VENDOR", "SUPPLIER", "VENDNO", "VEND"}


class CatalogError(Exception):
    """The folder has no readable inventory table."""


@dataclass
class Item:
    index: int
    sku: str
    description: str
    qty: float | None
    price: float | None
    cost: float | None
    bin: str
    vendor: str
    recno: int
    source: str
    raw: dict[str, object]


@dataclass
class ShopConfig:
    shop_name: str = "Shop inventory"
    inventory_file: str = ""
    encoding: str = "cp1252"
    low_stock_at: float = 5
    columns: dict[str, str] = field(default_factory=dict)


@dataclass
class Catalog:
    config: ShopConfig
    data_dir: Path
    table: DbfTable
    items: list[Item]
    columns: dict[str, str | None]
    scores: list[tuple[str, int, list[str]]]
    warnings: list[str]


def load_config(data_dir: Path) -> ShopConfig:
    path = data_dir / "backroom.json"
    if not path.exists():
        return ShopConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CatalogError(f"backroom.json is not valid JSON ({exc})") from exc
    if not isinstance(raw, dict):
        raise CatalogError("backroom.json must be an object")
    columns = raw.get("columns") or {}
    if not isinstance(columns, dict):
        raise CatalogError("backroom.json columns must be an object")
    low = raw.get("low_stock_at", 5)
    try:
        low_value = float(low)
    except (TypeError, ValueError) as exc:
        raise CatalogError("low_stock_at must be a number") from exc
    return ShopConfig(
        shop_name=str(raw.get("shop_name") or "Shop inventory"),
        inventory_file=str(raw.get("inventory_file") or ""),
        encoding=str(raw.get("encoding") or "cp1252"),
        low_stock_at=low_value,
        columns={str(key): str(value) for key, value in columns.items() if value not in (None, "")},
    )


def load_catalog(data_dir: Path, config: ShopConfig | None = None) -> Catalog:
    data_dir = data_dir.resolve()
    if not data_dir.is_dir():
        raise CatalogError(f"{data_dir} is not a folder")
    config = config or load_config(data_dir)
    paths = sorted(
        path
        for path in data_dir.iterdir()
        if path.is_file() and path.suffix.lower() == ".dbf"
    )
    if config.inventory_file:
        wanted = data_dir / config.inventory_file
        paths = [wanted]
        if not wanted.is_file():
            raise CatalogError(f"Inventory file {config.inventory_file} is not in {data_dir}")

    scored: list[tuple[int, DbfTable]] = []
    report: list[tuple[str, int, list[str]]] = []
    warnings: list[str] = []
    for path in paths:
        try:
            table = read_dbf(path, encoding=config.encoding)
        except LookupError as exc:
            raise CatalogError(f"Encoding {config.encoding!r} is not available") from exc
        except DbfError as exc:
            warnings.append(str(exc))
            continue
        names = table.field_names
        score = _score(names)
        report.append((path.name, score, names))
        scored.append((score, table))
        if table.truncated:
            warnings.append(f"{path.name} ended early. Backroom is using the records that are intact.")
        if table.deleted:
            warnings.append(f"{path.name} has {table.deleted} deleted records, and they are hidden.")

    if not scored:
        raise CatalogError(_empty_message(data_dir, warnings))

    if config.inventory_file:
        chosen = scored[0][1]
    else:
        score, chosen = max(scored, key=lambda pair: (pair[0], pair[1].path))
        if score < 6:
            details = ", ".join(f"{name} ({score_} : {', '.join(fields)})" for name, score_, fields in report)
            raise CatalogError(
                "None of the DBF files look like an inventory. "
                f"Found {details}. Set inventory_file and columns in backroom.json."
            )

    columns = _resolve_columns(chosen.field_names, config.columns)
    if columns["sku"] is None or columns["desc"] is None:
        raise CatalogError(
            f"{Path(chosen.path).name} needs a stock number column and a description column. "
            "Set columns in backroom.json."
        )
    items = [_item(record.recno, record.values, columns, Path(chosen.path).name, index)
             for index, record in enumerate(chosen.records)]
    items = [item for item in items if item.sku or item.description]
    for index, item in enumerate(items):
        item.index = index
    return Catalog(
        config=config,
        data_dir=data_dir,
        table=chosen,
        items=items,
        columns=columns,
        scores=report,
        warnings=warnings,
    )


def _item(recno: int, values: dict[str, object], columns: dict[str, str | None], source: str, index: int) -> Item:
    sku = _text(values.get(columns["sku"] or ""))
    desc = _text(values.get(columns["desc"] or ""))
    return Item(
        index=index,
        sku=sku,
        description=desc,
        qty=_float(values.get(columns["qty"])) if columns["qty"] else None,
        price=_float(values.get(columns["price"])) if columns["price"] else None,
        cost=_float(values.get(columns["cost"])) if columns["cost"] else None,
        bin=_text(values.get(columns["bin"])) if columns["bin"] else "",
        vendor=_text(values.get(columns["vendor"])) if columns["vendor"] else "",
        recno=recno,
        source=source,
        raw={key: _jsonable(value) for key, value in values.items()},
    )


def _resolve_columns(names: list[str], explicit: dict[str, str]) -> dict[str, str | None]:
    lookup = {name.upper(): name.upper() for name in names}

    def pick(role: str, aliases: set[str]) -> str | None:
        wanted = explicit.get(role, "").strip().upper()
        if wanted:
            if wanted not in lookup:
                raise CatalogError(f"Column {role}={wanted} is not in the inventory file")
            return wanted
        for name in names:
            if name.upper() in aliases:
                return name.upper()
        return None

    return {
        "sku": pick("sku", SKU_NAMES),
        "desc": pick("desc", DESC_NAMES),
        "qty": pick("qty", QTY_NAMES),
        "price": pick("price", PRICE_NAMES),
        "cost": pick("cost", COST_NAMES),
        "bin": pick("bin", BIN_NAMES),
        "vendor": pick("vendor", VENDOR_NAMES),
    }


def _score(names: list[str]) -> int:
    folded = {name.upper() for name in names}
    score = 0
    if folded & SKU_NAMES:
        score += 4
    if folded & DESC_NAMES:
        score += 3
    if folded & QTY_NAMES:
        score += 4
    if folded & PRICE_NAMES:
        score += 3
    if folded & BIN_NAMES:
        score += 1
    if folded & COST_NAMES:
        score += 1
    return score


def _text(value: object) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _float(value: object) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def _jsonable(value: object) -> object:
    if isinstance(value, float):
        return value
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def _empty_message(data_dir: Path, warnings: list[str]) -> str:
    extra = f" {warnings[0]}" if warnings else ""
    return f"No readable DBF files in {data_dir}.{extra}"
