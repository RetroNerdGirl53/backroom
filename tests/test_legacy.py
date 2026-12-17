import shutil
import subprocess
from pathlib import Path

from backroom.demo import write_demo

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "legacy" / "backroom.c"


def _binary(tmp_path: Path) -> Path:
    program = tmp_path / "backroom"
    subprocess.run(
        ["gcc", "-std=gnu99", "-Wall", "-Wextra", "-O2", "-o", str(program), str(SOURCE)],
        check=True,
    )
    return program


def _run(program: Path, shop: Path, script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(program), str(shop)],
        input=script,
        text=True,
        capture_output=True,
        check=False,
    )


def test_native_counter_searches_and_logs_without_touching_the_dbf(tmp_path: Path):
    if not shutil.which("gcc"):
        return
    write_demo(tmp_path)
    before = (tmp_path / "HARDWARE.DBF").read_bytes()
    result = _run(
        _binary(tmp_path),
        tmp_path,
        "lag skrew\nhose nozzle\nrunning low\nhex bolts under $1\ncount LAG-14-2 4\nlog\njournal bearing\nquit\n",
    )
    assert result.returncode == 0, result.stderr
    text = result.stdout
    assert "Main Street Hardware" in text
    assert "HARDWARE.DBF" in text
    assert "LAG-14-2" in text and "LAG-516-3" in text
    assert text.index("NOZZLE") < text.index("HOSE-50")
    low, priced = text.split("\nlow stock\n", 1)[1].split("\nsearch\n", 1)
    assert "NUT-3816" in low
    assert "HB-1420-1" not in low
    priced = priced.split("Count saved", 1)[0]
    assert "0.18" in priced
    assert "1.25" not in priced
    assert "Count saved in BACKROOM.LOG" in text
    assert "On hand is still 64." in text
    assert text.count("Count log. The shop file was not changed.") == 1
    assert (tmp_path / "HARDWARE.DBF").read_bytes() == before
    assert "LAG-14-2" in (tmp_path / "BACKROOM.LOG").read_text(encoding="utf-8")


def test_native_counter_rejects_a_customer_folder(tmp_path: Path):
    if not shutil.which("gcc"):
        return
    write_demo(tmp_path)
    (tmp_path / "HARDWARE.DBF").unlink()
    result = _run(_binary(tmp_path), tmp_path, "quit\n")
    assert result.returncode == 1
    assert "inventory" in result.stderr.lower()
