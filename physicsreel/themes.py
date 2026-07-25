"""The visual engines. A theme fixes the family (canvas background field, type
pair, music moods); the seed picks everything inside it — so one theme still
never renders the same reel twice.

Backgrounds are deliberately quiet: graph paper, a dot lattice, a sparse
starfield. The simulation is the hero and it has to read at arm's length on a
phone, so nothing behind it competes.
"""

from __future__ import annotations

THEMES: dict[str, dict] = {
    "lab": {
        "label": "Lab Grid",
        "tagline": "near-black bench, fine graph paper, electric traces",
        "palette": {"recipe": "neon_dark"},
        "fonts": [
            {"display": "Space Grotesk", "body": "JetBrains Mono"},
            {"display": "Space Grotesk", "body": "Inter"},
        ],
        "title_case": "upper",
        "bg": {"style": "graph", "minor": (0.030, 0.055), "major": (0.075, 0.11),
               "cells": (9, 13), "grain": (0.03, 0.06), "vignette": 0.36, "glow": True},
        "music_moods": ["techy", "darksynth"],
    },
    "slate": {
        "label": "Slate Deep",
        "tagline": "deep jewel field, dot lattice, luminous bodies",
        "palette": {"recipe": "jewel_dark", "bg_hue": (210, 285), "accent_shift": (110, 205)},
        "fonts": [
            {"display": "Manrope", "body": "Inter"},
            {"display": "Space Grotesk", "body": "Inter"},
        ],
        "title_case": "upper",
        "bg": {"style": "dots", "gap": (0.036, 0.05), "grain": (0.035, 0.07),
               "vignette": 0.30},
        "music_moods": ["ambient", "spacey"],
    },
    "chalk": {
        "label": "Chalk Paper",
        "tagline": "warm stock, engineering squares, editorial ink",
        "palette": {"recipe": "paper_light", "bg_hue": (34, 52)},
        "fonts": [
            {"display": "Fraunces", "body": "Inter"},
            {"display": "Playfair Display", "body": "Manrope"},
        ],
        "title_case": "normal",
        "bg": {"style": "graph", "minor": (0.05, 0.08), "major": (0.10, 0.16),
               "cells": (8, 12), "grain": (0.07, 0.12), "vignette": 0.12},
        "music_moods": ["soft", "warm"],
    },
    "cosmos": {
        "label": "Cosmos",
        "tagline": "interstellar black, sparse starfield, warm stellar accent",
        "palette": {"recipe": "space_dark"},
        "fonts": [
            {"display": "Space Grotesk", "body": "Inter"},
            {"display": "Manrope", "body": "Inter"},
        ],
        "title_case": "upper",
        "bg": {"style": "stars", "density": (90, 190), "twinkle": (0.10, 0.28),
               "grain": (0.02, 0.05), "vignette": 0.42, "glow": True},
        "music_moods": ["spacey", "ambient"],
    },
}

def theme_names() -> list[str]:
    return list(THEMES)
