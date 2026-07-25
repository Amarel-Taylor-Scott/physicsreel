"""Deterministic PRNG — mulberry32, bit-identical to the JS engine's stream.

Python decides the spec (palette, timings, viz parameters); the JS engine
derives per-frame detail with the same algorithm. Sub-streams via `sub(label)`
keep consumption order-independent: adding a new sampled parameter never
reshuffles every other seeded choice.
"""

from __future__ import annotations

_M = 0xFFFFFFFF


def _imul(a: int, b: int) -> int:
    return (a * b) & _M


def _fnv1a(text: str) -> int:
    h = 0x811C9DC5
    for ch in text.encode("utf-8"):
        h = _imul(h ^ ch, 0x01000193)
    return h & _M


class Rng:
    """mulberry32 stream with sampling helpers."""

    def __init__(self, seed: int):
        self.seed = seed & _M
        self._a = seed & _M

    def random(self) -> float:
        self._a = (self._a + 0x6D2B79F5) & _M
        t = self._a
        t = _imul(t ^ (t >> 15), t | 1)
        t = (((t + _imul(t ^ (t >> 7), t | 61)) & _M) ^ t) & _M
        return ((t ^ (t >> 14)) & _M) / 4294967296

    def sub(self, label: str) -> "Rng":
        """Independent derived stream — stable no matter what else is sampled."""
        return Rng(self.seed ^ _fnv1a(label))

    def uniform(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self.random()

    def rand_int(self, lo: int, hi: int) -> int:
        """Inclusive on both ends."""
        return lo + int(self.random() * (hi - lo + 1))

    def chance(self, p: float) -> bool:
        return self.random() < p

    def choice(self, seq):
        if not seq:
            raise ValueError("choice from empty sequence")
        return seq[int(self.random() * len(seq)) % len(seq)]

    def shuffled(self, seq) -> list:
        out = list(seq)
        for i in range(len(out) - 1, 0, -1):
            j = int(self.random() * (i + 1)) % (i + 1)
            out[i], out[j] = out[j], out[i]
        return out

    def sample(self, seq, k: int) -> list:
        return self.shuffled(seq)[: max(0, k)]

    def weighted(self, pairs) -> object:
        """pairs: [(value, weight), ...]"""
        total = sum(w for _, w in pairs)
        r = self.random() * total
        acc = 0.0
        for value, w in pairs:
            acc += w
            if r < acc:
                return value
        return pairs[-1][0]
