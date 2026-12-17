"""Sidecar log. This is the only database Backroom writes, and it is not the DBF."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


class Journal:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                kind TEXT NOT NULL,
                sku TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT ''
            )
            """
        )
        self._conn.commit()

    def add(self, kind: str, sku: str, detail: dict[str, object]) -> None:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT INTO events (ts, kind, sku, detail) VALUES (?, ?, ?, ?)",
                (stamp, kind, sku or "", json.dumps(detail, sort_keys=True)),
            )
            self._conn.commit()

    def recent(self, limit: int = 40) -> list[dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, kind, sku, detail FROM events ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        events = []
        for ident, stamp, kind, sku, detail in rows:
            try:
                parsed = json.loads(detail)
            except json.JSONDecodeError:
                parsed = {"raw": detail}
            events.append({"id": ident, "ts": stamp, "kind": kind, "sku": sku, "detail": parsed})
        return events

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def journal_path(data_dir: Path) -> Path:
    preferred = data_dir / ".backroom"
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        probe = preferred / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return preferred / "journal.sqlite"
    except OSError:
        digest = hashlib.sha256(str(data_dir.resolve()).encode("utf-8")).hexdigest()[:12]
        fallback = Path.home() / ".local" / "share" / "backroom" / digest
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback / "journal.sqlite"
