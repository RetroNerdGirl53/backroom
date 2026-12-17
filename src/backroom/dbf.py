"""dBase III and FoxPro DBF reader and writer.

The writer emits dBase III, which Clipper and FoxPro still open. The reader
trusts the header's record length and header length, so FoxPro files that
carry an extra header block still line up.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
import struct


class DbfError(Exception):
    """The file is not a usable DBF."""


@dataclass(frozen=True)
class DbfField:
    name: str
    type: str
    length: int
    decimals: int


@dataclass(frozen=True)
class DbfRecord:
    recno: int
    values: dict[str, object]


@dataclass(frozen=True)
class DbfTable:
    path: str
    version: int
    fields: list[DbfField]
    records: list[DbfRecord]
    deleted: int
    truncated: bool
    encoding: str

    @property
    def field_names(self) -> list[str]:
        return [field.name for field in self.fields]


def write_dbf(
    path: Path | str,
    fields: list[tuple[str, str, int, int]],
    rows: list[dict[str, object]],
    *,
    encoding: str = "cp1252",
) -> None:
    """Write a dBase III file. `fields` is name, type, length, decimals."""

    specs = [_check_field(*field) for field in fields]
    record_length = 1 + sum(field.length for field in specs)
    header_length = 32 + (32 * len(specs)) + 1
    today = date.today()
    header = bytearray(32)
    header[0] = 0x03
    header[1] = today.year - 1900
    header[2] = today.month
    header[3] = today.day
    header[4:8] = len(rows).to_bytes(4, "little")
    header[8:10] = header_length.to_bytes(2, "little")
    header[10:12] = record_length.to_bytes(2, "little")
    body = bytearray(header)
    for field in specs:
        desc = bytearray(32)
        name = field.name.encode("ascii")
        desc[0 : len(name)] = name
        desc[11] = ord(field.type)
        desc[16] = field.length
        desc[17] = field.decimals
        body.extend(desc)
    body.append(0x0D)
    for row in rows:
        body.append(0x20)
        for field in specs:
            body.extend(_encode_value(field, row.get(field.name), encoding))
    body.append(0x1A)
    Path(path).write_bytes(body)


def read_dbf(path: Path | str, *, encoding: str = "cp1252") -> DbfTable:
    data = Path(path).read_bytes()
    if len(data) < 32:
        raise DbfError(f"{path} is too small to be a DBF")
    version = data[0]
    count = int.from_bytes(data[4:8], "little")
    header_length = int.from_bytes(data[8:10], "little")
    record_length = int.from_bytes(data[10:12], "little")
    if header_length < 33 or header_length > len(data):
        raise DbfError(f"{path} has a header length of {header_length}")
    if record_length < 2:
        raise DbfError(f"{path} has a record length of {record_length}")

    fields: list[DbfField] = []
    pos = 32
    while pos < header_length and data[pos] != 0x0D:
        if pos + 32 > len(data):
            raise DbfError(f"{path} ends inside a field descriptor")
        chunk = data[pos : pos + 32]
        name = chunk[0:11].split(b"\x00", 1)[0].decode("ascii", "replace").strip().upper()
        if name:
            fields.append(
                DbfField(
                    name=name,
                    type=chr(chunk[11]).upper() or "C",
                    length=chunk[16] or 0,
                    decimals=chunk[17],
                )
            )
        pos += 32
    if not fields:
        raise DbfError(f"{path} has no fields")
    expected = 1 + sum(field.length for field in fields)
    if expected > record_length:
        raise DbfError(
            f"{path} record length is {record_length}, fields need {expected}"
        )

    records: list[DbfRecord] = []
    deleted = 0
    truncated = False
    for index in range(count):
        start = header_length + (index * record_length)
        end = start + record_length
        if end > len(data):
            truncated = True
            break
        raw = data[start:end]
        if raw[:1] == b"*":
            deleted += 1
            continue
        records.append(
            DbfRecord(recno=index + 1, values=_decode_record(raw, fields, encoding))
        )
    return DbfTable(
        path=str(path),
        version=version,
        fields=fields,
        records=records,
        deleted=deleted,
        truncated=truncated,
        encoding=encoding,
    )


def _check_field(name: str, kind: str, length: int, decimals: int) -> DbfField:
    clean = name.strip().upper()
    if not clean or len(clean) > 10 or any(ord(ch) < 32 or ord(ch) > 126 for ch in clean):
        raise DbfError(f"Field name {name!r} is not a dBase name")
    kind = kind.upper()
    if kind not in {"C", "N", "F", "D", "L", "M", "I", "B", "Y"}:
        raise DbfError(f"Field {clean} has unsupported type {kind}")
    if kind == "D" and int(length) != 8:
        raise DbfError(f"Field {clean} date length must be 8")
    if not 1 <= int(length) <= 254:
        raise DbfError(f"Field {clean} length must be 1..254")
    return DbfField(clean, kind, int(length), int(decimals))


def _encode_value(field: DbfField, value: object, encoding: str) -> bytes:
    if field.type in {"N", "F"}:
        if value is None or value == "":
            text = ""
        elif field.decimals:
            text = f"{float(value):.{field.decimals}f}"
        else:
            number = float(value)
            text = str(int(number)) if number.is_integer() else f"{number:.4f}".rstrip("0")
        raw = text.encode("ascii")
        if len(raw) > field.length:
            raise DbfError(f"{field.name} value {text!r} does not fit in {field.length}")
        return raw.rjust(field.length)
    if field.type == "D":
        if value is None or value == "":
            text = " " * 8
        elif isinstance(value, datetime):
            text = value.strftime("%Y%m%d")
        elif isinstance(value, date):
            text = value.strftime("%Y%m%d")
        else:
            text = str(value)
        raw = text.encode("ascii")
        if len(raw) != 8:
            raise DbfError(f"{field.name} date must be YYYYMMDD")
        return raw
    if field.type == "L":
        flag = _logical_byte(value)
        return flag + (b" " * (field.length - 1))
    text = "" if value is None else str(value)
    raw = text.encode(encoding, "replace")[: field.length]
    return raw.ljust(field.length)


def _decode_record(raw: bytes, fields: list[DbfField], encoding: str) -> dict[str, object]:
    pos = 1
    values: dict[str, object] = {}
    for field in fields:
        chunk = raw[pos : pos + field.length]
        pos += field.length
        values[field.name] = _decode_value(field, chunk, encoding)
    return values


def _decode_value(field: DbfField, raw: bytes, encoding: str) -> object:
    if field.type == "I" and len(raw) >= 4:
        return int.from_bytes(raw[:4], "little", signed=True)
    if field.type == "B" and len(raw) >= 8:
        return struct.unpack("<d", raw[:8])[0]
    if field.type == "Y" and len(raw) >= 8:
        return int.from_bytes(raw[:8], "little", signed=True) / 10000
    if field.type in {"N", "F"}:
        text = raw.decode("ascii", "ignore").strip()
        if not text or text == ".":
            return None
        if field.decimals == 0 and text.lstrip("-").isdigit():
            return int(text)
        try:
            return float(text)
        except ValueError:
            return None
    if field.type == "D":
        text = raw.decode("ascii", "ignore").strip()
        if len(text) != 8 or not text.isdigit() or text == "00000000":
            return None
        try:
            return date(int(text[0:4]), int(text[4:6]), int(text[6:8])).isoformat()
        except ValueError:
            return None
    if field.type == "L":
        flag = raw[:1].upper()
        if flag in {b"T", b"Y"}:
            return True
        if flag in {b"F", b"N"}:
            return False
        return None
    text = raw.decode(encoding, "replace").replace("\x00", "")
    return text.rstrip()


def _logical_byte(value: object) -> bytes:
    if value is None or value == "":
        return b" "
    if isinstance(value, str):
        token = value.strip().lower()
        if token in {"t", "y", "true", "yes", "1"}:
            return b"T"
        if token in {"f", "n", "false", "no", "0"}:
            return b"F"
        return b" "
    return b"T" if value else b"F"
