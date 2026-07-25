"""Scene + seed + theme → the full deterministic spec the JS engine renders.

The spec is the single source of truth: palette, fonts, timeline, resolved
parameters, the **precomputed trajectory table**, the readout chips and the
music plan all live here. Same scene + same seed → the same video, frame for
frame, on any machine.

The trajectory table is the whole architectural point. Physics is integrated,
not closed-form, but the house rule is that every frame must be a pure function
of t. So the integration happens HERE, in Python, at generate time, on a fixed
grid; the engine only interpolates the resulting table. That keeps seeks exact,
`?fixedstep=1` deterministic, and the reel bit-reproducible.

Systems whose motion IS closed-form (`wave`, `lissajous`) ship their parameters
instead of a table and the engine evaluates them directly — still a pure
function of t, and a fraction of the bytes.
"""

from __future__ import annotations

import math
import os

from . import __version__
from .palette import build_palette
from .physics import ANALYTIC, SIMULATORS, lissajous_plan, wave_plan
from .prng import Rng
from .scene import SYSTEMS, resolve_params, validate_scene
from .themes import THEMES

DUR_MIN, DUR_MAX = 15.0, 45.0     # whole reel, seconds
SIM_MIN, SIM_MAX = 8.0, 34.0      # the simulation section alone

# Table sample rate per WALL second. Chaotic/fast systems get more; smooth
# sinusoidal ones get fewer samples because cubic interpolation covers them
# (see README: the size/quality tradeoff).
RATES = {
    "double_pendulum": 120,
    "orbit": 120,
    "pendulum_wave": 60,
    "spring": 60,
    "projectile": 60,
    "lorenz": 120,
    "spherical_pendulum": 120,
}

READOUTS = {
    "double_pendulum": ["theta1", "separation", "energy"],
    "pendulum_wave": ["pendulums", "periods", "cycle"],
    "orbit": ["bodies", "orbit_energy", "drift", "orbit_period"],
    "spring": ["zeta", "omega_n", "displacement"],
    "projectile": ["launch", "drag", "ranges", "slowmo"],
    "lorenz": ["lorenz_params", "lorenz_sep", "attractor"],
    "spherical_pendulum": ["tilt", "spin_rate", "lz_drift"],
    "wave": ["freqs", "beat", "wavelength"],
    "lissajous": ["ratio", "phase", "progress"],
}

MUSIC_MOODS = {
    #            tempo        mode intervals            density   character
    "ambient":   {"tempo": (64, 76),  "modes": [[0, 3, 5, 7, 10], [0, 2, 3, 5, 7, 9, 10]], "density": (0.25, 0.45)},
    "warm":      {"tempo": (72, 84),  "modes": [[0, 2, 4, 7, 9]],                          "density": (0.35, 0.55)},
    "soft":      {"tempo": (64, 76),  "modes": [[0, 2, 4, 7, 9], [0, 2, 4, 7, 11]],        "density": (0.25, 0.40)},
    "darksynth": {"tempo": (84, 98),  "modes": [[0, 2, 3, 5, 7, 8, 10]],                   "density": (0.45, 0.65)},
    "playful":   {"tempo": (90, 104), "modes": [[0, 2, 4, 7, 9]],                          "density": (0.50, 0.70)},
    "spacey":    {"tempo": (58, 70),  "modes": [[0, 2, 5, 7, 10]],                         "density": (0.15, 0.35)},
    "techy":     {"tempo": (80, 94),  "modes": [[0, 3, 5, 7, 10]],                         "density": (0.40, 0.60)},
}


def new_seed() -> int:
    return int.from_bytes(os.urandom(4), "big")


# ---------------------------------------------------------------- timing

def natural_seconds(system: str, p: dict) -> float:
    """Wall seconds the simulation section wants, derived from the scene's own
    period where it has one (a pendulum_wave that does not show a full re-sync
    is a broken pendulum_wave)."""
    if p.get("seconds", 0):
        return float(p["seconds"])
    if system == "pendulum_wave":
        return p["cycle"] * p["cycles"]
    if system == "wave":
        return wave_plan(p)["natural_period"] * p["cycles"]
    if system == "lissajous":
        return 18.0
    if system == "spring":
        return spring_seconds(p)
    return {"double_pendulum": 22.0, "orbit": 22.0, "projectile": 17.0,
            "lorenz": 24.0, "spherical_pendulum": 22.0}[system]


def spring_seconds(p: dict) -> float:
    """Wall seconds for a spring reel: long enough to *finish settling*, and no
    longer. A flat 20 s left the classic ζ=0.12 triptych motionless for most of
    the reel, because it is 99% decayed in about 8 s of physics.

    Decay rate is ζωₙ while underdamped; an overdamped oscillator crawls back on
    its slow root ωₙ(ζ − √(ζ²−1)). The slowest setup on screen sets the length.
    A driven oscillator never settles, so it gets a fixed window instead.
    """
    from .physics import spring_setups
    if p.get("drive_force"):
        return 18.0
    rates = []
    for s in spring_setups(p):
        z, wn = s["zeta"], s["wn"]
        if z <= 0:
            return 18.0                       # undamped: rings forever
        rates.append(z * wn if z <= 1.0 else wn * (z - math.sqrt(z * z - 1.0)))
    slowest = min(rates)
    settle = 4.6 / slowest                    # ~99% of the initial envelope
    return max(6.0, settle * 1.15) / max(p.get("time_scale", 1.0), 1e-6)


def plan_timeline(system: str, p: dict, rng: Rng) -> dict:
    title_dur = round(2.9 + rng.uniform(0.0, 0.4), 3)
    outro_dur = round(3.4 + rng.uniform(0.0, 0.5), 3)
    room = DUR_MAX - title_dur - outro_dur
    sim = natural_seconds(system, p)
    sim = max(SIM_MIN, min(sim, SIM_MAX, room))
    if title_dur + sim + outro_dur < DUR_MIN:
        sim = DUR_MIN - title_dur - outro_dur
    sim = round(sim, 3)
    return {"title_dur": title_dur, "sim_dur": sim, "outro_dur": outro_dur}


# ---------------------------------------------------------------- simulation

def build_sim(system: str, p: dict, wall_dur: float, rate: int | None = None) -> dict:
    """Run (or plan) the physics and return the spec's `sim` block."""
    if system in ANALYTIC:
        plan = ANALYTIC[system](p)
        sim_dur = plan["natural_period"] * p["cycles"]
        return {
            "kind": "analytic",
            "time_scale": round(sim_dur / wall_dur, 9),
            "sim_dur": round(sim_dur, 6),
            "plan": plan,
        }
    rate = rate or RATES[system]
    traj = SIMULATORS[system](p, wall_dur, rate)
    block = traj.to_spec()
    block["kind"] = "table"
    block["stats"] = _round_stats(traj.stats)
    return block


def _round_stats(stats: dict):
    def r(v):
        if isinstance(v, float):
            return round(v, 9)
        if isinstance(v, list):
            return [r(x) for x in v]
        if isinstance(v, dict):
            return {k: r(x) for k, x in v.items()}
        return v
    return r(stats)


# ---------------------------------------------------------------- music / bg

def _music_params(theme: dict, rng: Rng) -> dict:
    mood = rng.choice(theme["music_moods"])
    m = MUSIC_MOODS[mood]
    return {
        "mood": mood,
        "root": rng.rand_int(43, 55),                      # MIDI: G2..G3 region
        "mode": rng.choice(m["modes"]),
        "tempo": rng.rand_int(*m["tempo"]),
        "density": round(rng.uniform(*m["density"]), 3),
        "seed": rng.rand_int(1, 2**31 - 1),
        "enabled": True,
    }


def _bg_params(theme: dict, rng: Rng) -> dict:
    src = theme["bg"]
    out = {"style": src["style"], "vignette": src.get("vignette", 0.3)}
    for key, val in src.items():
        if key in ("style", "vignette"):
            continue
        if isinstance(val, tuple):
            if all(isinstance(v, int) for v in val):
                out[key] = rng.rand_int(val[0], val[1])
            else:
                out[key] = round(rng.uniform(*val), 4)
        else:
            out[key] = val
    return out


# ---------------------------------------------------------------- build

def build_spec(scene: dict, seed: int | None = None, theme: str | None = None,
               music: bool = True, rate: int | None = None) -> dict:
    errors = validate_scene(scene)
    if errors:
        raise ValueError("invalid scene:\n  " + "\n  ".join(errors))

    seed = new_seed() if seed is None else int(seed) & 0xFFFFFFFF
    rng = Rng(seed)

    theme_name = theme or rng.sub("theme").choice(list(THEMES))
    if theme_name not in THEMES:
        raise ValueError(f"unknown theme {theme_name!r} (have: {', '.join(THEMES)})")
    th = THEMES[theme_name]

    system = scene["system"]
    params = resolve_params(system, scene.get("params"))
    timeline = plan_timeline(system, params, rng.sub("timing"))
    sim = build_sim(system, params, timeline["sim_dur"], rate)
    duration = round(timeline["title_dur"] + timeline["sim_dur"] + timeline["outro_dur"], 3)

    return {
        "physicsreel": __version__,
        "seed": seed,
        "theme": theme_name,
        "system": system,
        "title": scene["title"],
        "takeaway": scene["takeaway"],
        "cta": scene.get("cta", ""),
        "kicker": scene.get("kicker", ""),
        "conserves": SYSTEMS[system]["conserves"],
        "params": params,
        "palette": build_palette(th["palette"], rng.sub("palette")),
        "fonts": {**rng.sub("fonts").choice(th["fonts"]), "title_case": th["title_case"]},
        "bg": _bg_params(th, rng.sub("bg")),
        "music": _music_params(th, rng.sub("music")) if music else {"enabled": False},
        "timeline": timeline,
        "readouts": list(READOUTS[system]),
        "sim": sim,
        "duration": duration,
    }


# ---------------------------------------------------------------- reference sampler

def sample_at(sim: dict, tau: float) -> list[float]:
    """Pure-python mirror of the engine's table sampler (Catmull-Rom, clamped
    at both ends). Tests pin the two together; the engine's `sampleAt` must
    stay identical to this."""
    data = sim["data"]
    n = sim["n"]
    if n == 1:
        return [c[0] for c in data]
    f = max(0.0, min(tau / sim["dt"], n - 1.0))
    i = int(math.floor(f))
    if i >= n - 1:
        return [c[n - 1] for c in data]
    u = f - i
    i0 = max(0, i - 1)
    i2 = min(n - 1, i + 1)
    i3 = min(n - 1, i + 2)
    out = []
    for c in data:
        p0, p1, p2, p3 = c[i0], c[i], c[i2], c[i3]
        out.append(0.5 * ((2 * p1)
                          + (-p0 + p2) * u
                          + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u * u
                          + (-p0 + 3 * p1 - 3 * p2 + p3) * u * u * u))
    return out
