"""The counter. Reads the shop catalog and never writes the DBF."""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from backroom import __version__
from backroom.catalog import Catalog, Item, load_catalog, load_config
from backroom.embed import Embedder, default_embedder
from backroom.flows import Flow, FlowError, Runner, load_flow_text
from backroom.journal import Journal, journal_path
from backroom.nl import Interpretation, IntentIndex, explicit_flow, interpret
from backroom.search import Hit, SearchIndex, paginate

HELP = (
    "Ask in a sentence. Examples: hex bolt, lag screws under $1, running low, "
    "how much is the garden hose, start cycle count. "
    "F1 help, F3 low stock, F4 cycle count, F5 price check, F8 count log, Esc clears. "
    "Counts are saved in the SQLite shop database. The original DBF is not modified."
)


class Counter:
    def __init__(self, catalog: Catalog, embedder: Embedder | None = None, journal: Journal | None = None):
        self.catalog = catalog
        self.embedder = embedder or default_embedder()
        self.index = SearchIndex(catalog.items, self.embedder)
        self.journal = journal or Journal(journal_path(catalog.data_dir))
        self.flows = _load_flows(catalog.data_dir, self.catalog.warnings)
        self.intents = IntentIndex(self.embedder, self.flows)
        self.runner: Runner | None = None
        self.database = "dbf"
        self._lock = threading.Lock()
        self._last_query = ""
        self._forecast_by_sku: dict[str, dict[str, object]] = {}

    @classmethod
    def open(cls, data_dir: Path, embedder: Embedder | None = None) -> Counter:
        from backroom.shopdb import load_shop, shop_db_path

        data_dir = Path(data_dir)
        database = shop_db_path(data_dir)
        if database.is_file():
            return cls.open_sqlite(database, embedder=embedder)
        config = load_config(data_dir)
        catalog = load_catalog(data_dir, config)
        return cls(catalog, embedder=embedder)

    @classmethod
    def open_sqlite(cls, path: Path, embedder: Embedder | None = None) -> Counter:
        from backroom.shopdb import load_shop

        catalog = load_shop(Path(path))
        counter = cls(catalog, embedder=embedder, journal=Journal(Path(path)))
        counter.database = "sqlite"
        counter.refresh_forecasts()
        return counter

    def close(self) -> None:
        self.journal.close()

    def refresh_forecasts(self) -> None:
        """Reload cached stock-out / sales forecast badges from SQLite."""

        self._forecast_by_sku = {}
        if self.database != "sqlite":
            return
        try:
            from backroom.forecast import load_forecast_status, model_ready

            path = self.journal.path
            if not model_ready(path):
                return
            for sku, row in load_forecast_status(path).items():
                self._forecast_by_sku[sku] = {
                    "days_to_stockout": row.days_to_stockout,
                    "stockout_date": row.stockout_date,
                    "sales_next_7": row.sales_next_7,
                    "sales_next_14": row.sales_next_14,
                    "daily_demand": row.daily_demand,
                    "method": row.method,
                    "confidence": row.confidence,
                }
        except Exception:
            self._forecast_by_sku = {}

    def status(self) -> dict[str, object]:
        low = self._low_count()
        forecast_ready = bool(self._forecast_by_sku)
        return {
            "shop_name": self.catalog.config.shop_name,
            "file": Path(self.catalog.table.path).name,
            "records": len(self.catalog.items),
            "deleted": self.catalog.table.deleted,
            "truncated": self.catalog.table.truncated,
            "columns": self.catalog.columns,
            "model": self.embedder.name,
            "low_stock_at": self.catalog.config.low_stock_at,
            "low_stock": low,
            "flows": [{"name": flow.name, "title": flow.title} for flow in self.flows],
            "warnings": list(self.catalog.warnings),
            "read_only": True,
            "database": self.database,
            "version": __version__,
            "forecast_ready": forecast_ready,
            "files": [
                {"name": name, "score": score, "fields": fields}
                for name, score, fields in self.catalog.scores
            ],
        }

    def command(self, text: str, page: int = 0) -> dict[str, object]:
        with self._lock:
            return self._command(text, page)

    def _command(self, text: str, page: int) -> dict[str, object]:
        cleaned = " ".join(str(text).split())
        if self.runner is not None and not _interrupts(cleaned, self.flows):
            self.runner.push(cleaned)
            return self._flow_result()
        if self.runner is not None and _interrupts(cleaned, self.flows):
            self.runner = None

        reading = interpret(cleaned, self.intents, self.flows)
        self._last_query = cleaned
        cleared = reading.intent == "cancel"
        if cleared:
            reading = Interpretation(intent="browse", text="")
        if reading.intent == "help":
            return self._result("help", HELP, reading, [], 0)
        if reading.intent == "journal":
            return self._result("journal", "Count log. The shop file was not changed.", reading, [], 0)
        if reading.intent == "flow":
            return self._start_flow(reading)
        if reading.intent == "detail" and reading.sku:
            found = self.index.search(reading.sku)
            if found:
                return self._result("detail", _line(found[0].item), reading, found, 0)
        hits = self._lookup(reading)
        if reading.text:
            strong = [hit for hit in hits if hit.score >= 35]
            if strong:
                hits = strong
        page_rows, page_no, pages, total = paginate(hits, page)
        mode = _mode(reading)
        message = "Cleared." if cleared else _describe(reading, total)
        if reading.low_stock and self.catalog.columns.get("qty") is None:
            message += " · this file has no quantity column"
        return self._result(mode, message, reading, page_rows, page_no, pages, total)

    def _lookup(self, reading: Interpretation) -> list[Hit]:
        mask = self._mask(reading)
        if reading.intent == "browse" or not reading.text:
            pool = [item for item in self.catalog.items if mask is None or bool(mask[item.index])]
            pool.sort(key=lambda item: item.sku)
            return [Hit(item, 0.0, 0.0, 0.0, ()) for item in pool]
        return self.index.search(reading.text, mask)

    def _mask(self, reading: Interpretation) -> np.ndarray | None:
        if not reading.low_stock and reading.max_price is None and reading.min_price is None:
            return None
        flags = []
        limit = self.catalog.config.low_stock_at
        for item in self.catalog.items:
            ok = True
            if reading.low_stock:
                ok = item.qty is not None and item.qty <= limit
            if ok and reading.max_price is not None:
                if item.price is None:
                    ok = False
                elif reading.max_inclusive:
                    ok = item.price <= reading.max_price
                else:
                    ok = item.price < reading.max_price
            if ok and reading.min_price is not None:
                if item.price is None:
                    ok = False
                elif reading.min_inclusive:
                    ok = item.price >= reading.min_price
                else:
                    ok = item.price > reading.min_price
            flags.append(ok)
        return np.asarray(flags, dtype=bool)

    def _start_flow(self, reading: Interpretation) -> dict[str, object]:
        flow = next((item for item in self.flows if item.name == reading.flow_name), None)
        if flow is None:
            return self._result("help", "That flow is not on this counter.", reading, [], 0)
        self.runner = Runner(flow, self.index.search, self.journal)
        self.runner.start()
        return self._flow_result()

    def _flow_result(self) -> dict[str, object]:
        assert self.runner is not None
        view = self.runner.view()
        item = view["item"]
        picks = list(view["picks"])
        done = bool(view["done"])
        message = str(view["message"] or view["prompt"] or "")
        hits: list[Hit]
        if picks:
            hits = [hit if isinstance(hit, Hit) else Hit(hit, 0, 0, 0, ()) for hit in picks]
        elif isinstance(item, Item):
            hits = [Hit(item, 100.0, 100.0, 1.0, ("selected",))]
        else:
            hits = []
        flow_public = {
            "name": view["name"],
            "title": view["title"],
            "step": view["step"],
            "steps": view["steps"],
            "prompt": view["prompt"],
            "message": view["message"],
            "waiting": view["waiting"],
            "slot": view["slot"],
            "done": done,
        }
        if done:
            self.runner = None
            flow_public = None
        reading = Interpretation(intent="flow", text=self._last_query, flow_name=None)
        return self._result("flow", message, reading, hits, 0, flow=flow_public)

    def _result(
        self,
        mode: str,
        message: str,
        reading: Interpretation,
        hits: list[Hit],
        page: int,
        pages: int | None = None,
        total: int | None = None,
        flow: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if pages is None:
            pages = 1
            total = len(hits)
            page = 0
        selected = self._hit_json(hits[0]) if hits else None
        return {
            "mode": mode,
            "message": message,
            "model": self.embedder.name,
            "query": reading.text,
            "intent": reading.intent,
            "confidence": round(reading.confidence, 4),
            "page": page,
            "pages": pages,
            "total": total,
            "hits": [self._hit_json(hit) for hit in hits],
            "detail": selected,
            "flow": flow,
            "journal": self.journal.recent() if mode in {"journal", "flow"} else None,
            "low_stock_at": self.catalog.config.low_stock_at,
            "forecast_ready": bool(self._forecast_by_sku),
        }

    def _hit_json(self, hit: Hit) -> dict[str, object]:
        payload = _hit_json(hit)
        forecast = self._forecast_by_sku.get(hit.item.sku)
        if forecast:
            payload["forecast_out_days"] = forecast.get("days_to_stockout")
            payload["forecast_out_date"] = forecast.get("stockout_date")
            payload["forecast_sales_7"] = forecast.get("sales_next_7")
            payload["forecast_sales_14"] = forecast.get("sales_next_14")
            payload["forecast_method"] = forecast.get("method")
        return payload

    def _low_count(self) -> int:
        if self.catalog.columns.get("qty") is None:
            return 0
        limit = self.catalog.config.low_stock_at
        return sum(1 for item in self.catalog.items if item.qty is not None and item.qty <= limit)


def _interrupts(text: str, flows: list) -> bool:
    folded = text.lower().strip()
    if not folded:
        return False
    if folded.split()[0] in {"cancel", "quit", "esc", "escape"}:
        return True
    if folded in {"help", "?", "running low", "show journal", "show the journal"}:
        return True
    return explicit_flow(folded, flows) is not None and folded.startswith(("start ", "begin ", "open "))


def _load_flows(data_dir: Path, warnings: list[str]) -> list[Flow]:
    by_name: dict[str, Flow] = {}
    builtin = Path(__file__).resolve().parent / "templates" / "flows"
    for path in _flow_paths(builtin) + _flow_paths(data_dir / "flows"):
        try:
            flow = load_flow_text(path.read_text(encoding="utf-8"), path.name)
        except (OSError, FlowError) as exc:
            warnings.append(f"{path.name}: {exc}")
            continue
        by_name[flow.name] = flow
    return list(by_name.values())


def _flow_paths(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.iterdir() if path.suffix == ".flow")


def _mode(reading: Interpretation) -> str:
    if reading.intent == "price_check":
        return "price"
    if reading.low_stock or reading.intent == "low_stock":
        return "low"
    if reading.text or reading.max_price is not None or reading.min_price is not None:
        return "search"
    return "browse"


def _describe(reading: Interpretation, total: int) -> str:
    bits: list[str] = []
    if reading.intent == "browse" and not reading.text:
        bits.append("browse")
    elif reading.intent == "low_stock" or reading.low_stock:
        bits.append("low stock")
    elif reading.intent == "price_check":
        bits.append("price check")
    elif reading.intent == "detail":
        bits.append("item")
    else:
        bits.append("search")
    if reading.text:
        bits.append(f'"{reading.text}"')
    if reading.min_price is not None:
        word = "at or over" if reading.min_inclusive else "over"
        bits.append(f"{word} ${reading.min_price:.2f}")
    if reading.max_price is not None:
        word = "at or under" if reading.max_inclusive else "under"
        bits.append(f"{word} ${reading.max_price:.2f}")
    noun = "match" if total == 1 else "matches"
    bits.append(f"{total} {noun}")
    return " · ".join(bits)


def _line(item: Item) -> str:
    qty = "" if item.qty is None else f"{item.qty:g}"
    price = "" if item.price is None else f"{item.price:.2f}"
    return f"{item.sku}  {item.description}  on hand {qty}  price {price}".rstrip()


def _hit_json(hit: Hit) -> dict[str, object]:
    item = hit.item
    return {
        "sku": item.sku,
        "description": item.description,
        "qty": item.qty,
        "price": item.price,
        "cost": item.cost,
        "bin": item.bin,
        "vendor": item.vendor,
        "recno": item.recno,
        "source": item.source,
        "score": hit.score,
        "fuzzy": hit.fuzzy,
        "embed": hit.embed,
        "reasons": list(hit.reasons),
        "raw": item.raw,
    }
