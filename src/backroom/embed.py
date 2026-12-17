"""Local embedding models for stock text and counter commands.

The default model is feature hashing over words, word bigrams, and character
trigrams. It is a real embedding: each string becomes a unit-length vector and
similarity is a dot product. It runs on the shop PC with no network.

If BACKROOM_OLLAMA_MODEL is set and Ollama answers, that neural model is used
instead. Tests pass an embedder in directly so they stay deterministic.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
import zlib
from typing import Protocol

import numpy as np

from backroom.lexicon import LEXICON

DIM = 384
_WORDS = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray:
        """Return one L2-normalized row per text."""


class HashEmbedder:
    """Signed feature hashing. Stable across runs (crc32, not PYTHONHASHSEED)."""

    name = f"ngram-hash-{DIM}"

    def embed(self, texts: list[str]) -> np.ndarray:
        matrix = np.zeros((len(texts), DIM), dtype=np.float32)
        for row, text in enumerate(texts):
            for feature in _features(text):
                hashed = zlib.crc32(feature.encode("utf-8")) & 0xFFFFFFFF
                sign = 1.0 if (hashed & 0x100) == 0 else -1.0
                matrix[row, hashed % DIM] += sign
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        nonzero = norms.squeeze(1) > 0
        matrix[nonzero] /= norms[nonzero]
        return matrix


class OllamaEmbedder:
    """Neural embeddings from a local Ollama server."""

    def __init__(self, model: str, endpoint: str = "http://127.0.0.1:11434/api/embed"):
        self.model = model
        self.name = f"ollama:{model}"
        self.endpoint = endpoint

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        payload = json.dumps({"model": self.model, "input": texts}).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            body = json.loads(response.read().decode("utf-8"))
        vectors = body.get("embeddings")
        if not vectors:
            raise RuntimeError("Ollama returned no embeddings")
        matrix = np.asarray(vectors, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        nonzero = norms.squeeze(1) > 0
        matrix[nonzero] /= norms[nonzero]
        return matrix


def default_embedder() -> Embedder:
    model = os.environ.get("BACKROOM_OLLAMA_MODEL", "").strip()
    if not model:
        return HashEmbedder()
    try:
        embedder = OllamaEmbedder(model)
        embedder.embed(["hardware"])
        return embedder
    except (OSError, urllib.error.URLError, TimeoutError, RuntimeError, ValueError, KeyError):
        return HashEmbedder()


def _features(text: str) -> list[str]:
    words = _WORDS.findall(text.lower())
    features: list[str] = []
    for word in words:
        features.append(f"w:{word}")
        for extra in LEXICON.get(word, ()):
            features.append(f"w:{extra}")
    for left, right in zip(words, words[1:]):
        features.append(f"b:{left}_{right}")
    collapsed = "".join(words)
    if len(collapsed) < 3:
        if collapsed:
            features.append(f"c:{collapsed}")
    else:
        features.extend(f"c:{collapsed[i:i + 3]}" for i in range(len(collapsed) - 2))
    return features
