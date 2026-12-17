"""Hybrid stock search: embedding shortlist, then spelling score."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

import numpy as np

from backroom.catalog import Item
from backroom.embed import Embedder

_WORDS = re.compile(r"[a-z0-9]+")
CANDIDATES = 300
PAGE_SIZE = 40


def paginate(rows: list, page: int, page_size: int = PAGE_SIZE) -> tuple[list, int, int, int]:
    total = len(rows)
    pages = max(1, (total + page_size - 1) // page_size) if total else 1
    page_no = min(max(page, 0), pages - 1)
    start = page_no * page_size
    return rows[start : start + page_size], page_no, pages, total


@dataclass(frozen=True)
class Hit:
    item: Item
    score: float
    fuzzy: float
    embed: float
    reasons: tuple[str, ...]


class SearchIndex:
    def __init__(self, items: list[Item], embedder: Embedder):
        self.items = items
        self.embedder = embedder
        texts = [f"{item.sku} {item.description} {item.bin} {item.vendor}" for item in items]
        self.matrix = embedder.embed(texts) if items else np.zeros((0, 0), dtype=np.float32)
        self.by_sku: dict[str, list[Item]] = {}
        for item in items:
            if item.sku:
                self.by_sku.setdefault(item.sku.lower(), []).append(item)

    def search(self, text: str, mask: np.ndarray | None = None, limit: int = CANDIDATES) -> list[Hit]:
        query = " ".join(text.lower().split())
        if not query or not self.items:
            return []
        if mask is not None and not bool(mask.any()):
            return []
        exact = [item for item in self.by_sku.get(query, []) if _allowed(item, mask)]
        if exact:
            return [Hit(item, 100.0, 100.0, 1.0, ("exact stock number",)) for item in exact]

        sims = self._similarities(query)
        if sims is None:
            pool = [item for item in self.items if _allowed(item, mask)]
            return self._rank(query, [(item, 0.0) for item in pool[:limit]])
        if mask is not None:
            sims = np.where(mask, sims, -2.0)
        kept = int(np.sum(sims > -1.5))
        k = min(limit, kept)
        ranked: list[tuple[Item, float]] = []
        if k:
            chosen = np.argpartition(sims, -k)[-k:]
            chosen = chosen[np.argsort(sims[chosen])[::-1]]
            ranked = [
                (self.items[int(index)], float(sims[int(index)]))
                for index in chosen
                if float(sims[int(index)]) > -1.5
            ]
        ranked = _union_prefix(query, self.items, mask, ranked)
        return self._rank(query, ranked)

    def _similarities(self, query: str) -> np.ndarray | None:
        if self.matrix.size == 0:
            return None
        vector = self.embedder.embed([query])[0]
        if float(np.linalg.norm(vector)) == 0.0:
            return None
        return self.matrix @ vector

    def _rank(self, query: str, ranked: list[tuple[Item, float]]) -> list[Hit]:
        hits: list[Hit] = []
        seen: set[int] = set()
        for item, embed_score in ranked:
            if item.index in seen:
                continue
            seen.add(item.index)
            fuzzy = fuzzy_score(query, item)
            embed_pos = max(0.0, embed_score)
            score = 100.0 * (0.55 * embed_pos + 0.45 * (fuzzy / 100.0))
            reasons: list[str] = []
            if embed_pos >= 0.35:
                reasons.append("embedding")
            if fuzzy >= 80:
                reasons.append("spelling")
            if item.sku.lower().startswith(query):
                reasons.append("stock number")
                score = max(score, 96.0)
            hits.append(Hit(item, round(score, 2), round(fuzzy, 2), round(embed_pos, 4), tuple(reasons)))
        hits.sort(key=lambda hit: (-hit.score, hit.item.sku))
        return hits


def fuzzy_score(query: str, item: Item) -> float:
    needle = " ".join(query.lower().split())
    if not needle:
        return 0.0
    sku = item.sku.lower()
    blob = " ".join(
        part.lower()
        for part in (item.sku, item.description, item.bin, item.vendor)
        if part
    )
    if needle == sku:
        return 100.0
    if sku.startswith(needle):
        return 97.0
    if needle in blob:
        return 92.0
    query_words = set(_WORDS.findall(needle))
    doc_words = set(_WORDS.findall(blob))
    if not query_words:
        return 0.0
    overlap = len(query_words & doc_words) / len(query_words)
    best = 0.0
    for word in query_words:
        for other in doc_words:
            if not other or other[0] != word[0]:
                continue
            if abs(len(other) - len(word)) > max(2, len(word) // 2):
                continue
            best = max(best, difflib.SequenceMatcher(None, word, other).ratio())
    score = max(overlap * 100.0, best * 90.0)
    if query_words <= doc_words:
        score = max(score, 94.0)
    return score


def _allowed(item: Item, mask: np.ndarray | None) -> bool:
    return mask is None or bool(mask[item.index])


def _union_prefix(
    query: str,
    items: list[Item],
    mask: np.ndarray | None,
    ranked: list[tuple[Item, float]],
) -> list[tuple[Item, float]]:
    if len(query) < 2:
        return ranked
    present = {item.index for item, _score in ranked}
    prefixed = [
        item
        for item in items
        if item.index not in present and _allowed(item, mask) and item.sku.lower().startswith(query)
    ]
    prefixed.sort(key=lambda item: item.sku)
    return list(ranked) + [(item, 0.2) for item in prefixed[:CANDIDATES]]
