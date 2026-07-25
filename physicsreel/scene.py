"""Scene model: the input JSON for one physics reel, validated thoroughly.

A *scene* is {"title", "system", "params": {...}, "takeaway"} plus an optional
"cta". Every system declares its parameters here — name, type, default, legal
range and a one-line meaning — so validation, `--params k=v` parsing, the
`systems` listing and the README table all come from one table.

Validation returns EVERY problem it finds (not just the first) with a path to
the offending field, so a bad scene is a one-round-trip fix.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

G = 9.80665


def _f(default, lo, hi, unit, desc):
    return {"type": "float", "default": default, "lo": lo, "hi": hi,
            "unit": unit, "desc": desc}


def _i(default, lo, hi, unit, desc):
    return {"type": "int", "default": default, "lo": lo, "hi": hi,
            "unit": unit, "desc": desc}


def _c(default, choices, desc):
    return {"type": "choice", "default": default, "choices": choices,
            "unit": "", "desc": desc}


SECONDS = _f(0.0, 0.0, 40.0, "s", "wall seconds of simulation (0 = derive from the physics)")

SYSTEMS: dict[str, dict] = {
    "double_pendulum": {
        "blurb": "two chaotic pendulums started 0.001 rad apart, diverging on camera",
        "conserves": "energy",
        "params": {
            "l1": _f(1.0, 0.05, 5.0, "m", "upper rod length"),
            "l2": _f(1.0, 0.05, 5.0, "m", "lower rod length"),
            "m1": _f(1.0, 0.01, 100.0, "kg", "upper bob mass"),
            "m2": _f(1.0, 0.01, 100.0, "kg", "lower bob mass"),
            "theta1_deg": _f(120.0, -180.0, 180.0, "deg", "upper rod start angle from straight down"),
            "theta2_deg": _f(-10.0, -180.0, 180.0, "deg", "lower rod start angle"),
            "delta": _f(1e-3, 0.0, 0.5, "rad", "angle the twin pendulum starts off by"),
            "g": _f(G, 0.1, 100.0, "m/s^2", "gravity"),
            "time_scale": _f(1.0, 0.05, 10.0, "x", "simulated seconds per wall second"),
            "seconds": SECONDS,
        },
    },
    "pendulum_wave": {
        "blurb": "N pendulums whose periods form an arithmetic sequence: waves, then re-sync",
        "conserves": "energy (each pendulum independently)",
        "params": {
            "n": _i(15, 4, 26, "", "number of pendulums"),
            "cycle": _f(24.0, 4.0, 90.0, "s", "time for the whole array to re-sync"),
            "base_swings": _i(26, 4, 90, "", "oscillations the LONGEST pendulum makes per cycle"),
            "amplitude_deg": _f(14.0, 0.5, 60.0, "deg", "release angle (all pendulums)"),
            "g": _f(G, 0.1, 100.0, "m/s^2", "gravity"),
            "cycles": _f(1.0, 0.25, 4.0, "", "re-sync cycles to show"),
            "seconds": SECONDS,
        },
    },
    "orbit": {
        "blurb": "gravitational two-body ellipse, or the Chenciner-Montgomery figure-eight",
        "conserves": "energy (symplectic velocity-Verlet)",
        "params": {
            "preset": _c("figure_eight", ["figure_eight", "two_body"],
                         "figure_eight = 3 equal masses on the famous orbit"),
            "eccentricity": _f(0.6, 0.0, 0.85, "", "two_body: orbital eccentricity"),
            "mass_ratio": _f(0.35, 0.001, 1.0, "", "two_body: secondary / primary mass"),
            "orbits": _f(3.2, 0.25, 12.0, "", "orbital periods to simulate"),
            "seconds": SECONDS,
        },
    },
    "spring": {
        "blurb": "damped/driven harmonic oscillator; under vs critical vs over damping",
        "conserves": "nothing — damping removes energy (that is the point)",
        "params": {
            "compare": _c("damping", ["damping", "single"],
                          "damping = under/critical/over side by side"),
            "m": _f(1.0, 0.01, 100.0, "kg", "mass"),
            "k": _f(20.0, 0.01, 5000.0, "N/m", "spring constant"),
            "zeta": _f(0.15, 0.0, 5.0, "", "damping ratio (compare=single only)"),
            "x0": _f(0.35, -2.0, 2.0, "m", "initial displacement"),
            "v0": _f(0.0, -20.0, 20.0, "m/s", "initial velocity"),
            "drive_force": _f(0.0, 0.0, 500.0, "N", "driving force amplitude"),
            "drive_omega": _f(0.0, 0.0, 200.0, "rad/s", "driving angular frequency"),
            "time_scale": _f(1.0, 0.05, 10.0, "x", "simulated seconds per wall second"),
            "seconds": SECONDS,
        },
    },
    "projectile": {
        "blurb": "vacuum vs quadratic air drag, two shots racing, apex and range marked",
        "conserves": "energy only in the vacuum shot; drag dissipates it",
        "params": {
            "v0": _f(32.0, 1.0, 500.0, "m/s", "muzzle speed"),
            "angle_deg": _f(48.0, 5.0, 85.0, "deg", "launch angle"),
            "drag_k": _f(0.012, 0.0, 1.0, "1/m", "quadratic drag coefficient (a = -k|v|v)"),
            "g": _f(G, 0.1, 100.0, "m/s^2", "gravity"),
            "seconds": SECONDS,
        },
    },
    "lorenz": {
        "blurb": "the Lorenz attractor in 3D, with a twin started 1e-5 away",
        "conserves": "nothing — it is dissipative; volumes contract onto the attractor",
        "params": {
            "sigma": _f(10.0, 0.1, 50.0, "", "Prandtl number σ"),
            "rho": _f(28.0, 0.1, 100.0, "", "Rayleigh number ρ (28 is the classic)"),
            "beta": _f(8.0 / 3.0, 0.05, 10.0, "", "geometric factor β"),
            "x0": _f(1.0, -30.0, 30.0, "", "initial x"),
            "y0": _f(1.0, -30.0, 30.0, "", "initial y"),
            "z0": _f(1.0, 0.0, 60.0, "", "initial z"),
            "delta": _f(1e-5, 0.0, 1.0, "", "how far the twin starts off in x"),
            "time_scale": _f(1.6, 0.05, 20.0, "x", "simulated seconds per wall second"),
            "seconds": SECONDS,
        },
    },
    "spherical_pendulum": {
        "blurb": "a pendulum free to swing in 3D — rosettes, not arcs",
        "conserves": "energy and vertical angular momentum Lz",
        "params": {
            "length": _f(1.0, 0.05, 5.0, "m", "rod length"),
            "theta_deg": _f(55.0, 5.0, 160.0, "deg", "tilt from straight down"),
            "spin": _f(1.9, -12.0, 12.0, "rad/s", "initial azimuthal rate φ̇"),
            "g": _f(G, 0.1, 100.0, "m/s^2", "gravity"),
            "time_scale": _f(1.0, 0.05, 10.0, "x", "simulated seconds per wall second"),
            "seconds": SECONDS,
        },
    },
    "wave": {
        "blurb": "1D superposition: interference, standing waves or beats",
        "conserves": "closed form (superposition), evaluated directly",
        "params": {
            "kind": _c("beats", ["beats", "standing", "interference"], "which superposition"),
            "f1": _f(1.0, 0.02, 20.0, "Hz", "frequency of component 1"),
            "f2": _f(1.15, 0.02, 20.0, "Hz", "frequency of component 2"),
            "wavelength1": _f(4.0, 0.1, 100.0, "m", "wavelength of component 1"),
            "wavelength2": _f(3.2, 0.1, 100.0, "m", "wavelength of component 2"),
            "amplitude": _f(1.0, 0.01, 10.0, "m", "amplitude of each component"),
            "span": _f(12.0, 1.0, 200.0, "m", "width of the window in x"),
            "cycles": _f(3.0, 0.5, 20.0, "", "beat/period cycles to show"),
            "seconds": SECONDS,
        },
    },
    "lissajous": {
        "blurb": "x = A sin(at + d), y = B sin(bt) — a closed figure drawn progressively",
        "conserves": "closed form (parametric), evaluated directly",
        "params": {
            "a": _i(3, 1, 12, "", "x frequency multiplier"),
            "b": _i(2, 1, 12, "", "y frequency multiplier"),
            "delta_deg": _f(90.0, 0.0, 360.0, "deg", "phase offset on x"),
            "A": _f(1.0, 0.1, 10.0, "", "x amplitude"),
            "B": _f(1.0, 0.1, 10.0, "", "y amplitude"),
            "cycles": _f(2.0, 0.5, 8.0, "", "closed traversals to draw"),
            "seconds": SECONDS,
        },
    },
}

SYSTEM_NAMES = tuple(SYSTEMS)
MAX_TEXT = 200


def defaults(system: str) -> dict:
    return {k: v["default"] for k, v in SYSTEMS[system]["params"].items()}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _validate_params(system: str, params: dict, errors: list[str]) -> None:
    spec = SYSTEMS[system]["params"]
    for key in params:
        if key not in spec:
            near = ", ".join(sorted(spec))
            errors.append(f"params.{key} is not a parameter of {system} — valid: {near}")
    for key, meta in spec.items():
        if key not in params:
            continue
        v = params[key]
        where = f"params.{key}"
        if meta["type"] == "choice":
            if v not in meta["choices"]:
                errors.append(f"{where} {v!r} must be one of: {', '.join(meta['choices'])}")
            continue
        if not _num(v):
            errors.append(f"{where} must be a finite number (got {v!r}) — {meta['desc']}")
            continue
        if meta["type"] == "int" and float(v) != int(v):
            errors.append(f"{where} must be a whole number (got {v!r}) — {meta['desc']}")
            continue
        if not (meta["lo"] <= v <= meta["hi"]):
            unit = f" {meta['unit']}" if meta["unit"] else ""
            errors.append(f"{where} = {v}{unit} is outside {meta['lo']}..{meta['hi']}"
                          f"{unit} — {meta['desc']}")


def _validate_cross(system: str, p: dict, errors: list[str]) -> None:
    """Constraints a single parameter range cannot express."""
    if system == "pendulum_wave":
        n = p.get("n", 0)
        base = p.get("base_swings", 0)
        cycle = p.get("cycle", 0.0)
        if _num(n) and _num(base) and _num(cycle) and cycle > 0:
            fastest = cycle / (base + n - 1)
            if fastest < 0.12:
                errors.append(
                    f"params: cycle={cycle}s over base_swings={base}+{int(n)} pendulums makes the "
                    f"shortest period {fastest:.3f}s — too fast to read; raise cycle or lower "
                    "base_swings/n")
    if system == "wave":
        if p.get("kind") == "beats" and _num(p.get("f1")) and _num(p.get("f2")):
            if abs(p["f1"] - p["f2"]) < 1e-6:
                errors.append("params.f1 and params.f2 are equal — beats need two different "
                              "frequencies")
            elif abs(p["f1"] - p["f2"]) > 0.5 * max(p["f1"], p["f2"]):
                errors.append(f"params.f1={p['f1']} and f2={p['f2']} differ by more than 50% — "
                              "that is not a beat, it is two unrelated tones")
    if system == "spring":
        if p.get("compare") == "single" and _num(p.get("zeta")) and p.get("zeta") == 0 \
                and not p.get("drive_force"):
            pass  # undamped free oscillation is legal (and a nice control)
        if _num(p.get("x0")) and _num(p.get("v0")) and p.get("x0") == 0 and p.get("v0") == 0 \
                and not p.get("drive_force"):
            errors.append("params: x0, v0 and drive_force are all zero — nothing would move")
    if system == "spherical_pendulum":
        # theta -> 0 is the coordinate singularity of the spherical frame (phi
        # is undefined straight down), not a physical limit.
        if _num(p.get("theta_deg")) and p["theta_deg"] < 5.0:
            errors.append("params.theta_deg below 5 deg sits on the coordinate "
                          "singularity of the spherical frame — tilt it further")
    if system == "lorenz":
        if _num(p.get("rho")) and p["rho"] <= 1.0:
            errors.append(f"params.rho={p['rho']} is at or below 1 — the origin is "
                          "stable there and the trajectory just decays to a point; "
                          "the attractor needs rho > 24.74")
    if system == "lissajous":
        a, b = p.get("a"), p.get("b")
        if _num(a) and _num(b) and int(a) == int(b) and p.get("delta_deg") in (0, 180, 360):
            errors.append(f"params: a == b with delta_deg={p['delta_deg']} degenerates to a "
                          "straight line — change the ratio or the phase")


def _text_errors(scene: dict, errors: list[str]) -> None:
    for field, why in (("title", "the title card line"),
                       ("takeaway", "the outro card line")):
        v = scene.get(field)
        if not isinstance(v, str) or not v.strip():
            errors.append(f"scene.{field} must be a non-empty string ({why})")
        elif len(v) > MAX_TEXT:
            errors.append(f"scene.{field} is {len(v)} chars — {MAX_TEXT} max fits a portrait card")
    for field in ("cta", "kicker"):
        if field in scene and not isinstance(scene[field], str):
            errors.append(f"scene.{field} must be a string")


def validate_scene(scene: dict) -> list[str]:
    if not isinstance(scene, dict):
        return ["scene must be a JSON object"]
    errors: list[str] = []
    _text_errors(scene, errors)
    system = scene.get("system")
    if system not in SYSTEMS:
        errors.append(f"scene.system {system!r} not one of {list(SYSTEM_NAMES)}")
    params = scene.get("params", {})
    if not isinstance(params, dict):
        errors.append("scene.params must be an object (system parameters, all optional)")
    elif system in SYSTEMS:
        _validate_params(system, params, errors)
        if not errors:
            _validate_cross(system, {**defaults(system), **params}, errors)
    return errors


def resolve_params(system: str, params: dict | None) -> dict:
    """Defaults merged with the scene's overrides, ints coerced to int."""
    out = defaults(system)
    for k, v in (params or {}).items():
        if k in out:
            out[k] = int(v) if SYSTEMS[system]["params"][k]["type"] == "int" else v
    for k, meta in SYSTEMS[system]["params"].items():
        if meta["type"] == "float":
            out[k] = float(out[k])
        elif meta["type"] == "int":
            out[k] = int(out[k])
    return out


def parse_params(system: str, text: str) -> dict:
    """`--params k=v,k=v` → a params dict, typed per the system's table."""
    out: dict = {}
    if not text:
        return out
    spec = SYSTEMS[system]["params"]
    for chunk in text.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            raise ValueError(f"--params entry {chunk!r} is not k=v")
        k, v = chunk.split("=", 1)
        k, v = k.strip(), v.strip()
        if k not in spec:
            raise ValueError(f"unknown param {k!r} for {system} — valid: {', '.join(sorted(spec))}")
        meta = spec[k]
        if meta["type"] == "choice":
            out[k] = v
        elif meta["type"] == "int":
            try:
                out[k] = int(v, 0)
            except ValueError:
                raise ValueError(f"param {k}={v!r} must be a whole number") from None
        else:
            try:
                out[k] = float(v)
            except ValueError:
                raise ValueError(f"param {k}={v!r} must be a number") from None
    return out


def load_scene(path: str | Path) -> dict:
    path = Path(path)
    scene = json.loads(path.read_text(encoding="utf-8"))
    errors = validate_scene(scene)
    if errors:
        raise ValueError(f"invalid scene {path.name}:\n  " + "\n  ".join(errors))
    return scene


def describe_systems() -> list[tuple[str, str]]:
    return [(name, meta["blurb"]) for name, meta in SYSTEMS.items()]
