"""Turn a sentence typed at the counter into an intent plus slot filters."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from backroom.embed import Embedder
from backroom.flows import Flow

_AMOUNT = r"((?:\d{1,3}(?:,\d{3})+|\d+)?\.\d+|\d{1,3}(?:,\d{3})+|\d+)"
_UNDER_STRICT = re.compile(rf"\b(?:under|below|less than|cheaper than)\s+\$?\s*{_AMOUNT}", re.IGNORECASE)
_UNDER_INCLUSIVE = re.compile(rf"\b(?:at most|no more than)\s+\$?\s*{_AMOUNT}", re.IGNORECASE)
_OVER_STRICT = re.compile(rf"\b(?:over|above|more than)\s+\$?\s*{_AMOUNT}", re.IGNORECASE)
_OVER_INCLUSIVE = re.compile(rf"\b(?:at least)\s+\$?\s*{_AMOUNT}", re.IGNORECASE)
_BETWEEN = re.compile(rf"\bbetween\s+\$?\s*{_AMOUNT}\s+and\s+\$?\s*{_AMOUNT}", re.IGNORECASE)
_OR_LESS = re.compile(rf"\$?\s*{_AMOUNT}\s+or\s+less", re.IGNORECASE)
_LOW = re.compile(
    r"\b(running low|low stock|reorder|re-order|almost out|nearly out|short on|below minimum|need to order|what's low|whats low)\b",
    re.IGNORECASE,
)
_OPEN = re.compile(r"^(?:open|show|detail)\s+([A-Za-z0-9][A-Za-z0-9_./-]*)\s*$", re.IGNORECASE)
_HELP = re.compile(r"^(help|\?|what can i say|what can i type)$", re.IGNORECASE)
_CANCEL = re.compile(r"^(cancel|quit|esc|escape)\b", re.IGNORECASE)
_JOURNAL = re.compile(
    r"^(?:show(?:\s+the)?\s+)?(?:journal|count log)$|^(?:what did we count|counts we saved)$",
    re.IGNORECASE,
)

PHRASES = (
    "how much is",
    "how much for",
    "how much does",
    "price of",
    "price check",
    "what does it cost",
    "do we have",
    "how many",
    "show me",
    "look up",
    "search for",
    "find me",
    "where is",
    "where are",
    "on hand",
    "in stock",
)

EXAMPLES: dict[str, tuple[str, ...]] = {
    "search": (
        "find an item",
        "look up a part",
        "do we have this",
        "search the stock",
        "how many do we have",
        "where is this item",
    ),
    "low_stock": (
        "running low",
        "low stock",
        "what is running low",
        "what should i reorder",
        "items to reorder",
        "almost out of stock",
        "nearly out",
        "what are we short on",
        "below minimum",
        "need to reorder",
        "what's low",
        "which stock needs a reorder",
    ),
    "price_check": (
        "price check",
        "how much is this",
        "how much does this cost",
        "what is the price",
        "what does it cost",
        "price of this item",
    ),
    "journal": (
        "show the journal",
        "show the count log",
        "what did we count",
        "counts we saved",
    ),
    "help": (
        "help",
        "what can i say",
        "what can i type",
    ),
}

INTENT_FLOOR = 0.34


@dataclass(frozen=True)
class Interpretation:
    intent: str
    text: str
    flow_name: str | None = None
    max_price: float | None = None
    min_price: float | None = None
    max_inclusive: bool = True
    min_inclusive: bool = True
    low_stock: bool = False
    sku: str | None = None
    confidence: float = 0.0


class IntentIndex:
    def __init__(self, embedder: Embedder, flows: list[Flow]):
        self.embedder = embedder
        phrases: list[str] = []
        labels: list[str] = []
        for intent, examples in EXAMPLES.items():
            for example in examples:
                phrases.append(example)
                labels.append(intent)
        for flow in flows:
            for example in (
                flow.name.replace("_", " "),
                flow.title,
                f"start {flow.title}",
                f"begin {flow.title}",
                f"open {flow.title}",
                f"start {flow.name.replace('_', ' ')}",
            ):
                phrases.append(example)
                labels.append(f"flow:{flow.name}")
        self.labels = labels
        self.matrix = embedder.embed(phrases) if phrases else np.zeros((0, 0), dtype=np.float32)

    def match(self, text: str) -> tuple[str, float]:
        cleaned = " ".join(text.lower().split())
        if not cleaned or self.matrix.size == 0:
            return "search", 0.0
        vector = self.embedder.embed([cleaned])[0]
        if float(np.linalg.norm(vector)) == 0.0:
            return "search", 0.0
        sims = self.matrix @ vector
        index = int(np.argmax(sims))
        return self.labels[index], float(sims[index])


def interpret(text: str, intents: IntentIndex, flows: list[Flow]) -> Interpretation:
    raw = " ".join(text.split())
    if not raw:
        return Interpretation(intent="browse", text="")
    if _HELP.match(raw):
        return Interpretation(intent="help", text="", confidence=1.0)
    if _CANCEL.match(raw):
        return Interpretation(intent="cancel", text="", confidence=1.0)
    named = explicit_flow(raw, flows)
    if named and re.match(r"(?i)^(start|begin|open)\b", raw):
        return Interpretation(intent="flow", text="", flow_name=named, confidence=1.0)

    working = raw
    min_price: float | None = None
    max_price: float | None = None
    max_inclusive = True
    min_inclusive = True
    between = _BETWEEN.search(working)
    if between:
        low = _money(between.group(1))
        high = _money(between.group(2))
        min_price, max_price = min(low, high), max(low, high)
        working = _cut(working, between.span())
    else:
        under = _UNDER_STRICT.search(working)
        inclusive_under = _UNDER_INCLUSIVE.search(working) or _OR_LESS.search(working)
        if under:
            max_price = _money(under.group(1))
            max_inclusive = False
            working = _cut(working, under.span())
        elif inclusive_under:
            max_price = _money(inclusive_under.group(1))
            max_inclusive = True
            working = _cut(working, inclusive_under.span())
        over = _OVER_STRICT.search(working)
        inclusive_over = _OVER_INCLUSIVE.search(working)
        if over:
            min_price = _money(over.group(1))
            min_inclusive = False
            working = _cut(working, over.span())
        elif inclusive_over:
            min_price = _money(inclusive_over.group(1))
            min_inclusive = True
            working = _cut(working, inclusive_over.span())

    low_stock = _LOW.search(working) is not None
    if low_stock:
        working = _LOW.sub(" ", working)

    opened = _OPEN.match(raw)
    sku = opened.group(1) if opened else None
    if _JOURNAL.search(raw):
        intent = "journal"
        confidence = 1.0
        flow_name = None
    else:
        label, confidence = intents.match(raw)
        flow_name = None
        intent = label
        if label.startswith("flow:") and confidence >= INTENT_FLOOR and explicit_flow(raw, flows):
            flow_name = label.split(":", 1)[1]
            intent = "flow"
        elif label == "help" and confidence >= INTENT_FLOOR:
            intent = "help"
        elif label == "journal" and confidence >= INTENT_FLOOR and _JOURNAL.search(raw):
            intent = "journal"
        elif label == "low_stock" and confidence >= INTENT_FLOOR:
            intent = "low_stock"
            low_stock = True
        elif label == "price_check" and confidence >= INTENT_FLOOR:
            intent = "price_check"
        else:
            intent = "search"
            flow_name = None

    if low_stock and intent == "search":
        intent = "low_stock"
    extra: tuple[str, ...] = ()
    if low_stock or intent == "low_stock":
        extra = ("should", "i", "to", "need", "needs", "item", "items", "stock", "which", "soon")
    working = strip_phrases(working, extra)
    if sku and intent == "search":
        intent = "detail"
    return Interpretation(
        intent=intent,
        text=working.strip(),
        flow_name=flow_name,
        max_price=max_price,
        min_price=min_price,
        max_inclusive=max_inclusive,
        min_inclusive=min_inclusive,
        low_stock=low_stock or intent == "low_stock",
        sku=sku,
        confidence=confidence,
    )


def strip_phrases(text: str, extra: tuple[str, ...] = ()) -> str:
    cleaned = text
    for phrase in sorted(PHRASES, key=len, reverse=True):
        cleaned = re.sub(rf"(?i)(?<![\w-]){re.escape(phrase)}(?![\w-])", " ", cleaned)
    stop = {
        "a", "an", "the", "of", "please", "me", "we", "do", "is", "are", "what",
        "whats", "what's", "for", "our", "any", "find", *extra,
    }
    kept = [token for token in cleaned.split() if token.lower().strip(".,?") not in stop or "-" in token]
    return " ".join(kept)


def explicit_flow(text: str, flows: list[Flow]) -> str | None:
    folded = " ".join(text.lower().split())
    for flow in flows:
        title = flow.title.lower()
        name = flow.name.replace("_", " ").lower()
        if folded in {title, name, f"start {title}", f"start {name}", f"begin {title}", f"begin {name}", f"open {title}", f"open {name}", f"begin the {title}", f"start the {title}"}:
            return flow.name
    return None


def _money(text: str) -> float:
    return float(text.replace(",", ""))


def _cut(text: str, span: tuple[int, int]) -> str:
    return f"{text[:span[0]]} {text[span[1]:]}"
