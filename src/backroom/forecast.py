"""Sales and stock-out forecasts on the SQLite shop database.

Primary model is a shop-wide XGBoost regressor on SKU×day rows with a fixed
feature recipe (lags, rolling stats, calendar, inventory, light SKU id).
Seasonal naive stays on charts. Moving average / Croston cover SKUs that are
too short or intermittent for XGBoost.

Forecasts shown on the counter come from a trained model persisted in SQLite.
F7 walks the shop through readiness → schedule → train → charts.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from backroom.catalog import Item

# --- Hard-coded readiness thresholds (shown on first F7 visit) ---------------
MIN_CALENDAR_DAYS = 56
MIN_NONZERO_SALES_DAYS = 40
MIN_SKUS_WITH_HISTORY = 8
MIN_SALES_ROWS = 400
MIN_SKU_DAYS_FOR_XGB = 28
LOW_STOCK_DEFAULT = 5.0
HORIZON_DEFAULT = 14
TRAIN_ESTIMATE_MINUTES = 3

FEATURE_NAMES = (
    "sales_lag_1",
    "sales_lag_7",
    "sales_lag_14",
    "sales_mean_7",
    "sales_mean_28",
    "sales_sum_7",
    "sales_sum_28",
    "zero_day_rate_28",
    "dow",
    "month",
    "is_weekend",
    "on_hand",
    "days_of_cover_naive",
    "is_low",
    "sku_hash",
)

_META_NOTICE = "ml_notice_seen"
_META_READY_PING = "ml_ready_notified"
_META_MODEL = "ml_model_ready"
_META_TRAINED_AT = "ml_model_trained_at"

_timers: dict[str, threading.Timer] = {}
_timer_lock = threading.Lock()


@dataclass(frozen=True)
class SalesPoint:
    day: date
    units: float


@dataclass(frozen=True)
class SkuForecast:
    sku: str
    description: str
    on_hand: float | None
    history: list[SalesPoint]
    daily_demand: float
    method: str
    sales_forecast: list[SalesPoint]
    naive_forecast: list[SalesPoint]
    lower: list[float]
    upper: list[float]
    days_to_stockout: float | None
    stockout_date: date | None
    confidence: str
    sales_next_7: float = 0.0


@dataclass(frozen=True)
class Readiness:
    calendar_days: int
    nonzero_sales_days: int
    skus_with_history: int
    sales_rows: int
    ready: bool
    missing: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "calendar_days": self.calendar_days,
            "nonzero_sales_days": self.nonzero_sales_days,
            "skus_with_history": self.skus_with_history,
            "sales_rows": self.sales_rows,
            "ready": self.ready,
            "missing": list(self.missing),
            "thresholds": {
                "min_calendar_days": MIN_CALENDAR_DAYS,
                "min_nonzero_sales_days": MIN_NONZERO_SALES_DAYS,
                "min_skus_with_history": MIN_SKUS_WITH_HISTORY,
                "min_sales_rows": MIN_SALES_ROWS,
            },
        }


@dataclass(frozen=True)
class TrainJob:
    id: int
    status: str
    scheduled_for: str
    started_at: str | None
    finished_at: str | None
    message: str
    metrics: dict[str, object]


@dataclass(frozen=True)
class ForecastStatus:
    sku: str
    daily_demand: float
    method: str
    days_to_stockout: float | None
    stockout_date: str | None
    sales_next_7: float
    sales_next_14: float
    confidence: str


def ensure_sales_schema(conn: sqlite3.Connection) -> None:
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
        CREATE TABLE IF NOT EXISTS ml_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL,
            scheduled_for TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            message TEXT NOT NULL DEFAULT '',
            metrics TEXT NOT NULL DEFAULT '{}'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS forecast_cache (
            sku TEXT PRIMARY KEY,
            daily_demand REAL NOT NULL,
            method TEXT NOT NULL,
            days_to_stockout REAL,
            stockout_date TEXT,
            sales_next_7 REAL NOT NULL,
            sales_next_14 REAL NOT NULL,
            confidence TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS forecast_days (
            sku TEXT NOT NULL,
            day TEXT NOT NULL,
            units REAL NOT NULL,
            naive REAL NOT NULL,
            lower REAL,
            upper REAL,
            PRIMARY KEY (sku, day)
        )
        """
    )
    conn.commit()


def seed_demo_sales(path: Path, items: list[Item], *, days: int = 120, force: bool = False) -> int:
    """Write synthetic daily sales when the shop has none yet."""

    path = Path(path)
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        existing = conn.execute("SELECT COUNT(*) FROM sales_daily").fetchone()[0]
        if existing and not force:
            return 0
        if force:
            conn.execute("DELETE FROM sales_daily")
        today = date.today()
        rows: list[tuple[str, str, float]] = []
        for item in items:
            series = _synthetic_history(item, days=days, end=today)
            for point in series:
                rows.append((item.sku, point.day.isoformat(), point.units))
        conn.executemany(
            "INSERT OR REPLACE INTO sales_daily (sku, day, units) VALUES (?, ?, ?)",
            rows,
        )
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _set_meta(conn, "sales_history", "demo_synthetic" if rows else "empty")
        _set_meta(conn, "sales_seeded_at", stamp)
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def load_sales_history(path: Path, sku: str | None = None) -> dict[str, list[SalesPoint]]:
    path = Path(path)
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        if sku:
            rows = conn.execute(
                "SELECT sku, day, units FROM sales_daily WHERE sku = ? ORDER BY day",
                (sku,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT sku, day, units FROM sales_daily ORDER BY sku, day"
            ).fetchall()
    finally:
        conn.close()
    history: dict[str, list[SalesPoint]] = {}
    for code, day, units in rows:
        history.setdefault(str(code), []).append(SalesPoint(date.fromisoformat(str(day)), float(units)))
    return history


def assess_readiness(path: Path) -> Readiness:
    path = Path(path)
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        rows = conn.execute("SELECT sku, day, units FROM sales_daily").fetchall()
    finally:
        conn.close()
    if not rows:
        return Readiness(0, 0, 0, 0, False, _missing(0, 0, 0, 0))
    days = {str(day) for _, day, _ in rows}
    nonzero_days = {str(day) for _, day, units in rows if float(units) > 0}
    by_sku: dict[str, int] = {}
    for sku, _, _ in rows:
        by_sku[str(sku)] = by_sku.get(str(sku), 0) + 1
    skus_ok = sum(1 for count in by_sku.values() if count >= MIN_SKU_DAYS_FOR_XGB)
    calendar_days = len(days)
    if days:
        sorted_days = sorted(days)
        first = date.fromisoformat(sorted_days[0])
        last = date.fromisoformat(sorted_days[-1])
        calendar_days = max(calendar_days, (last - first).days + 1)
    sales_rows = len(rows)
    nonzero = len(nonzero_days)
    ready = (
        calendar_days >= MIN_CALENDAR_DAYS
        and nonzero >= MIN_NONZERO_SALES_DAYS
        and skus_ok >= MIN_SKUS_WITH_HISTORY
        and sales_rows >= MIN_SALES_ROWS
    )
    return Readiness(
        calendar_days=calendar_days,
        nonzero_sales_days=nonzero,
        skus_with_history=skus_ok,
        sales_rows=sales_rows,
        ready=ready,
        missing=_missing(calendar_days, nonzero, skus_ok, sales_rows),
    )


def notice_seen(path: Path) -> bool:
    return _get_meta(path, _META_NOTICE) == "1"


def mark_notice_seen(path: Path) -> None:
    _put_meta(path, _META_NOTICE, "1")


def ready_notified(path: Path) -> bool:
    return _get_meta(path, _META_READY_PING) == "1"


def mark_ready_notified(path: Path) -> None:
    _put_meta(path, _META_READY_PING, "1")


def model_ready(path: Path) -> bool:
    return _get_meta(path, _META_MODEL) == "1"


def model_trained_at(path: Path) -> str | None:
    value = _get_meta(path, _META_TRAINED_AT)
    return value or None


def readiness_notice_text(readiness: Readiness) -> str:
    return (
        "Before Backroom can train its first XGBoost demand model, the shop needs:\n"
        f"  · at least {MIN_CALENDAR_DAYS} calendar days of sales history\n"
        f"  · at least {MIN_NONZERO_SALES_DAYS} days with any non-zero sales\n"
        f"  · at least {MIN_SKUS_WITH_HISTORY} SKUs with {MIN_SKU_DAYS_FOR_XGB}+ days each\n"
        f"  · at least {MIN_SALES_ROWS} SKU×day sales rows total\n\n"
        "Current shop:\n"
        f"  · calendar days: {readiness.calendar_days} / {MIN_CALENDAR_DAYS}\n"
        f"  · non-zero sales days: {readiness.nonzero_sales_days} / {MIN_NONZERO_SALES_DAYS}\n"
        f"  · SKUs with history: {readiness.skus_with_history} / {MIN_SKUS_WITH_HISTORY}\n"
        f"  · sales rows: {readiness.sales_rows} / {MIN_SALES_ROWS}\n"
    )


def schedule_training(path: Path, when: datetime, *, message: str = "") -> TrainJob:
    path = Path(path)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    stamp = when.astimezone(timezone.utc).isoformat(timespec="seconds")
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        cur = conn.execute(
            """
            INSERT INTO ml_jobs (status, scheduled_for, message, metrics)
            VALUES ('scheduled', ?, ?, '{}')
            """,
            (stamp, message or "Scheduled after-hours train"),
        )
        job_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    _arm_timer(path, job_id, when)
    return get_job(path, job_id)


def latest_job(path: Path) -> TrainJob | None:
    path = Path(path)
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        row = conn.execute(
            """
            SELECT id, status, scheduled_for, started_at, finished_at, message, metrics
            FROM ml_jobs ORDER BY id DESC LIMIT 1
            """
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return _job_from_row(row)


def get_job(path: Path, job_id: int) -> TrainJob:
    path = Path(path)
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        row = conn.execute(
            """
            SELECT id, status, scheduled_for, started_at, finished_at, message, metrics
            FROM ml_jobs WHERE id = ?
            """,
            (job_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise KeyError(f"ml job {job_id} not found")
    return _job_from_row(row)


def run_due_jobs(path: Path, *, now: datetime | None = None) -> list[TrainJob]:
    """Run any scheduled jobs whose start time has passed. Used by tests and CLI."""

    path = Path(path)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        rows = conn.execute(
            "SELECT id, scheduled_for FROM ml_jobs WHERE status = 'scheduled'"
        ).fetchall()
    finally:
        conn.close()
    done: list[TrainJob] = []
    for job_id, scheduled_for in rows:
        when = datetime.fromisoformat(str(scheduled_for))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when <= now:
            done.append(run_training_job(path, int(job_id)))
    return done


def run_training_job(path: Path, job_id: int | None = None) -> TrainJob:
    """Mark a job running, train + persist forecasts, mark done/failed."""

    path = Path(path)
    if job_id is None:
        job = latest_job(path)
        if job is None or job.status not in {"scheduled", "failed"}:
            job = schedule_training(path, datetime.now(timezone.utc), message="Immediate train")
            job_id = job.id
        else:
            job_id = job.id
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _update_job(path, job_id, status="running", started_at=started, message="Training XGBoost…")
    try:
        from backroom.shopdb import load_shop

        catalog = load_shop(path)
        metrics = train_and_publish(path, catalog.items, low_stock_at=catalog.config.low_stock_at)
        finished = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _update_job(
            path,
            job_id,
            status="done",
            finished_at=finished,
            message="Training finished",
            metrics=metrics,
        )
        _put_meta(path, _META_MODEL, "1")
        _put_meta(path, _META_TRAINED_AT, finished)
    except Exception as exc:  # noqa: BLE001 - persist failure for the UI
        finished = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _update_job(
            path,
            job_id,
            status="failed",
            finished_at=finished,
            message=str(exc),
            metrics={"error": str(exc)},
        )
    return get_job(path, job_id)


def train_and_publish(
    path: Path,
    items: list[Item],
    *,
    horizon: int = HORIZON_DEFAULT,
    low_stock_at: float = LOW_STOCK_DEFAULT,
) -> dict[str, object]:
    """Train shop model, write forecast_cache + forecast_days, return metrics."""

    path = Path(path)
    history = load_sales_history(path)
    model, train_rows, holdout_mae = _fit_shop_model(items, history, low_stock_at=low_stock_at)
    forecasts: list[SkuForecast] = []
    for item in items:
        if not item.sku:
            continue
        series = history.get(item.sku, [])
        forecasts.append(
            _forecast_with_model(
                item,
                series,
                model=model,
                horizon=horizon,
                low_stock_at=low_stock_at,
            )
        )
    _persist_forecasts(path, forecasts)
    methods = {}
    for row in forecasts:
        methods[row.method] = methods.get(row.method, 0) + 1
    return {
        "train_rows": train_rows,
        "holdout_mae": round(holdout_mae, 4) if holdout_mae is not None else None,
        "skus": len(forecasts),
        "methods": methods,
        "horizon": horizon,
    }


def load_forecast_status(path: Path) -> dict[str, ForecastStatus]:
    path = Path(path)
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        rows = conn.execute(
            """
            SELECT sku, daily_demand, method, days_to_stockout, stockout_date,
                   sales_next_7, sales_next_14, confidence
            FROM forecast_cache
            """
        ).fetchall()
    finally:
        conn.close()
    out: dict[str, ForecastStatus] = {}
    for row in rows:
        out[str(row[0])] = ForecastStatus(
            sku=str(row[0]),
            daily_demand=float(row[1]),
            method=str(row[2]),
            days_to_stockout=None if row[3] is None else float(row[3]),
            stockout_date=None if row[4] is None else str(row[4]),
            sales_next_7=float(row[5]),
            sales_next_14=float(row[6]),
            confidence=str(row[7]),
        )
    return out


def load_cached_forecasts(path: Path, items: list[Item], *, horizon: int = HORIZON_DEFAULT) -> list[SkuForecast]:
    """Rebuild SkuForecast list from cache + sales history for the ML screen."""

    path = Path(path)
    history = load_sales_history(path)
    status = load_forecast_status(path)
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        day_rows = conn.execute(
            "SELECT sku, day, units, naive, lower, upper FROM forecast_days ORDER BY sku, day"
        ).fetchall()
    finally:
        conn.close()
    by_sku: dict[str, list[tuple]] = {}
    for sku, day, units, naive, lower, upper in day_rows:
        by_sku.setdefault(str(sku), []).append((day, units, naive, lower, upper))

    results: list[SkuForecast] = []
    for item in items:
        if not item.sku:
            continue
        series = history.get(item.sku, [])
        cached = status.get(item.sku)
        points = by_sku.get(item.sku, [])
        if cached and points:
            sales = [
                SalesPoint(date.fromisoformat(str(day)), float(units))
                for day, units, _, _, _ in points[:horizon]
            ]
            naive = [
                SalesPoint(date.fromisoformat(str(day)), float(naive_u))
                for day, _, naive_u, _, _ in points[:horizon]
            ]
            lower = [float(lo) if lo is not None else 0.0 for _, _, _, lo, _ in points[:horizon]]
            upper = [float(up) if up is not None else 0.0 for _, _, _, _, up in points[:horizon]]
            stockout = date.fromisoformat(cached.stockout_date) if cached.stockout_date else None
            results.append(
                SkuForecast(
                    sku=item.sku,
                    description=item.description,
                    on_hand=None if item.qty is None else float(item.qty),
                    history=series,
                    daily_demand=cached.daily_demand,
                    method=cached.method,
                    sales_forecast=sales,
                    naive_forecast=naive,
                    lower=lower,
                    upper=upper,
                    days_to_stockout=cached.days_to_stockout,
                    stockout_date=stockout,
                    confidence=cached.confidence,
                    sales_next_7=cached.sales_next_7,
                )
            )
        else:
            results.append(forecast_sku(item, series, horizon=horizon, method="auto"))
    results.sort(
        key=lambda row: (
            math.inf if row.days_to_stockout is None else row.days_to_stockout,
            row.sku,
        )
    )
    return results


def forecast_shop(
    path: Path,
    items: list[Item],
    *,
    horizon: int = HORIZON_DEFAULT,
    method: str = "auto",
) -> list[SkuForecast]:
    if method == "auto" and model_ready(path):
        return load_cached_forecasts(path, items, horizon=horizon)
    history = load_sales_history(path)
    results = [
        forecast_sku(item, history.get(item.sku, []), horizon=horizon, method=method)
        for item in items
        if item.sku
    ]
    results.sort(
        key=lambda row: (
            math.inf if row.days_to_stockout is None else row.days_to_stockout,
            row.sku,
        )
    )
    return results


def forecast_sku(
    item: Item,
    history: list[SalesPoint],
    *,
    horizon: int = HORIZON_DEFAULT,
    method: str = "auto",
    low_stock_at: float = LOW_STOCK_DEFAULT,
    model: object | None = None,
) -> SkuForecast:
    return _forecast_with_model(
        item,
        history,
        model=model,
        horizon=horizon,
        method=method,
        low_stock_at=low_stock_at,
    )


def sparkline(values: list[float], width: int = 42) -> str:
    if not values:
        return ""
    blocks = " ▁▂▃▄▅▆▇█"
    peak = max(values) or 1.0
    if width < 1:
        width = 1
    if len(values) > width:
        step = len(values) / width
        sampled = [values[int(index * step)] for index in range(width)]
    else:
        sampled = values
    return "".join(blocks[min(8, int(round((value / peak) * 8)))] for value in sampled)


def bar_chart(
    points: list[SalesPoint],
    *,
    naive: list[SalesPoint] | None = None,
    width: int = 36,
    height: int = 6,
) -> list[str]:
    if not points:
        return ["(no forecast)"]
    values = [point.units for point in points]
    naive_vals = [point.units for point in (naive or [])]
    peak = max(values + naive_vals) or 1.0
    rows: list[str] = []
    for level in range(height, 0, -1):
        threshold = peak * level / height
        cells = []
        for index, value in enumerate(values):
            mark = " "
            if value >= threshold:
                mark = "█"
            elif naive_vals and index < len(naive_vals) and naive_vals[index] >= threshold:
                mark = "░"
            cells.append(mark)
        rows.append("".join(cells)[:width].ljust(min(width, len(values))))
    axis = "".join("┬" if index % 7 == 0 else "─" for index in range(len(values)))
    rows.append(axis[:width])
    rows.append("█ XGBoost / forecast   ░ seasonal naive")
    return rows


# --- internals ----------------------------------------------------------------


def _missing(calendar_days: int, nonzero: int, skus_ok: int, sales_rows: int) -> list[str]:
    gaps: list[str] = []
    if calendar_days < MIN_CALENDAR_DAYS:
        gaps.append(f"calendar days {calendar_days}/{MIN_CALENDAR_DAYS}")
    if nonzero < MIN_NONZERO_SALES_DAYS:
        gaps.append(f"non-zero sales days {nonzero}/{MIN_NONZERO_SALES_DAYS}")
    if skus_ok < MIN_SKUS_WITH_HISTORY:
        gaps.append(f"SKUs with history {skus_ok}/{MIN_SKUS_WITH_HISTORY}")
    if sales_rows < MIN_SALES_ROWS:
        gaps.append(f"sales rows {sales_rows}/{MIN_SALES_ROWS}")
    return gaps


def _forecast_with_model(
    item: Item,
    history: list[SalesPoint],
    *,
    model: object | None,
    horizon: int,
    method: str = "auto",
    low_stock_at: float,
) -> SkuForecast:
    units = [point.units for point in history]
    zero_share = (sum(1 for value in units if value <= 0) / len(units)) if units else 1.0
    today = date.today()
    on_hand = None if item.qty is None else float(item.qty)

    chosen = method
    if method == "auto":
        if not units:
            chosen = "none"
        elif len(units) < MIN_SKU_DAYS_FOR_XGB:
            chosen = "croston_sba" if zero_share >= 0.35 else "moving_average"
        elif model is not None:
            chosen = "xgboost"
        else:
            chosen = "xgboost"

    if chosen == "xgboost":
        predictions, demand, used = _xgb_predict(
            item,
            history,
            model=model,
            horizon=horizon,
            low_stock_at=low_stock_at,
        )
    elif chosen in {"croston", "croston_sba"}:
        demand, used = _croston(units, sba=chosen == "croston_sba")
        predictions = [max(0.0, demand)] * horizon
    elif chosen == "seasonal_naive":
        demand = _seasonal_naive_level(history)
        used = "seasonal_naive" if history else "none"
        predictions = [
            max(0.0, _seasonal_naive_for_day(history, today + timedelta(days=offset)))
            for offset in range(1, horizon + 1)
        ]
    elif chosen == "none":
        demand = 0.0
        used = "none"
        predictions = [0.0] * horizon
    else:
        demand = _moving_average(units)
        used = "moving_average" if units else "none"
        predictions = [max(0.0, demand)] * horizon

    sales: list[SalesPoint] = []
    naive: list[SalesPoint] = []
    lower: list[float] = []
    upper: list[float] = []
    residual = _residual_scale(units, demand)
    for offset in range(1, horizon + 1):
        day = today + timedelta(days=offset)
        predicted = max(0.0, float(predictions[offset - 1]))
        baseline = max(0.0, _seasonal_naive_for_day(history, day) if history else 0.0)
        band = residual * (1.0 + 0.05 * offset)
        sales.append(SalesPoint(day, round(predicted, 3)))
        naive.append(SalesPoint(day, round(baseline, 3)))
        lower.append(round(max(0.0, predicted - band), 3))
        upper.append(round(predicted + band, 3))

    days_to = None
    stockout = None
    if on_hand is not None and demand > 1e-9:
        days_to = round(on_hand / demand, 2)
        stockout = today + timedelta(days=max(0, int(math.floor(days_to))))
    elif on_hand is not None and on_hand <= 0:
        days_to = 0.0
        stockout = today

    sales_next_7 = round(sum(point.units for point in sales[:7]), 3)
    return SkuForecast(
        sku=item.sku,
        description=item.description,
        on_hand=on_hand,
        history=history,
        daily_demand=round(demand, 4),
        method=used,
        sales_forecast=sales,
        naive_forecast=naive,
        lower=lower,
        upper=upper,
        days_to_stockout=days_to,
        stockout_date=stockout,
        confidence=_confidence(history, demand, zero_share, used),
        sales_next_7=sales_next_7,
    )


def _fit_shop_model(
    items: list[Item],
    history: dict[str, list[SalesPoint]],
    *,
    low_stock_at: float,
) -> tuple[object | None, int, float | None]:
    matrix_rows: list[list[float]] = []
    targets: list[float] = []
    by_sku = {item.sku: item for item in items if item.sku}
    for sku, series in history.items():
        item = by_sku.get(sku) or Item(
            index=0,
            sku=sku,
            description=sku,
            qty=None,
            price=None,
            cost=None,
            bin="",
            vendor="",
            recno=0,
            source="",
            raw={},
        )
        units = [point.units for point in series]
        for index in range(28, len(series)):
            features = _feature_row(
                units[:index],
                series[index].day,
                item=item,
                low_stock_at=low_stock_at,
            )
            if features is None:
                continue
            matrix_rows.append(features)
            targets.append(units[index])
    # Shop-wide fits need more rows; a single SKU series can train with fewer.
    min_rows = 14 if len(history) <= 1 else 40
    if len(matrix_rows) < min_rows:
        return None, len(matrix_rows), None
    matrix = np.asarray(matrix_rows, dtype=np.float64)
    y = np.asarray(targets, dtype=np.float64)
    split = max(1, int(len(matrix) * 0.85))
    x_train, x_test = matrix[:split], matrix[split:]
    y_train, y_test = y[:split], y[split:]
    try:
        import xgboost as xgb
    except ImportError:
        return None, len(matrix_rows), None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = xgb.XGBRegressor(
                n_estimators=60,
                max_depth=4,
                learning_rate=0.08,
                subsample=0.9,
                colsample_bytree=0.9,
                reg_lambda=1.0,
                objective="reg:squarederror",
                n_jobs=1,
                verbosity=0,
            )
            model.fit(x_train, y_train)
        mae = None
        if len(x_test):
            pred = model.predict(x_test)
            mae = float(np.mean(np.abs(pred - y_test)))
        return model, len(matrix_rows), mae
    except Exception:
        return None, len(matrix_rows), None


def _xgb_predict(
    item: Item,
    history: list[SalesPoint],
    *,
    model: object | None,
    horizon: int,
    low_stock_at: float,
) -> tuple[list[float], float, str]:
    units = [point.units for point in history]
    fallback_method = "croston_sba" if units and (sum(1 for u in units if u <= 0) / len(units)) >= 0.35 else "moving_average"
    if fallback_method == "croston_sba":
        fallback, _ = _croston(units, sba=True)
    else:
        fallback = _moving_average(units)

    if len(history) < MIN_SKU_DAYS_FOR_XGB:
        return [max(0.0, fallback)] * horizon, fallback, fallback_method

    local_model = model
    if local_model is None:
        local_model, _, _ = _fit_shop_model(
            [item],
            {item.sku: history},
            low_stock_at=low_stock_at,
        )
    if local_model is None:
        return [max(0.0, fallback)] * horizon, fallback, fallback_method

    series_days = [point.day for point in history]
    series_units = list(units)
    on_hand = float(item.qty) if item.qty is not None else 0.0
    predictions: list[float] = []
    for _ in range(horizon):
        next_day = series_days[-1] + timedelta(days=1)
        features = _feature_row(
            series_units,
            next_day,
            item=item,
            on_hand_override=max(0.0, on_hand),
            low_stock_at=low_stock_at,
        )
        if features is None:
            predicted = fallback
        else:
            try:
                predicted = float(local_model.predict(np.asarray([features], dtype=np.float64))[0])
            except Exception:
                predicted = fallback
        predicted = max(0.0, predicted)
        predictions.append(predicted)
        series_days.append(next_day)
        series_units.append(predicted)
        on_hand = max(0.0, on_hand - predicted)
    demand = float(np.mean(predictions)) if predictions else fallback
    return predictions, max(0.0, demand), "xgboost"


def _feature_row(
    units_before: list[float],
    day: date,
    *,
    item: Item,
    on_hand_override: float | None = None,
    low_stock_at: float,
) -> list[float] | None:
    if len(units_before) < 28:
        return None
    lag1 = float(units_before[-1])
    lag7 = float(units_before[-7])
    lag14 = float(units_before[-14])
    window7 = units_before[-7:]
    window28 = units_before[-28:]
    mean7 = float(np.mean(window7))
    mean28 = float(np.mean(window28))
    sum7 = float(np.sum(window7))
    sum28 = float(np.sum(window28))
    zero_rate = float(sum(1 for value in window28 if value <= 0) / 28.0)
    on_hand = on_hand_override if on_hand_override is not None else (float(item.qty) if item.qty is not None else 0.0)
    naive_demand = mean7 if mean7 > 1e-9 else mean28
    cover = on_hand / naive_demand if naive_demand > 1e-9 else 999.0
    is_low = 1.0 if on_hand <= low_stock_at else 0.0
    sku_hash = float((sum(ord(ch) for ch in item.sku) % 997) / 997.0)
    return [
        lag1,
        lag7,
        lag14,
        mean7,
        mean28,
        sum7,
        sum28,
        zero_rate,
        float(day.weekday()),
        float(day.month),
        1.0 if day.weekday() >= 5 else 0.0,
        float(on_hand),
        float(min(cover, 999.0)),
        is_low,
        sku_hash,
    ]


def _persist_forecasts(path: Path, forecasts: list[SkuForecast]) -> None:
    path = Path(path)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        conn.execute("DELETE FROM forecast_cache")
        conn.execute("DELETE FROM forecast_days")
        cache_rows = []
        day_rows = []
        for row in forecasts:
            cache_rows.append(
                (
                    row.sku,
                    row.daily_demand,
                    row.method,
                    row.days_to_stockout,
                    row.stockout_date.isoformat() if row.stockout_date else None,
                    row.sales_next_7,
                    round(sum(point.units for point in row.sales_forecast), 3),
                    row.confidence,
                    stamp,
                )
            )
            for index, point in enumerate(row.sales_forecast):
                naive = row.naive_forecast[index].units if index < len(row.naive_forecast) else 0.0
                lower = row.lower[index] if index < len(row.lower) else None
                upper = row.upper[index] if index < len(row.upper) else None
                day_rows.append((row.sku, point.day.isoformat(), point.units, naive, lower, upper))
        conn.executemany(
            """
            INSERT INTO forecast_cache (
                sku, daily_demand, method, days_to_stockout, stockout_date,
                sales_next_7, sales_next_14, confidence, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            cache_rows,
        )
        conn.executemany(
            "INSERT INTO forecast_days (sku, day, units, naive, lower, upper) VALUES (?, ?, ?, ?, ?, ?)",
            day_rows,
        )
        conn.commit()
    finally:
        conn.close()


def _arm_timer(path: Path, job_id: int, when: datetime) -> None:
    key = str(path.resolve())
    delay = (when - datetime.now(timezone.utc)).total_seconds()
    if delay < 0:
        delay = 0

    def _fire() -> None:
        try:
            run_training_job(path, job_id)
        finally:
            with _timer_lock:
                _timers.pop(key, None)

    with _timer_lock:
        old = _timers.pop(key, None)
        if old is not None:
            old.cancel()
        timer = threading.Timer(delay, _fire)
        timer.daemon = True
        _timers[key] = timer
        timer.start()


def _job_from_row(row: tuple) -> TrainJob:
    metrics_raw = row[6] or "{}"
    try:
        metrics = json.loads(metrics_raw)
    except json.JSONDecodeError:
        metrics = {}
    if not isinstance(metrics, dict):
        metrics = {}
    return TrainJob(
        id=int(row[0]),
        status=str(row[1]),
        scheduled_for=str(row[2]),
        started_at=None if row[3] is None else str(row[3]),
        finished_at=None if row[4] is None else str(row[4]),
        message=str(row[5] or ""),
        metrics=metrics,
    )


def _update_job(
    path: Path,
    job_id: int,
    *,
    status: str,
    started_at: str | None = None,
    finished_at: str | None = None,
    message: str | None = None,
    metrics: dict[str, object] | None = None,
) -> None:
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        row = conn.execute(
            "SELECT started_at, finished_at, message, metrics FROM ml_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if not row:
            raise KeyError(job_id)
        conn.execute(
            """
            UPDATE ml_jobs
            SET status = ?,
                started_at = ?,
                finished_at = ?,
                message = ?,
                metrics = ?
            WHERE id = ?
            """,
            (
                status,
                started_at if started_at is not None else row[0],
                finished_at if finished_at is not None else row[1],
                message if message is not None else row[2],
                json.dumps(metrics) if metrics is not None else row[3],
                job_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _get_meta(path: Path, key: str) -> str | None:
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])
    finally:
        conn.close()


def _put_meta(path: Path, key: str, value: str) -> None:
    conn = sqlite3.connect(path)
    try:
        ensure_sales_schema(conn)
        _set_meta(conn, key, value)
        conn.commit()
    finally:
        conn.close()


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _moving_average(units: list[float], window: int = 7) -> float:
    if not units:
        return 0.0
    span = min(window, len(units))
    return float(np.mean(units[-span:]))


def _croston(units: list[float], *, sba: bool) -> tuple[float, str]:
    alpha = 0.1
    demand = None
    interval = None
    since_demand = 0
    saw = False
    for value in units:
        if value <= 0:
            since_demand += 1
            continue
        if not saw:
            demand = float(value)
            interval = float(max(1, since_demand + 1))
            saw = True
        else:
            assert demand is not None and interval is not None
            demand = demand + alpha * (float(value) - demand)
            interval = interval + alpha * (float(since_demand + 1) - interval)
        since_demand = 0
    label = "croston_sba" if sba else "croston"
    if not saw or demand is None or interval is None or interval <= 0:
        return 0.0, label
    rate = demand / interval
    if sba:
        rate *= 1.0 - alpha / 2.0
    return max(0.0, float(rate)), label


def _seasonal_naive_level(history: list[SalesPoint]) -> float:
    if not history:
        return 0.0
    by_weekday: dict[int, list[float]] = {index: [] for index in range(7)}
    for point in history:
        by_weekday[point.day.weekday()].append(point.units)
    means = [float(np.mean(values)) for values in by_weekday.values() if values]
    return float(np.mean(means)) if means else float(np.mean([point.units for point in history]))


def _seasonal_naive_for_day(history: list[SalesPoint], day: date) -> float:
    if not history:
        return 0.0
    same = [point.units for point in history if point.day.weekday() == day.weekday()]
    if same:
        return float(np.mean(same))
    return float(np.mean([point.units for point in history]))


def _residual_scale(units: list[float], demand: float) -> float:
    if len(units) < 3:
        return max(0.15, demand * 0.35)
    return max(0.05, float(np.std(units)))


def _confidence(history: list[SalesPoint], demand: float, zero_share: float, method: str) -> str:
    if len(history) < 7 or demand <= 0:
        return "low"
    if method == "xgboost" and len(history) >= 60 and zero_share < 0.7:
        return "high"
    if method == "xgboost" and len(history) >= MIN_SKU_DAYS_FOR_XGB:
        return "medium"
    if len(history) >= 45 and zero_share < 0.7:
        return "high"
    if len(history) >= 21:
        return "medium"
    return "low"


def _synthetic_history(item: Item, *, days: int, end: date) -> list[SalesPoint]:
    price = float(item.price or 5.0)
    on_hand = float(item.qty if item.qty is not None else 10.0)
    base = max(0.05, min(8.0, (12.0 / max(price, 0.25)) * (0.35 + min(on_hand, 80) / 120.0)))
    seed = sum(ord(ch) for ch in item.sku) % 997
    rng = np.random.default_rng(seed)
    points: list[SalesPoint] = []
    for age in range(days, 0, -1):
        day = end - timedelta(days=age)
        weekday = day.weekday()
        season = 1.25 if weekday in {4, 5} else 0.75 if weekday == 6 else 1.0
        noise = float(rng.normal(0.0, 0.18))
        trend = 1.0 + 0.05 * math.sin(age / 11.0)
        units = max(0.0, base * season * trend * (1.0 + noise))
        if base < 0.35 and float(rng.random()) < 0.45:
            units = 0.0
        points.append(SalesPoint(day, round(units, 3)))
    return points
