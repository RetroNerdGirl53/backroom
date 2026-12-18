"""Terminal counter. Opens a SQLite shop (or imports a DBF folder first)."""

from __future__ import annotations

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.timer import Timer
from textual.widgets import DataTable, Footer, Header, Input, Static

from datetime import datetime, timedelta, timezone

from backroom.forecast import (
    TRAIN_ESTIMATE_MINUTES,
    assess_readiness,
    bar_chart,
    latest_job,
    load_cached_forecasts,
    mark_notice_seen,
    mark_ready_notified,
    model_ready,
    model_trained_at,
    notice_seen,
    readiness_notice_text,
    ready_notified,
    run_due_jobs,
    schedule_training,
    sparkline,
)
from backroom.service import Counter

DEBOUNCE = 0.18


class BackroomApp(App[None]):
    """Browse a shop that now lives in SQLite."""

    CSS = """
    Screen {
        background: #000066;
        color: #ffffff;
    }
    Header {
        background: #0000aa;
        color: #55ffff;
        text-style: bold;
    }
    Footer {
        background: #0000aa;
        color: #ffff55;
    }
    #banner {
        background: #0000aa;
        color: #55ffff;
        height: 1;
        padding: 0 1;
        text-style: bold;
    }
    #meta {
        background: #000088;
        color: #aaddff;
        height: 1;
        padding: 0 1;
    }
    #message {
        background: #000066;
        color: #ffffff;
        height: 1;
        padding: 0 1;
    }
    #flow {
        background: #aa5500;
        color: #ffff55;
        height: 1;
        padding: 0 1;
        text-style: bold;
        display: none;
    }
    #flow.visible {
        display: block;
    }
    #keys {
        background: #0000aa;
        color: #ffff55;
        height: 1;
        padding: 0 1;
    }
    #workspace {
        height: 1fr;
    }
    DataTable {
        background: #000066;
        color: #ffffff;
        height: 1fr;
        border: tall #55ffff;
    }
    DataTable > .datatable--header {
        background: #0000aa;
        color: #55ffff;
        text-style: bold;
    }
    DataTable > .datatable--cursor {
        background: #ffff55;
        color: #000000;
        text-style: bold;
    }
    DataTable > .datatable--even-row {
        background: #000077;
    }
    #side {
        width: 38;
        background: #000088;
        border: tall #55ffff;
        padding: 0 1;
        color: #ffffff;
    }
    #side-title {
        color: #55ffff;
        text-style: bold;
        padding: 1 0 0 0;
    }
    #detail {
        color: #ffffff;
    }
    #detail .label {
        color: #55ffff;
    }
    #detail .ok {
        color: #55ff55;
        text-style: bold;
    }
    #detail .low {
        color: #ffff55;
        text-style: bold;
    }
    #detail .out {
        color: #ff5555;
        text-style: bold;
    }
    #detail .price {
        color: #ffff55;
    }
    #statusbar {
        background: #000044;
        color: #aaddff;
        height: 1;
        padding: 0 1;
    }
    #cmd {
        background: #000000;
        color: #ffff55;
        border: tall #ffff55;
        margin: 0 1;
        padding: 0 1;
    }
    #cmd:focus {
        border: tall #55ffff;
    }
    """

    BINDINGS = [
        Binding("f1", "help", "Help", show=True, priority=True),
        Binding("f3", "low", "Low", show=True, priority=True),
        Binding("f4", "cycle", "Count", show=True, priority=True),
        Binding("f5", "price", "Price", show=True, priority=True),
        Binding("f6", "receive", "Recv", show=True, priority=True),
        Binding("f7", "forecast", "Forecast", show=True, priority=True),
        Binding("f8", "journal", "Log", show=True, priority=True),
        Binding("escape", "cancel", "Clear", show=True, priority=True),
        Binding("slash", "focus_cmd", "Search", show=True, priority=True),
        Binding("ctrl+f", "focus_cmd", "Find", show=False, priority=True),
        Binding("pageup", "page_up", "PgUp", show=True, priority=True),
        Binding("pagedown", "page_down", "PgDn", show=True, priority=True),
        Binding("ctrl+q", "quit", "Quit", show=True, priority=True),
    ]

    def __init__(self, counter: Counter):
        super().__init__()
        self.counter = counter
        self.page = 0
        self.last: dict[str, object] = {}
        self._live_text = ""
        self._debounce: Timer | None = None
        self._request = 0
        self.title = str(counter.status().get("shop_name") or "Backroom")

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Static("", id="banner")
        yield Static("", id="meta")
        yield Static("Ready.", id="message")
        yield Static("", id="flow")
        yield Static(
            "F1 Help  F3 Low  F4 Count  F5 Price  F6 Recv  F7 Forecast  F8 Log  Esc Clear  / Search",
            id="keys",
        )
        with Horizontal(id="workspace"):
            yield DataTable(id="grid", cursor_type="row", zebra_stripes=True)
            with Vertical(id="side"):
                yield Static("ITEM", id="side-title")
                yield Static("", id="detail")
        yield Static("", id="statusbar")
        yield Input(placeholder="stock number, description, or sentence  ·  / to focus", id="cmd")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#grid", DataTable)
        table.add_columns("SKU", "Description", "Bin", "On hand", "Out", "Sales7", "Price", "Match")
        table.cursor_type = "row"
        self.query_one("#cmd", Input).focus()
        self._paint_chrome()
        self._run("", 0, clear_input=False)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "cmd":
            return
        if self.last.get("flow"):
            return
        text = event.value
        self._live_text = text
        if self._debounce is not None:
            self._debounce.stop()
        self._debounce = self.set_timer(DEBOUNCE, lambda: self._live_search(text))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self._debounce is not None:
            self._debounce.stop()
            self._debounce = None
        text = event.value.strip()
        waiting = self._waiting()
        if not text and waiting == "pick":
            table = self.query_one("#grid", DataTable)
            text = str(table.cursor_row + 1)
        self._run(text, 0, clear_input=True)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._show_detail(event.cursor_row)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if self._waiting() == "pick":
            self._run(str(event.cursor_row + 1), 0, clear_input=True)

    def action_help(self) -> None:
        self._run("help", 0, clear_input=True)

    def action_low(self) -> None:
        self._run("running low", 0, clear_input=True)

    def action_cycle(self) -> None:
        self._run("start cycle count", 0, clear_input=True)

    def action_price(self) -> None:
        self._run("start price check", 0, clear_input=True)

    def action_receive(self) -> None:
        self._run("start receiving note", 0, clear_input=True)

    def action_forecast(self) -> None:
        self.push_screen(ForecastScreen(self.counter))

    def action_journal(self) -> None:
        self._run("show journal", 0, clear_input=True)

    def action_cancel(self) -> None:
        if self._debounce is not None:
            self._debounce.stop()
            self._debounce = None
        self._run("cancel", 0, clear_input=True)

    def action_focus_cmd(self) -> None:
        cmd = self.query_one("#cmd", Input)
        cmd.focus()
        if cmd.value == "/":
            cmd.value = ""

    def action_page_up(self) -> None:
        if self.last.get("flow"):
            return
        self._run(str(self.last.get("query") or self._live_text or ""), max(0, self.page - 1), clear_input=False)

    def action_page_down(self) -> None:
        if self.last.get("flow"):
            return
        pages = int(self.last.get("pages") or 1)
        self._run(
            str(self.last.get("query") or self._live_text or ""),
            min(pages - 1, self.page + 1),
            clear_input=False,
        )

    def _waiting(self) -> str:
        flow = self.last.get("flow")
        if isinstance(flow, dict):
            return str(flow.get("waiting") or "")
        return ""

    def _live_search(self, text: str) -> None:
        if self.last.get("flow"):
            return
        if text != self._live_text:
            return
        self._run(text.strip(), 0, clear_input=False)

    def _run(self, text: str, page: int, *, clear_input: bool) -> None:
        self._request += 1
        request = self._request
        body = self.counter.command(text, page)
        if request != self._request:
            return
        self.last = body
        self.page = int(body.get("page") or 0)
        if clear_input:
            cmd = self.query_one("#cmd", Input)
            cmd.value = ""
            self._live_text = ""
            cmd.focus()
        self.query_one("#message", Static).update(str(body.get("message") or ""))
        flow = body.get("flow")
        flow_el = self.query_one("#flow", Static)
        if isinstance(flow, dict) and flow:
            prompt = str(flow.get("prompt") or flow.get("title") or "Flow")
            waiting = str(flow.get("waiting") or "")
            tip = "  ·  Enter a row number, or highlight and Enter" if waiting == "pick" else ""
            flow_el.update(f"FLOW  {prompt}{tip}")
            flow_el.add_class("visible")
        else:
            flow_el.update("")
            flow_el.remove_class("visible")
        self._fill_table(body)
        self._paint_chrome()

    def _paint_chrome(self) -> None:
        status = self.counter.status()
        shop = str(status.get("shop_name") or "Backroom")
        self.title = shop
        self.query_one("#banner", Static).update(shop)
        engine = "SQLite shop" if status.get("database") == "sqlite" else "DBF live"
        bits = [
            str(status.get("file") or ""),
            f"{status.get('records')} stock rows",
            engine,
            str(status.get("model") or ""),
        ]
        low = status.get("low_stock")
        if low:
            bits.append(f"{low} low")
        if status.get("forecast_ready"):
            bits.append("ML forecasts on")
        self.query_one("#meta", Static).update("  ·  ".join(bit for bit in bits if bit))
        source = str(status.get("file") or "")
        bar = Text()
        bar.append("Read-only source  ", style="#aaddff")
        bar.append(source or "(imported)", style="bold #55ffff")
        bar.append("  ·  counts in SQLite  ·  original DBF unchanged", style="#aaddff")
        if status.get("warnings"):
            bar.append("  ·  ", style="#aaddff")
            bar.append("; ".join(str(item) for item in status["warnings"]), style="#ffff55")
        self.query_one("#statusbar", Static).update(bar)

    def _fill_table(self, body: dict[str, object]) -> None:
        table = self.query_one("#grid", DataTable)
        table.clear()
        hits = body.get("hits") or []
        if not isinstance(hits, list):
            hits = []
        limit = float(body.get("low_stock_at") or self.counter.catalog.config.low_stock_at)
        for index, hit in enumerate(hits):
            if not isinstance(hit, dict):
                continue
            qty = hit.get("qty")
            price = hit.get("price")
            score = hit.get("score")
            table.add_row(
                Text(str(hit.get("sku") or ""), style="bold #ffffff"),
                Text(str(hit.get("description") or ""), style="#ffffff"),
                Text(str(hit.get("bin") or ""), style="#aaddff"),
                _qty_cell(qty, limit),
                _out_cell(hit.get("forecast_out_days")),
                _sales_cell(hit.get("forecast_sales_7")),
                _price_cell(price),
                _score_cell(score),
                key=f"row-{index}",
            )
        if hits:
            table.move_cursor(row=0, column=0)
            self._show_detail(0)
        else:
            self.query_one("#detail", Static).update("")
        total = int(body.get("total") or 0)
        pages = int(body.get("pages") or 1)
        page = int(body.get("page") or 0)
        mode = str(body.get("mode") or "browse")
        self.sub_title = f"{mode}  ·  page {page + 1}/{pages}  ·  {total} match{'es' if total != 1 else ''}"

    def _show_detail(self, row: int) -> None:
        hits = self.last.get("hits") or []
        detail = self.query_one("#detail", Static)
        if not isinstance(hits, list) or row < 0 or row >= len(hits):
            detail.update("")
            return
        hit = hits[row]
        if not isinstance(hit, dict):
            return
        limit = float(self.last.get("low_stock_at") or self.counter.catalog.config.low_stock_at)
        qty = hit.get("qty")
        stock = _stock_label(qty, limit)
        lines = Text()
        lines.append("SKU\n", style="#55ffff")
        lines.append(f"{hit.get('sku') or ''}\n\n", style="bold #ffffff")
        lines.append("Description\n", style="#55ffff")
        lines.append(f"{hit.get('description') or ''}\n\n", style="#ffffff")
        lines.append("Bin  ", style="#55ffff")
        lines.append(f"{hit.get('bin') or '—'}\n", style="#aaddff")
        lines.append("On hand  ", style="#55ffff")
        lines.append(f"{_qty(qty) or '—'}  ", style=stock[1])
        lines.append(f"{stock[0]}\n", style=stock[1])
        out_days = hit.get("forecast_out_days")
        if out_days is not None:
            lines.append("Forecast out  ", style="#55ffff")
            lines.append(f"{_out_label(out_days)}\n", style=_out_style(out_days))
        sales7 = hit.get("forecast_sales_7")
        if sales7 is not None:
            lines.append("Forecast sales (7d)  ", style="#55ffff")
            lines.append(f"{float(sales7):.1f}\n", style="#ffff55")
        lines.append("Price  ", style="#55ffff")
        lines.append(f"{_money(hit.get('price')) or '—'}\n", style="#ffff55")
        lines.append("Cost  ", style="#55ffff")
        lines.append(f"{_money(hit.get('cost')) or '—'}\n", style="#ffffff")
        lines.append("Vendor  ", style="#55ffff")
        lines.append(f"{hit.get('vendor') or '—'}\n", style="#ffffff")
        if hit.get("score"):
            lines.append("\nMatch  ", style="#55ffff")
            lines.append(str(hit.get("score")), style="#55ff55")
            reasons = hit.get("reasons") or []
            if isinstance(reasons, list) and reasons:
                lines.append(f"  ({', '.join(str(item) for item in reasons)})", style="#aaddff")
            lines.append("\n")
        journal = self.last.get("journal")
        if isinstance(journal, list) and journal:
            lines.append("\nRecent counts\n", style="#55ffff")
            for event in journal[:6]:
                if isinstance(event, dict):
                    lines.append(
                        f"  {event.get('ts')}  {event.get('sku')}  {event.get('detail')}\n",
                        style="#ffffff",
                    )
        detail.update(lines)


class ForecastScreen(Screen[None]):
    """ML hub: readiness notice → schedule train → stock-out / sales charts."""

    CSS = """
    ForecastScreen {
        background: #000066;
        color: #ffffff;
    }
    #fc-title {
        background: #0000aa;
        color: #55ffff;
        text-style: bold;
        height: 1;
        padding: 0 1;
    }
    #fc-keys {
        background: #0000aa;
        color: #ffff55;
        height: 1;
        padding: 0 1;
    }
    #fc-body {
        height: 1fr;
        padding: 1 2;
        background: #000066;
        color: #ffffff;
    }
    #fc-grid {
        height: 1fr;
        border: tall #55ffff;
    }
    #fc-chart {
        width: 48;
        background: #000088;
        border: tall #ffff55;
        padding: 0 1;
        color: #ffffff;
    }
    DataTable > .datatable--cursor {
        background: #ffff55;
        color: #000000;
        text-style: bold;
    }
    """

    BINDINGS = [
        Binding("escape", "close", "Back", show=True, priority=True),
        Binding("f7", "close", "Back", show=False, priority=True),
        Binding("q", "close", "Back", show=False, priority=True),
        Binding("b", "build", "Build", show=True, priority=True),
        Binding("enter", "build", "Build", show=False, priority=True),
        Binding("r", "refresh", "Refresh", show=True, priority=True),
    ]

    def __init__(self, counter: Counter):
        super().__init__()
        self.counter = counter
        self.path = counter.journal.path
        self.rows: list = []
        self.mode = "hub"

    def compose(self) -> ComposeResult:
        yield Static("ML FORECAST  ·  XGBoost demand model", id="fc-title")
        yield Static("Esc back  ·  B Build model  ·  R Refresh", id="fc-keys")
        yield Static("", id="fc-body")
        with Horizontal(id="fc-results"):
            yield DataTable(id="fc-grid", cursor_type="row", zebra_stripes=True)
            yield Static("", id="fc-chart")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#fc-results").display = False
        table = self.query_one("#fc-grid", DataTable)
        table.add_columns("SKU", "On hand", "Daily", "Stock-out", "Sales7", "Method")
        self._refresh_view()
        self.set_interval(2.0, self._poll_jobs)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if self.mode == "results":
            self._paint_chart(event.cursor_row)

    def action_close(self) -> None:
        self.app.pop_screen()

    def action_refresh(self) -> None:
        run_due_jobs(self.path)
        self.counter.refresh_forecasts()
        self._refresh_view()

    def action_build(self) -> None:
        readiness = assess_readiness(self.path)
        if not readiness.ready:
            return
        if model_ready(self.path):
            return
        job = latest_job(self.path)
        if job and job.status in {"scheduled", "running"}:
            return
        self.app.push_screen(ScheduleTrainScreen(self.path), self._after_schedule)

    def _after_schedule(self, scheduled: bool | None) -> None:
        if scheduled:
            self.counter.refresh_forecasts()
            self._refresh_view()

    def _poll_jobs(self) -> None:
        before = model_ready(self.path)
        run_due_jobs(self.path)
        after = model_ready(self.path)
        if after != before or (latest_job(self.path) and latest_job(self.path).status == "running"):
            self.counter.refresh_forecasts()
            self._refresh_view()

    def _refresh_view(self) -> None:
        path = self.path
        readiness = assess_readiness(path)
        body = self.query_one("#fc-body", Static)
        results = self.query_one("#fc-results")
        keys = self.query_one("#fc-keys", Static)

        if not notice_seen(path):
            mark_notice_seen(path)
            body.display = True
            results.display = False
            self.mode = "notice"
            text = Text()
            text.append("First-time ML setup\n\n", style="bold #ffff55")
            text.append(readiness_notice_text(readiness), style="#ffffff")
            text.append("\nPress Esc when you have read this. Open F7 again to continue.\n", style="#aaddff")
            body.update(text)
            keys.update("Esc back  ·  thresholds are fixed in Backroom")
            return

        if model_ready(path):
            body.display = False
            results.display = True
            self.mode = "results"
            keys.update("Esc back  ·  highlight a SKU for charts  ·  R refresh")
            self.rows = load_cached_forecasts(path, self.counter.catalog.items, horizon=14)
            self._fill_results()
            return

        job = latest_job(path)
        body.display = True
        results.display = False
        text = Text()
        if job and job.status == "scheduled":
            self.mode = "scheduled"
            text.append("Training scheduled\n\n", style="bold #ffff55")
            text.append(f"Starts at  {job.scheduled_for}\n", style="#ffffff")
            text.append("Backroom will train and test automatically, then unlock forecasts.\n", style="#aaddff")
            text.append("Press R to check for a due job now.\n", style="#aaddff")
            keys.update("Esc back  ·  R run due job now")
        elif job and job.status == "running":
            self.mode = "running"
            text.append("Training in progress…\n", style="bold #ffff55")
            text.append(job.message or "Fitting XGBoost\n", style="#ffffff")
            keys.update("Esc back  ·  R refresh")
        elif job and job.status == "failed":
            self.mode = "failed"
            text.append("Training failed\n\n", style="bold #ff5555")
            text.append(f"{job.message}\n\n", style="#ffffff")
            text.append("Press B to schedule again after fixing sales history.\n", style="#aaddff")
            keys.update("Esc back  ·  B rebuild  ·  R refresh")
        elif readiness.ready:
            self.mode = "ready"
            if not ready_notified(path):
                mark_ready_notified(path)
            text.append("Ready to train your first model\n\n", style="bold #55ff55")
            text.append(readiness_notice_text(readiness), style="#ffffff")
            text.append(
                f"\nEstimated train + test: about {TRAIN_ESTIMATE_MINUTES} minutes.\n"
                "Prefer after hours so the counter stays snappy.\n\n"
                "Press B to schedule Build model.\n",
                style="#ffff55",
            )
            keys.update("Esc back  ·  B Build model")
        else:
            self.mode = "collecting"
            text.append("Collecting sales history\n\n", style="bold #ffff55")
            text.append(readiness_notice_text(readiness), style="#ffffff")
            if readiness.missing:
                text.append("\nStill needed: " + "; ".join(readiness.missing) + "\n", style="#ff5555")
            text.append(
                "\nLoad daily units into sales_daily (sku, day, units).\n"
                "Sample shops already seed synthetic history past these thresholds.\n",
                style="#aaddff",
            )
            keys.update("Esc back  ·  R refresh counts")
        body.update(text)

    def _fill_results(self) -> None:
        table = self.query_one("#fc-grid", DataTable)
        table.clear()
        trained = model_trained_at(self.path) or ""
        self.query_one("#fc-title", Static).update(
            f"ML FORECAST  ·  model ready{('  ·  ' + trained) if trained else ''}"
        )
        for index, row in enumerate(self.rows):
            stockout = "—"
            style = "#55ff55"
            if row.days_to_stockout is None:
                stockout = "n/a"
                style = "#aaddff"
            elif row.days_to_stockout <= 0:
                stockout = "NOW"
                style = "bold #ff5555"
            elif row.days_to_stockout <= 14:
                stockout = f"{row.days_to_stockout:.0f}d"
                style = "bold #ffff55"
            else:
                stockout = f"{row.days_to_stockout:.0f}d"
            on_hand = "" if row.on_hand is None else f"{row.on_hand:g}"
            table.add_row(
                Text(row.sku, style="bold #ffffff"),
                Text(on_hand, style=style),
                Text(f"{row.daily_demand:.2f}", style="#ffff55"),
                Text(stockout, style=style),
                Text(f"{row.sales_next_7:.1f}", style="#ffff55"),
                Text(row.method, style="#aaddff"),
                key=f"fc-{index}",
            )
        if self.rows:
            table.move_cursor(row=0, column=0)
            self._paint_chart(0)

    def _paint_chart(self, row: int) -> None:
        panel = self.query_one("#fc-chart", Static)
        if row < 0 or row >= len(self.rows):
            panel.update("")
            return
        item = self.rows[row]
        text = Text()
        text.append(f"{item.sku}\n", style="bold #55ffff")
        text.append(f"{item.description}\n\n", style="#ffffff")
        text.append("History sparkline\n", style="#55ffff")
        hist = [point.units for point in item.history[-60:]]
        text.append(sparkline(hist, width=40) + "\n", style="#55ff55")
        text.append("14-day sales forecast (XGBoost + naive)\n", style="#ffff55")
        for line in bar_chart(item.sales_forecast, naive=item.naive_forecast, width=36, height=5):
            text.append(line + "\n", style="#ffff55")
        total = sum(point.units for point in item.sales_forecast)
        naive_total = sum(point.units for point in item.naive_forecast)
        text.append(f"\nNext 14 days ≈ {total:.1f}  (naive {naive_total:.1f})\n", style="#ffffff")
        text.append(f"Next 7 days ≈ {item.sales_next_7:.1f}\n", style="#ffffff")
        text.append(f"Model  {item.method}  ·  {item.confidence}\n", style="#aaddff")
        if item.stockout_date is not None and item.days_to_stockout is not None:
            text.append(
                f"Stock-out  {item.stockout_date.isoformat()}  ({item.days_to_stockout:.1f}d)\n",
                style="bold #ff5555" if item.days_to_stockout <= 14 else "#55ff55",
            )
        panel.update(text)


class ScheduleTrainScreen(Screen[bool]):
    """Confirm Build model: duration estimate + after-hours start time."""

    CSS = """
    ScheduleTrainScreen {
        background: #000066;
        color: #ffffff;
        align: center middle;
    }
    #sch-box {
        width: 72;
        height: auto;
        background: #000088;
        border: tall #ffff55;
        padding: 1 2;
    }
    #sch-title {
        color: #ffff55;
        text-style: bold;
        padding-bottom: 1;
    }
    #sch-when {
        border: tall #55ffff;
        background: #000000;
        color: #ffff55;
    }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", show=True, priority=True),
        Binding("enter", "confirm", "Schedule", show=True, priority=True),
    ]

    def __init__(self, path):
        super().__init__()
        self.path = path
        default = datetime.now().replace(hour=22, minute=0, second=0, microsecond=0)
        if default <= datetime.now():
            default = default + timedelta(days=1)
        self._default = default

    def compose(self) -> ComposeResult:
        with Vertical(id="sch-box"):
            yield Static("Build model — schedule training", id="sch-title")
            yield Static(
                f"Estimated duration: about {TRAIN_ESTIMATE_MINUTES} minutes "
                "(train + holdout test).\n"
                "Run after hours when the counter is quiet.\n"
                "Enter local start time as YYYY-MM-DD HH:MM  (or leave the default)."
            )
            yield Input(
                value=self._default.strftime("%Y-%m-%d %H:%M"),
                placeholder="YYYY-MM-DD HH:MM",
                id="sch-when",
            )
            yield Static("Enter = schedule   Esc = cancel", id="sch-keys")

    def on_mount(self) -> None:
        self.query_one("#sch-when", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "sch-when":
            self.action_confirm()

    def action_cancel(self) -> None:
        self.dismiss(False)

    def action_confirm(self) -> None:
        raw = self.query_one("#sch-when", Input).value.strip()
        try:
            when = datetime.strptime(raw, "%Y-%m-%d %H:%M")
        except ValueError:
            self.query_one("#sch-keys", Static).update("Use YYYY-MM-DD HH:MM")
            return
        when = when.replace(tzinfo=timezone.utc)
        schedule_training(self.path, when, message="After-hours XGBoost train")
        self.dismiss(True)


def run_tui(counter: Counter) -> None:
    try:
        BackroomApp(counter).run()
    finally:
        counter.close()



def _qty(value: object) -> str:
    if value is None or value == "":
        return ""
    number = float(value)
    if abs(number - round(number)) < 1e-6:
        return str(int(round(number)))
    return f"{number:.2f}"


def _money(value: object) -> str:
    if value is None or value == "":
        return ""
    return f"{float(value):.2f}"


def _stock_label(value: object, limit: float) -> tuple[str, str]:
    if value is None or value == "":
        return ("", "#ffffff")
    number = float(value)
    if number <= 0:
        return ("OUT", "bold #ff5555")
    if number <= limit:
        return ("LOW", "bold #ffff55")
    return ("OK", "bold #55ff55")


def _qty_cell(value: object, limit: float) -> Text:
    text = _qty(value)
    cell = Text(text)
    if value is None or value == "":
        return cell
    number = float(value)
    if number <= 0:
        cell.stylize("bold #ff5555")
    elif number <= limit:
        cell.stylize("bold #ffff55")
    else:
        cell.stylize("bold #55ff55")
    return cell


def _price_cell(value: object) -> Text:
    cell = Text(_money(value))
    if value is not None and value != "":
        cell.stylize("#ffff55")
    return cell


def _score_cell(value: object) -> Text:
    if value in (None, 0, 0.0, ""):
        return Text("")
    number = float(value)
    shown = str(int(number)) if number == int(number) else str(number)
    cell = Text(shown)
    cell.stylize("#55ff55")
    return cell


def _out_label(days: object) -> str:
    if days is None or days == "":
        return "—"
    number = float(days)
    if number <= 0:
        return "OUT now"
    if number < 1:
        return "<1d"
    return f"out in {number:.0f}d"


def _out_style(days: object) -> str:
    if days is None or days == "":
        return "#aaddff"
    number = float(days)
    if number <= 0:
        return "bold #ff5555"
    if number <= 14:
        return "bold #ffff55"
    return "#55ff55"


def _out_cell(days: object) -> Text:
    if days is None or days == "":
        return Text("—", style="#aaddff")
    cell = Text(_out_label(days))
    cell.stylize(_out_style(days))
    return cell


def _sales_cell(value: object) -> Text:
    if value is None or value == "":
        return Text("—", style="#aaddff")
    cell = Text(f"{float(value):.1f}")
    cell.stylize("#ffff55")
    return cell
