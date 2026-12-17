"""How this computer starts: alone, as the shop server, or as a client counter."""

from __future__ import annotations

import json
import os
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO
from urllib.parse import urlparse


class MachineError(Exception):
    """The saved choice for this computer cannot be used."""


ROLES = ("standalone", "server", "client")

_INTRO = """This computer can be the only counter, the shop server, or another counter.

  1  This computer only
     The shop files are on this PC. Open the counter here.

  2  Server
     The shop files are on this PC. Other counters connect to this PC.
     Backroom keeps a SQLite copy here and shares that. There is no
     separate database program to install.

  3  Client
     This PC is another counter. It connects to the server PC.

Type 1, 2, or 3: """


@dataclass
class Machine:
    role: str
    data_dir: str = ""
    server_url: str = ""
    host: str = "127.0.0.1"
    port: int = 8471

    def to_dict(self) -> dict[str, object]:
        return {
            "role": self.role,
            "data_dir": self.data_dir,
            "server_url": self.server_url,
            "host": self.host,
            "port": self.port,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> Machine:
        role = str(raw.get("role") or "")
        if role not in ROLES:
            raise MachineError("This computer's setup has a role Backroom does not know. Run: backroom setup")
        try:
            port = int(raw.get("port") or 8471)
        except (TypeError, ValueError) as exc:
            raise MachineError("The saved port is not a number. Run: backroom setup") from exc
        if port < 1 or port > 65535:
            raise MachineError("The saved port is not usable. Run: backroom setup")
        server_url = str(raw.get("server_url") or "")
        if role == "client":
            server_url = normalize_server_url(server_url)
        return cls(
            role=role,
            data_dir=str(raw.get("data_dir") or ""),
            server_url=server_url,
            host=str(raw.get("host") or ("0.0.0.0" if role == "server" else "127.0.0.1")),
            port=port,
        )


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "backroom" / "machine.json"


def load_machine(path: Path) -> Machine | None:
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MachineError(f"{path} is not valid JSON ({exc}). Run: backroom setup") from exc
    if not isinstance(raw, dict):
        raise MachineError(f"{path} must contain an object. Run: backroom setup")
    return Machine.from_dict(raw)


def save_machine(machine: Machine, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(machine.to_dict(), indent=2) + "\n", encoding="utf-8")


def prepare_machine(path: Path, stdin: TextIO, stdout: TextIO, *, force: bool = False) -> Machine:
    if not force:
        existing = load_machine(path)
        if existing is not None:
            return existing
    machine = ask_machine(stdin, stdout)
    save_machine(machine, path)
    stdout.write(f"Saved this computer's choice in {path}\n")
    stdout.write("The next start uses that choice. To change it, run: backroom setup\n")
    return machine


def ask_machine(stdin: TextIO, stdout: TextIO) -> Machine:
    role = _choose_role(stdin, stdout)
    if role == "client":
        stdout.write("Address of the server PC. Example: 192.168.1.20\n> ")
        stdout.flush()
        url = _read_required(stdin, stdout, "Address of the server PC. Example: 192.168.1.20\n> ")
        while True:
            try:
                server_url = normalize_server_url(url)
            except MachineError as exc:
                stdout.write(f"{exc}\n> ")
                stdout.flush()
                url = _line(stdin)
                if url is None:
                    raise MachineError("Setup stopped before a choice was saved.") from exc
                continue
            break
        return Machine(role="client", server_url=server_url, host="127.0.0.1", port=8471)
    stdout.write(
        "Folder that holds the shop .DBF files.\n"
        "Press Enter to use a sample hardware shop in this folder.\n> "
    )
    stdout.flush()
    folder = _line(stdin)
    if folder is None:
        raise MachineError("Setup stopped before a choice was saved.")
    if role == "server":
        return Machine(role="server", data_dir=folder.strip(), host="0.0.0.0", port=8471)
    return Machine(role="standalone", data_dir=folder.strip(), host="127.0.0.1", port=8471)


def normalize_server_url(text: str) -> str:
    raw = text.strip().rstrip("/")
    if not raw:
        raise MachineError("Type the server computer's address.")
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    if parsed.scheme != "http" or not parsed.hostname:
        raise MachineError("Use an address like 192.168.1.20")
    port = parsed.port or 8471
    return f"http://{parsed.hostname}:{port}"


def lan_url(port: int) -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        address = sock.getsockname()[0]
    except OSError:
        address = "127.0.0.1"
    finally:
        sock.close()
    return f"http://{address}:{port}"


def _choose_role(stdin: TextIO, stdout: TextIO) -> str:
    stdout.write(_INTRO)
    stdout.flush()
    while True:
        line = _line(stdin)
        if line is None:
            raise MachineError("Setup stopped before a choice was saved.")
        token = line.strip().lower()
        if token in {"1", "standalone", "only", "alone"}:
            return "standalone"
        if token in {"2", "server"}:
            return "server"
        if token in {"3", "client"}:
            return "client"
        stdout.write("Type 1, 2, or 3: ")
        stdout.flush()


def _read_required(stdin: TextIO, stdout: TextIO, prompt: str) -> str:
    while True:
        line = _line(stdin)
        if line is None:
            raise MachineError("Setup stopped before a choice was saved.")
        if line.strip():
            return line.strip()
        stdout.write(prompt)
        stdout.flush()


def _line(stdin: TextIO) -> str | None:
    line = stdin.readline()
    if line == "":
        return None
    return line
