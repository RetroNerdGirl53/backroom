"""Backroom command line."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from backroom import __version__
from backroom.demo import write_demo
from backroom.scale import run_scale
from backroom.service import Counter
from backroom.web import serve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="backroom", description="Read-only counter for a shop DBF.")
    parser.add_argument("--version", action="version", version=f"backroom {__version__}")
    commands = parser.add_subparsers(dest="cmd", required=True)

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


if __name__ == "__main__":
    raise SystemExit(main())
