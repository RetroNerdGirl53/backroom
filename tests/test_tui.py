import asyncio
from pathlib import Path

from backroom.demo import write_demo
from backroom.embed import HashEmbedder
from backroom.forecast import mark_notice_seen, model_ready, run_training_job
from backroom.service import Counter
from backroom.shopdb import import_folder
from backroom.tui import BackroomApp


def test_textual_counter_live_search_and_colors(tmp_path: Path):
    write_demo(tmp_path)
    database = import_folder(tmp_path)
    mark_notice_seen(database)
    job = run_training_job(database)
    assert job.status == "done"
    assert model_ready(database)
    counter = Counter.open_sqlite(database, embedder=HashEmbedder())
    app = BackroomApp(counter)

    async def smoke() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            banner = str(app.query_one("#banner").render())
            assert "Main Street Hardware" in banner
            meta = str(app.query_one("#meta").render())
            assert "SQLite" in meta or "sqlite" in meta.lower() or "HARDWARE" in meta or "ML" in meta
            status = str(app.query_one("#statusbar").render())
            assert "DBF" in status or "HARDWARE" in status
            keys = str(app.query_one("#keys").render())
            assert "F1" in keys and "F4" in keys and "F7" in keys and "/" in keys
            assert app.query_one("#grid").row_count == 40

            await pilot.click("#cmd")
            await pilot.press(*list("lag skrew"))
            await pilot.pause(0.35)
            message = str(app.query_one("#message").render())
            assert "match" in message.lower() or "LAG" in message
            assert app.query_one("#grid").row_count >= 2
            detail = str(app.query_one("#detail").render())
            assert "LAG" in detail or "screw" in detail.lower()
            assert "Forecast" in detail or "out" in detail.lower() or "Sales" in detail

            await pilot.press("f3")
            await pilot.pause()
            low_message = str(app.query_one("#message").render())
            assert "low" in low_message.lower()
            assert app.query_one("#grid").row_count >= 1

            app.action_forecast()
            await pilot.pause()
            forecast = app.screen
            assert forecast.query_one("#fc-grid").row_count >= 1
            chart = str(forecast.query_one("#fc-chart").render())
            assert (
                "History" in chart
                or "forecast" in chart.lower()
                or "naive" in chart.lower()
                or "Stock-out" in chart
                or "Model" in chart
                or "XGBoost" in chart
            )
            await pilot.press("escape")
            await pilot.pause()

            await pilot.press("escape")
            await pilot.pause()
            assert app.query_one("#grid").row_count == 40

    try:
        asyncio.run(smoke())
    finally:
        counter.close()


def test_forecast_first_visit_shows_thresholds(tmp_path: Path):
    write_demo(tmp_path)
    database = import_folder(tmp_path)
    counter = Counter.open_sqlite(database, embedder=HashEmbedder())
    app = BackroomApp(counter)

    async def smoke() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_forecast()
            await pilot.pause()
            body = str(app.screen.query_one("#fc-body").render())
            assert "56" in body or "calendar" in body.lower() or "First-time" in body
            await pilot.press("escape")
            await pilot.pause()

    try:
        asyncio.run(smoke())
    finally:
        counter.close()
