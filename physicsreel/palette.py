"""Seeded palette recipes with a hard legibility guarantee.

Every recipe returns {bg, bg2, ink, dim, accent, accent2, series, mode} as hex
strings. `ink` vs `bg` is pushed to >= 7:1 WCAG contrast, `dim` to >= 4:1, and
every categorical `series` color (pendulum lanes, orbiting bodies, oscillators
— the simulation is the hero) to >= 3:1, readable no matter what the seed
rolled. Same _finish() pattern as sibling repos slidesmith and datareel.
"""

from __future__ import annotations

from .prng import Rng

SERIES_N = 26  # pendulum_wave allows up to 26 pendulums


# ---------------------------------------------------------------- color math

def hsl_to_rgb(h: float, s: float, l: float) -> tuple[int, int, int]:
    h = (h % 360.0) / 360.0
    if s <= 0:
        v = round(l * 255)
        return (v, v, v)

    def hue(p, q, t):
        t = t % 1.0
        if t < 1 / 6:
            return p + (q - p) * 6 * t
        if t < 1 / 2:
            return q
        if t < 2 / 3:
            return p + (q - p) * (2 / 3 - t) * 6
        return p

    q = l * (1 + s) if l < 0.5 else l + s - l * s
    p = 2 * l - q
    return tuple(round(255 * hue(p, q, h + off)) for off in (1 / 3, 0, -1 / 3))


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, c)) for c in rgb))


def hex_to_rgb(hx: str) -> tuple[int, int, int]:
    hx = hx.lstrip("#")
    return tuple(int(hx[i : i + 2], 16) for i in (0, 2, 4))


def hsl_hex(h: float, s: float, l: float) -> str:
    return rgb_to_hex(hsl_to_rgb(h, s, l))


def luminance(hx: str) -> float:
    def chan(c):
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (chan(c) for c in hex_to_rgb(hx))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def mix(a: str, b: str, t: float) -> str:
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return rgb_to_hex(tuple(round(ra[i] + (rb[i] - ra[i]) * t) for i in range(3)))


def ensure_contrast(fg_hsl: tuple[float, float, float], bg_hex: str, target: float) -> str:
    """Walk the foreground's lightness away from the background until it reads."""
    h, s, l = fg_hsl
    bg_is_dark = luminance(bg_hex) < 0.5
    for _ in range(40):
        fg = hsl_hex(h, s, l)
        if contrast(fg, bg_hex) >= target:
            return fg
        l = min(0.99, l + 0.025) if bg_is_dark else max(0.01, l - 0.025)
        s = max(0.0, s - 0.01)
    return "#ffffff" if bg_is_dark else "#000000"


# ---------------------------------------------------------------- recipes

def _series_colors(rng: Rng, bg: str, mode: str) -> list[str]:
    """Categorical ramp: golden-angle hue spread, every swatch pushed to >= 3:1."""
    h0 = rng.uniform(0, 360)
    out = []
    for i in range(SERIES_N):
        h = h0 + i * 137.508
        if mode == "dark":
            s, l = rng.uniform(0.58, 0.88), rng.uniform(0.55, 0.68)
        else:
            s, l = rng.uniform(0.52, 0.82), rng.uniform(0.30, 0.44)
        out.append(ensure_contrast((h, s, l), bg, 3.0))
    return out


def _finish(bg, bg2, ink_hsl, accent_hsl, accent2_hsl, mode, rng: Rng):
    ink = ensure_contrast(ink_hsl, bg, 7.0)
    dim = ensure_contrast((ink_hsl[0], ink_hsl[1] * 0.8, ink_hsl[2]), mix(bg, bg2, 0.5), 4.0)
    accent = ensure_contrast(accent_hsl, bg, 3.0)
    accent2 = ensure_contrast(accent2_hsl, bg, 3.0)
    return {"bg": bg, "bg2": bg2, "ink": ink, "dim": dim,
            "accent": accent, "accent2": accent2,
            "series": _series_colors(rng, bg, mode), "mode": mode}


def jewel_dark(rng: Rng, opts: dict) -> dict:
    """Deep saturated darkness with warm/cool luminous accents (pulse)."""
    h = rng.uniform(*opts.get("bg_hue", (215, 285)))
    bg = hsl_hex(h, rng.uniform(0.42, 0.62), rng.uniform(0.06, 0.11))
    bg2 = hsl_hex(h + rng.uniform(-38, 38), rng.uniform(0.45, 0.65), rng.uniform(0.10, 0.17))
    shift = rng.uniform(*opts.get("accent_shift", (110, 205)))
    a_h = h + shift
    return _finish(
        bg, bg2,
        (h, 0.30, 0.92),
        (a_h, rng.uniform(0.70, 0.95), rng.uniform(0.62, 0.72)),
        (a_h + rng.uniform(28, 70), rng.uniform(0.60, 0.85), rng.uniform(0.60, 0.72)),
        "dark", rng,
    )


def paper_light(rng: Rng, opts: dict) -> dict:
    """Warm stock, dark ink, one deep editorial accent (ledger)."""
    h = rng.uniform(*opts.get("bg_hue", (34, 52)))
    bg = hsl_hex(h, rng.uniform(0.22, 0.42), rng.uniform(0.90, 0.94))
    bg2 = hsl_hex(h + rng.uniform(-10, 14), rng.uniform(0.22, 0.40), rng.uniform(0.84, 0.89))
    a_h = rng.choice([rng.uniform(2, 20), rng.uniform(200, 235), rng.uniform(140, 165), rng.uniform(330, 352)])
    return _finish(
        bg, bg2,
        (h, 0.28, 0.14),
        (a_h, rng.uniform(0.55, 0.80), rng.uniform(0.34, 0.44)),
        (a_h + rng.uniform(140, 190), rng.uniform(0.45, 0.65), rng.uniform(0.30, 0.42)),
        "light", rng,
    )


def neon_dark(rng: Rng, opts: dict) -> dict:
    """Near-black with an electric complementary pair (voltage)."""
    h = rng.uniform(200, 290)
    bg = hsl_hex(h, rng.uniform(0.30, 0.55), rng.uniform(0.035, 0.065))
    bg2 = hsl_hex(h + rng.uniform(-25, 25), rng.uniform(0.45, 0.65), rng.uniform(0.08, 0.12))
    a_h = rng.choice([rng.uniform(160, 195), rng.uniform(285, 325), rng.uniform(15, 40)])
    return _finish(
        bg, bg2,
        (h, 0.20, 0.93),
        (a_h, rng.uniform(0.92, 1.0), rng.uniform(0.58, 0.66)),
        (a_h + rng.uniform(140, 200), rng.uniform(0.85, 1.0), rng.uniform(0.58, 0.68)),
        "dark", rng,
    )


def space_dark(rng: Rng, opts: dict) -> dict:
    """Interstellar near-black, ice-blue ink, warm stellar accent (cosmos)."""
    h = rng.uniform(222, 268)
    bg = hsl_hex(h, rng.uniform(0.35, 0.55), rng.uniform(0.025, 0.055))
    bg2 = hsl_hex(h + rng.uniform(-18, 22), rng.uniform(0.40, 0.60), rng.uniform(0.07, 0.11))
    a_h = rng.choice([rng.uniform(32, 46), rng.uniform(14, 28), rng.uniform(46, 56)])
    return _finish(
        bg, bg2,
        (h - 10, 0.24, 0.94),
        (a_h, rng.uniform(0.80, 0.98), rng.uniform(0.58, 0.68)),
        (rng.uniform(186, 208), rng.uniform(0.70, 0.92), rng.uniform(0.60, 0.70)),
        "dark", rng,
    )


RECIPES = {
    "jewel_dark": jewel_dark,
    "paper_light": paper_light,
    "neon_dark": neon_dark,
    "space_dark": space_dark,
}


def build_palette(palette_opts: dict, rng: Rng) -> dict:
    recipe = RECIPES[palette_opts["recipe"]]
    return recipe(rng, palette_opts)
