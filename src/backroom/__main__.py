"""Backroom command line."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backroom import __version__
from backroom.catalog import CatalogError, load_catalog
from backroom.client import serve_proxy
from backroom.demo import write_demo
from backroom.machine import Machine, MachineError, config_path, lan_url, prepare_machine
from backroom.scale import run_scale
from backroom.service import Counter
from backroom.shopdb import publish, shop_db_path
from backroom.web import serve


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["start"]
    parser = argparse.ArgumentParser(prog="backroom", description="Read-only counter for a shop DBF.")
    parser.add_argument("--version", action="version", version=f"backroom {__version__}")
    commands = parser.add_subparsers(dest="cmd", required=True)

    start = commands.add_parser("start", help="Start this computer the way it was set up")
    start.add_argument("--config", default="")
    setup = commands.add_parser("setup", help="Ask again how this computer is used")
    setup.add_argument("--config", default="")

    demo = commands.add_parser("demo", help="Write a sample hardware store")
    demo.add_argument("--dir", default="demo-shop")

    server = commands.add_parser("serve", help="Open the counter in a browser")
    server.add_argument("--dir", default="demo-shop")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8471)

    inspect = commands.add_parser("inspect", help="Show which DBF was chosen")
    inspect.add_argument("--dir", required=True)

    scale = commands.add_parser("scale", help="Time search on a synthetic inventory")
    scale.add_argument("--rows", type=int, default=50_000)

    args = parser.parse_args(argv)
    if args.cmd in {"start", "setup"}:
        path = Path(args.config) if args.config else config_path()
        try:
            machine = prepare_machine(path, sys.stdin, sys.stdout, force=args.cmd == "setup")
            launch(machine)
        except (MachineError, CatalogError) as exc:
            print(exc)
            return 1
        return 0
    if args.cmd == "demo":
        path = write_demo(Path(args.dir))
        print(f"Wrote {path}")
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
    directory = Path(args.dir)
    if not directory.exists():
        write_demo(directory)
    counter = Counter.open(directory)
    print(f"Backroom {__version__}  http://{args.host}:{args.port}  ({counter.embedder.name})")
    serve(counter, args.host, args.port)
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
    if machine.role == "server":
        catalog = load_catalog(directory)
        database = shop_db_path(directory)
        journal = publish(catalog, database)
        counter = Counter(catalog, journal=journal)
        counter.database = "sqlite"
        print(f"Backroom {__version__}  server  {database}")
        print(f"On this PC open http://127.0.0.1:{machine.port}")
        print(f"Other counters use {lan_url(machine.port)}")
        serve(counter, "0.0.0.0", machine.port)
        return
    counter = Counter.open(directory)
    print(f"Backroom {__version__}  http://127.0.0.1:{machine.port}  ({counter.embedder.name})")
    serve(counter, "127.0.0.1", machine.port)


if __name__ == "__main__":
    raise SystemExit(main())
