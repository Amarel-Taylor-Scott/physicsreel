"""physicsreel CLI.

  physicsreel systems                              list simulations
  physicsreel themes                               list visual engines
  physicsreel generate --system double_pendulum    seeded reel → HTML (+spec.json)
  physicsreel generate --system orbit --params preset=two_body,orbits=2.5
  physicsreel generate --scene scene.json --theme cosmos --seed 7
  physicsreel demo                                 one reel per system
  physicsreel record out/reel.html                 reel → MP4 (needs playwright)
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from . import __version__
from .render import write_reel
from .scene import (SYSTEMS, describe_systems, load_scene, parse_params,
                    validate_scene)
from .spec import build_spec, new_seed
from .themes import THEMES

PLAYWRIGHT_VENV = Path("/home/username/code_projects/repos/image_gen_v1/.venv/bin/python")
EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"

# Used when --system is given with no scene file: a sensible headline and
# takeaway per system so the CLI is useful with one flag.
BLURB_TEXT = {
    "double_pendulum": ("Chaos, in one pendulum",
                        "Two pendulums, a thousandth of a radian apart. That is all it takes."),
    "pendulum_wave": ("Fifteen pendulums, one wave",
                      "Nothing is connected. The pattern is just arithmetic in the periods."),
    "orbit": ("Three bodies, one impossible orbit",
              "Three equal masses chasing each other along a single figure-eight."),
    "spring": ("Under, critical, over",
               "Same spring, three dampings — only one stops without overshooting."),
    "projectile": ("Air resistance is not a rounding error",
                   "Same launch, half the range once the air pushes back."),
    "wave": ("Two waves, one beat",
             "Close frequencies do not blur — they pulse."),
    "lissajous": ("Two oscillations, one figure",
                  "A whole-number frequency ratio closes the curve. Anything else never does."),
}


def _parse_seed(s):
    if s is None or s == "auto":
        return None
    return int(s, 0) & 0xFFFFFFFF


def _theme_arg(s):
    if s in (None, "auto"):
        return None
    if s not in THEMES:
        sys.exit(f"unknown theme {s!r} — have: {', '.join(THEMES)}")
    return s


def scene_for_system(system: str, params_text: str | None = None) -> dict:
    if system not in SYSTEMS:
        sys.exit(f"unknown system {system!r} — have: {', '.join(SYSTEMS)}")
    title, takeaway = BLURB_TEXT[system]
    try:
        params = parse_params(system, params_text or "")
    except ValueError as e:
        sys.exit(f"✗ {e}")
    return {"title": title, "takeaway": takeaway, "system": system,
            "params": params, "cta": "follow for more physics"}


def _generate_one(scene, out_dir, seed=None, theme=None, name=None,
                  music=True, rate=None, quiet=False):
    errors = validate_scene(scene)
    if errors:
        sys.exit("✗ invalid scene:\n  " + "\n  ".join(errors))
    seed = new_seed() if seed is None else seed
    spec = build_spec(scene, seed=seed, theme=theme, music=music, rate=rate)
    name = name or f"{spec['system']}-{spec['theme']}-{seed}"
    out = write_reel(spec, out_dir, name)
    if not quiet:
        sim = spec["sim"]
        shape = (f"table {len(sim['cols'])}×{sim['n']}" if sim["kind"] == "table"
                 else "closed form")
        print(f"✓ {out['html']}")
        print(f"  system={spec['system']} theme={spec['theme']} seed={seed} "
              f"duration={spec['duration']:.1f}s  {shape}")
    return out, spec


def cmd_generate(args):
    if args.scene:
        try:
            scene = load_scene(args.scene)
        except ValueError as e:
            sys.exit(f"✗ {e}")
        if args.params:
            sys.exit("✗ --params applies to --system; put parameters in the scene JSON instead")
    elif args.system:
        scene = scene_for_system(args.system, args.params)
    else:
        sys.exit("✗ pass --scene FILE or --system NAME "
                 f"({', '.join(SYSTEMS)})")
    out, spec = _generate_one(scene, args.out, seed=_parse_seed(args.seed),
                              theme=_theme_arg(args.theme), name=args.name,
                              music=not args.no_music, rate=args.rate)
    print("  view:   open in a browser (tap to play)")
    print(f"  record: physicsreel record {out['html']}")


def cmd_demo(args):
    """One reel per system. Uses examples/*.json where present so the demo
    exercises the real scene files, and falls back to the built-in blurbs."""
    base = _parse_seed(args.seed)
    base = new_seed() if base is None else base
    themes = list(THEMES)
    forced = _theme_arg(args.theme)
    for i, system in enumerate(SYSTEMS):
        example = EXAMPLES_DIR / f"{system}.json"
        if example.exists():
            try:
                scene = load_scene(example)
            except ValueError as e:
                sys.exit(f"✗ {e}")
        else:
            scene = scene_for_system(system)
        _generate_one(scene, args.out, seed=(base + i * 7919) & 0xFFFFFFFF,
                      theme=forced or themes[i % len(themes)],
                      music=not args.no_music,
                      name=f"{system}-{forced or themes[i % len(themes)]}")


def cmd_systems(_args):
    for name, blurb in describe_systems():
        print(f"{name:16s} {blurb}")
        print(f"{'':16s} conserves: {SYSTEMS[name]['conserves']}")


def cmd_params(args):
    system = args.system
    if system not in SYSTEMS:
        sys.exit(f"unknown system {system!r} — have: {', '.join(SYSTEMS)}")
    print(f"{system} — {SYSTEMS[system]['blurb']}")
    for key, meta in SYSTEMS[system]["params"].items():
        if meta["type"] == "choice":
            rng = " | ".join(meta["choices"])
        else:
            unit = f" {meta['unit']}" if meta["unit"] else ""
            rng = f"{meta['lo']}..{meta['hi']}{unit}"
        print(f"  {key:15s} default={str(meta['default']):<14s} {rng}")
        print(f"  {'':15s} {meta['desc']}")


def cmd_themes(_args):
    for name, th in THEMES.items():
        print(f"{name:8s} {th['label']:14s} — {th['tagline']}")


def _record(argv):
    try:
        import playwright  # noqa: F401
        from . import record
        record.main(argv)
        return
    except ImportError:
        pass
    if PLAYWRIGHT_VENV.exists():
        script = Path(__file__).parent / "record.py"
        r = subprocess.run([str(PLAYWRIGHT_VENV), str(script), *argv])
        if r.returncode != 0:
            sys.exit(r.returncode)
        return
    sys.exit("✗ playwright not available — install it, or run under a venv that has it")


def cmd_record(args):
    _record(args.rest)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="physicsreel", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"physicsreel {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="scene → self-contained HTML reel")
    g.add_argument("--scene", help="scene JSON file")
    g.add_argument("--system", help=f"built-in system: {', '.join(SYSTEMS)}")
    g.add_argument("--params", help="k=v,k=v overrides (with --system)")
    g.add_argument("--theme", default="auto", help=f"auto | {' | '.join(THEMES)}")
    g.add_argument("--seed", default="auto", help="'auto' or an integer (hex ok)")
    g.add_argument("--rate", type=int, help="trajectory samples per wall second (override)")
    g.add_argument("--no-music", action="store_true")
    g.add_argument("--out", default="out")
    g.add_argument("--name", help="output base name (default system-theme-seed)")
    g.set_defaults(fn=cmd_generate)

    d = sub.add_parser("demo", help="one reel per system")
    d.add_argument("--theme", default="auto", help="force one theme (default: cycle)")
    d.add_argument("--seed", default="auto")
    d.add_argument("--no-music", action="store_true")
    d.add_argument("--out", default="out/demo")
    d.set_defaults(fn=cmd_demo)

    sub.add_parser("systems", help="list simulations").set_defaults(fn=cmd_systems)

    pp = sub.add_parser("params", help="show one system's parameters")
    pp.add_argument("system")
    pp.set_defaults(fn=cmd_params)

    sub.add_parser("themes", help="list visual engines").set_defaults(fn=cmd_themes)

    rec = sub.add_parser("record", help="reel HTML → MP4 (see record.py --help)")
    rec.add_argument("rest", nargs=argparse.REMAINDER)
    rec.set_defaults(fn=cmd_record)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
