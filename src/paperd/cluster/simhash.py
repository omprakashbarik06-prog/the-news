"""Near-duplicate fingerprints (stage 3).

64-bit SimHash over 3-word shingles: one fingerprint per article, so finding
near duplicates in 2,500 candidates is a bucketed comparison instead of three
million pairwise ones. Hamming distance <= 3 means "same story, edited".

Headline Jaccard is here too, because it catches the case SimHash cannot: a
syndicated item we never downloaded a body for, where all we have is a headline.

``blake2b`` rather than Python's ``hash()`` so a fingerprint computed today
matches the one computed in tomorrow's process.
"""

from __future__ import annotations

import hashlib

from paperd.normalize.canonical import normalize_text

#: words per shingle for the SimHash fingerprint
SHINGLE = 3

def _hash_token(token: str) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest(), "big")


def simhash64(text: str, shingle: int = SHINGLE) -> int:
    """Charikar SimHash over word n-grams. Stable across runs (blake2b, not hash())."""
    tokens = normalize_text(text).split()
    if not tokens:
        return 0
    if len(tokens) < shingle:
        grams = [" ".join(tokens)]
    else:
        grams = [" ".join(tokens[i : i + shingle]) for i in range(len(tokens) - shingle + 1)]

    vector = [0] * 64
    for gram in grams:
        value = _hash_token(gram)
        for bit in range(64):
            vector[bit] += 1 if (value >> bit) & 1 else -1

    fingerprint = 0
    for bit in range(64):
        if vector[bit] > 0:
            fingerprint |= 1 << bit
    return fingerprint


def to_signed(value: int) -> int:
    """SQLite stores 64-bit integers as signed; keep the round trip lossless."""
    return value - (1 << 64) if value >= (1 << 63) else value


def from_signed(value: int | None) -> int:
    if value is None:
        return 0
    return value + (1 << 64) if value < 0 else value


def hamming(a: int, b: int) -> int:
    return bin(from_signed(a) ^ from_signed(b)).count("1")


def is_near_duplicate(a: int | None, b: int | None, threshold: int = 3) -> bool:
    if not a or not b:
        return False
    return hamming(a, b) <= threshold


def title_key(title: str) -> str:
    """Aggressive title key: used to skip obvious repeats before any body work."""
    tokens = [t for t in normalize_text(title).split() if len(t) > 2]
    return " ".join(tokens)


STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "its", "his", "her", "are",
    "was", "were", "has", "have", "had", "not", "but", "you", "our", "their", "will",
    "says", "said", "after", "over", "into", "about", "than", "then", "they", "them",
}


def title_tokens(title: str) -> frozenset[str]:
    return frozenset(
        token for token in normalize_text(title).split() if len(token) > 2 and token not in STOPWORDS
    )


def title_similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Jaccard overlap of headline tokens.

    SimHash over the body cannot catch a wire story whose body we never
    downloaded (an aggregator item with a title and nothing else). Headline
    overlap can: "...land records" and "...land records (updated)" score ~0.9.
    """
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)
