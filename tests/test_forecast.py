from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from backroom.catalog import Item
from backroom.demo import write_demo
from backroom.embed import HashEmbedder
from backroom.forecast import (
    MIN_CALENDAR_DAYS,
    MIN_NONZERO_SALES_DAYS,
    MIN_SALES_ROWS,
    MIN_SKUS_WITH_HISTORY,
    SalesPoint,
    assess_readiness,
    bar_chart,
    forecast_shop,
    forecast_sku,
    latest_job,
    load_forecast_status,
    load_sales_history,
    mark_notice_seen,
    model_ready,
    notice_seen,
    readiness_notice_text,
    run_due_jobs,
    run_training_job,
    schedule_training,
    seed_demo_sales,
    sparkline,
)
from backroom.service import Counter
from backroom.shopdb import import_folder


def _item(sku: str, qty: float, price: float = 1.0) -> Item:
    return Item(
        index=0,
        sku=sku,
        description=f"{sku} widget",
        qty=qty,
        price=price,
        cost=price / 2,
        bin="A01",
        vendor="TEST",
        recno=1,
        source="TEST.DBF",
        raw={},
    )


def _dense_history(days: int = 60, level: float = 2.0) -> list[SalesPoint]:
    today = date.today()
    history = []
    for offset in range(days, 0, -1):
        day = today - timedelta(days=offset)
        bump = 0.4 if day.weekday() in {4, 5} else 0.0
        history.append(SalesPoint(day, level + bump))
    return history


def test_moving_average_and_stockout():
    today = date.today()
    history = [SalesPoint(today - timedelta(days=offset), 2.0) for offset in range(14, 0, -1)]
    result = forecast_sku(_item("FAST", 10), history, horizon=7, method="moving_average")
    assert result.method == "moving_average"
    assert abs(result.daily_demand - 2.0) < 1e-6
    assert result.days_to_stockout == 5.0
    assert result.stockout_date == today + timedelta(days=5)
    assert len(result.sales_forecast) == 7
    assert len(result.naive_forecast) == 7


def test_xgboost_forecast_on_dense_history():
    history = _dense_history(60, level=2.0)
    result = forecast_sku(_item("XGB", 20), history, horizon=14, method="xgboost")
    assert result.method == "xgboost"
    assert result.daily_demand > 0
    assert len(result.sales_forecast) == 14
    assert all(point.units >= 0 for point in result.sales_forecast)
    assert result.days_to_stockout is not None


def test_auto_prefers_xgboost_when_history_is_long():
    long_history = _dense_history(50, level=1.5)
    short_history = _dense_history(10, level=1.5)
    assert forecast_sku(_item("LONG", 10), long_history, method="auto").method == "xgboost"
    assert forecast_sku(_item("SHORT", 10), short_history, method="auto").method in {
        "moving_average",
        "croston_sba",
    }


def test_tiny_history_falls_back_without_crash():
    today = date.today()
    tiny = [SalesPoint(today - timedelta(days=offset), 1.0) for offset in range(5, 0, -1)]
    result = forecast_sku(_item("TINY", 4), tiny, horizon=7, method="xgboost")
    assert result.method in {"moving_average", "croston_sba"}
    assert result.daily_demand > 0
    empty = forecast_sku(_item("EMPTY", 0), [], horizon=5, method="auto")
    assert empty.method == "none"
    assert empty.days_to_stockout == 0.0


def test_naive_baseline_present_on_chart():
    history = _dense_history(40, level=3.0)
    result = forecast_sku(_item("CHART", 15), history, horizon=14, method="auto")
    lines = "\n".join(bar_chart(result.sales_forecast, naive=result.naive_forecast))
    assert "forecast" in lines.lower() or "XGBoost" in lines
    assert "naive" in lines.lower()
    assert sparkline([0, 1, 2, 3])


def test_readiness_thresholds_and_notice(tmp_path: Path):
    write_demo(tmp_path)
    database = import_folder(tmp_path)
    readiness = assess_readiness(database)
    assert readiness.ready
    assert readiness.calendar_days >= MIN_CALENDAR_DAYS
    assert readiness.nonzero_sales_days >= MIN_NONZERO_SALES_DAYS
    assert readiness.skus_with_history >= MIN_SKUS_WITH_HISTORY
    assert readiness.sales_rows >= MIN_SALES_ROWS
    text = readiness_notice_text(readiness)
    assert str(MIN_CALENDAR_DAYS) in text
    assert str(MIN_SALES_ROWS) in text
    assert not notice_seen(database)
    mark_notice_seen(database)
    assert notice_seen(database)


def test_schedule_then_train_unlocks_forecasts(tmp_path: Path):
    write_demo(tmp_path)
    database = import_folder(tmp_path)
    assert not model_ready(database)
    when = datetime.now(timezone.utc) + timedelta(hours=2)
    job = schedule_training(database, when, message="nightly")
    assert job.status == "scheduled"
    assert latest_job(database).id == job.id
    # time-travel: due runner with a future "now" past the schedule
    finished = run_due_jobs(database, now=when + timedelta(minutes=1))
    assert len(finished) == 1
    assert finished[0].status == "done"
    assert model_ready(database)
    status = load_forecast_status(database)
    assert len(status) >= 40
    sample = next(iter(status.values()))
    assert sample.sales_next_7 >= 0
    assert sample.method in {"xgboost", "moving_average", "croston_sba", "none"}


def test_train_now_and_counter_forecast_badges(tmp_path: Path):
    write_demo(tmp_path)
    database = import_folder(tmp_path)
    job = run_training_job(database)
    assert job.status == "done"
    assert model_ready(database)
    counter = Counter.open_sqlite(database, embedder=HashEmbedder())
    try:
        assert counter.status().get("forecast_ready") is True
        body = counter.command("")
        hits = body["hits"]
        assert hits
        assert body.get("forecast_ready") is True
        with_forecast = [hit for hit in hits if hit.get("forecast_sales_7") is not None]
        assert with_forecast
        assert "forecast_out_days" in with_forecast[0]
    finally:
        counter.close()


def test_import_seeds_sales_and_forecasts_shop(tmp_path: Path):
    write_demo(tmp_path)
    database = import_folder(tmp_path)
    history = load_sales_history(database)
    assert len(history) >= 40
    assert all(len(points) >= 60 for points in history.values())
    assert seed_demo_sales(database, [_item("X", 1)], force=False) == 0
    counter = Counter.open_sqlite(database, embedder=HashEmbedder())
    try:
        rows = forecast_shop(database, counter.catalog.items, horizon=14, method="xgboost")
    finally:
        counter.close()
    assert len(rows) == 40
    assert any(row.method == "xgboost" for row in rows)
