"""Small hardware lexicon. Words in a group share embedding features."""

from __future__ import annotations

GROUPS: tuple[tuple[str, ...], ...] = (
    ("bolt", "screw", "fastener"),
    ("lag", "lagscrew"),
    ("nut", "washer"),
    ("hose", "tubing"),
    ("paint", "primer"),
    ("nail", "brad"),
    ("wire", "cable"),
    ("pipe", "pvc", "plumbing"),
    ("tape", "adhesive"),
    ("blade", "saw"),
    ("lock", "key"),
    ("battery", "cell"),
    ("sandpaper", "abrasive"),
    ("hinge", "hasp"),
)


def expansion() -> dict[str, tuple[str, ...]]:
    mapped: dict[str, set[str]] = {}
    for group in GROUPS:
        for word in group:
            mapped.setdefault(word, set()).update(other for other in group if other != word)
    return {word: tuple(sorted(others)) for word, others in mapped.items()}


LEXICON = expansion()
