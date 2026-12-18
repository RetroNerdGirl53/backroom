"""Backroom command line."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backroom import __version__
from backroom.catalog import CatalogError
from backroom.client import serve_proxy
from backroom.demo import write_demo
from backroom.machine import Machine, MachineError, config_path, lan_url, prepare_machine
from backroom.scale import run_scale
from backroom.service import Counter
from backroom.shopdb import ShopDbError, import_folder, shop_db_path
from backroom.web import serve


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["open"]
    parser = argparse.ArgumentParser(
        prog="backroom",
        description="Import a FoxPro, Clipper, or dBase shop into SQLite and open the counter.",
    )
    parser.add_argument("--version", action="version", version=f"backroom {__version__}")
    commands = parser.add_subparsers(dest="cmd", required=True)

    open_cmd = commands.add_parser("open", help="Open the terminal counter on a SQLite shop")
    open_cmd.add_argument("--dir", default="demo-shop", help="Shop folder with DBFs or an imported database")
    open_cmd.add_argument("--db", default="", help="Open this SQLite file directly")
    open_cmd.add_argument("--import", dest="do_import", action="store_true", help="Refresh SQLite from the DBFs first")
    open_cmd.add_argument("--web", action="store_true", help="Open the browser counter instead of the terminal")
    open_cmd.add_argument("--host", default="127.0.0.1")
    open_cmd.add_argument("--port", type=int, default=8471)

    import_cmd = commands.add_parser("import", help="Copy a shop DBF folder into SQLite")
    import_cmd.add_argument("--dir", required=True)
    import_cmd.add_argument("--db", default="", help="Write this SQLite file (default: <dir>/.backroom/shop.sqlite)")

    start = commands.add_parser("start", help="Start this computer the way it was set up")
    start.add_argument("--config", default="")
    setup = commands.add_parser("setup", help="Ask again how this computer is used")
    setup.add_argument("--config", default="")

    demo = commands.add_parser("demo", help="Write a sample hardware store")
    demo.add_argument("--dir", default="demo-shop")

    server = commands.add_parser("serve", help="Open the browser counter")
    server.add_argument("--dir", default="demo-shop")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8471)

    inspect = commands.add_parser("inspect", help="Show which DBF or SQLite shop was chosen")
    inspect.add_argument("--dir", required=True)

    scale = commands.add_parser("scale", help="Time search on a synthetic inventory")
    scale.add_argument("--rows", type=int, default=50_000)

    train = commands.add_parser("train", help="Train the XGBoost demand model now (or run due jobs)")
    train.add_argument("--dir", default="demo-shop", help="Shop folder")
    train.add_argument("--db", default="", help="SQLite shop file")
    train.add_argument("--due", action="store_true", help="Only run jobs whose start time has passed")
    train.add_argument("--now", action="store_true", help="Train immediately (default)")

    args = parser.parse_args(argv)
    try:
        if args.cmd in {"start", "setup"}:
            path = Path(args.config) if args.config else config_path()
            machine = prepare_machine(path, sys.stdin, sys.stdout, force=args.cmd == "setup")
            launch(machine)
            return 0
        if args.cmd == "demo":
            path = write_demo(Path(args.dir))
            print(f"Wrote {path}")
            return 0
        if args.cmd == "import":
            directory = Path(args.dir)
            target = Path(args.db) if args.db else shop_db_path(directory)
            written = import_folder(directory, target)
            counter = Counter.open_sqlite(written)
            try:
                status = counter.status()
            finally:
                counter.close()
            print(f"Imported {status['records']} rows from {status['file']} into {written}")
            return 0
        if args.cmd == "inspect":
            counter = Counter.open(Path(args.dir))
            try:
                print(json.dumps(counter.status(), indent=2))
            finally:
                counter.close()
            return 0
        if args.cmd == "scale":
            print(json.dumps(run_scale(args.rows), indent=2))
            return 0
        if args.cmd == "train":
            return train_shop(args)
        if args.cmd == "open":
            return open_shop(args)
        return serve_dir(Path(args.dir), args.host, args.port)
    except (CatalogError, MachineError, ShopDbError) as exc:
        print(exc)
        return 1


def train_shop(args: argparse.Namespace) -> int:
    from backroom.forecast import run_due_jobs, run_training_job

    if args.db:
        database = Path(args.db)
    else:
        directory = Path(args.dir)
        if not directory.exists():
            write_demo(directory)
        database = shop_db_path(directory)
        if not database.is_file():
            import_folder(directory, database)
    if args.due:
        jobs = run_due_jobs(database)
        if not jobs:
            print(f"No due training jobs in {database}")
            return 0
        for job in jobs:
            print(json.dumps({"id": job.id, "status": job.status, "message": job.message, "metrics": job.metrics}, indent=2))
        return 0 if all(job.status == "done" for job in jobs) else 1
    job = run_training_job(database)
    print(json.dumps({"id": job.id, "status": job.status, "message": job.message, "metrics": job.metrics}, indent=2))
    return 0 if job.status == "done" else 1


def open_shop(args: argparse.Namespace) -> int:
    if args.db:
        counter = Counter.open_sqlite(Path(args.db))
    else:
        directory = Path(args.dir)
        if not directory.exists():
            write_demo(directory)
        database = shop_db_path(directory)
        if args.do_import or not database.is_file():
            import_folder(directory, database)
            print(f"Imported shop into {database}")
        counter = Counter.open_sqlite(database)
    if args.web:
        print(f"Backroom {__version__}  http://{args.host}:{args.port}  ({counter.embedder.name})")
        serve(counter, args.host, args.port)
        return 0
    from backroom.tui import run_tui

    print(f"Backroom {__version__}  terminal  ({counter.embedder.name})")
    run_tui(counter)
    return 0


def serve_dir(directory: Path, host: str, port: int) -> int:
    if not directory.exists():
        write_demo(directory)
    database = shop_db_path(directory)
    if not database.is_file():
        import_folder(directory, database)
    counter = Counter.open_sqlite(database)
    print(f"Backroom {__version__}  http://{host}:{port}  ({counter.embedder.name})")
    serve(counter, host, port)
    return 0


def launch(machine: Machine) -> None:
    if machine.role == "client":
        print(f"Backroom {__version__}  client")
        print(f"Open http://127.0.0.1:{machine.port}")
        print(f"Shop server: {machine.server_url}")
        serve_proxy(machine.server_url, "127.0.0.1", machine.port)
        return
    directory = Path(machine.data_dir) if machine.data_dir else Path("demo-shop")
    if not directory.exists():
        write_demo(directory)
    database = shop_db_path(directory)
    if not database.is_file():
        import_folder(directory, database)
    if machine.role == "server":
        counter = Counter.open_sqlite(database)
        print(f"Backroom {__version__}  server  {database}")
        print(f"On this PC open http://127.0.0.1:{machine.port}")
        print(f"Other counters use {lan_url(machine.port)}")
        serve(counter, "0.0.0.0", machine.port)
        return
    counter = Counter.open_sqlite(database)
    from backroom.tui import run_tui

    print(f"Backroom {__version__}  terminal  ({counter.embedder.name})")
    run_tui(counter)


if __name__ == "__main__":
    raise SystemExit(main())
