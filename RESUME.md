# RESUME — physicsreel — deterministic physics-simulation reels

**Status: incomplete. The Python computation core is built and verified; the
rendering half is not written.**

This repo was being built by a background agent that was terminated partway
through by an account **monthly spend limit**, not by any technical failure.
The work below is committed so it cannot be lost. Everything still needed is
listed, in order.

## What is here and verified

- `physics.py` — **verified working.** 5 simulators: `double_pendulum`,
  `pendulum_wave`, `orbit`, `projectile`, `spring`. RK4 for general systems,
  velocity-Verlet for gravitational ones, with honest energy-drift statistics
  tracked across the whole integration (`_Drift`).
- `spec.py`, `scene.py`, `themes.py`, `palette.py`, `prng.py`
- `record.py` (vendored recorder)

### Verification actually run

Ran directly in a REPL (25 s reel, 120 Hz sampling, default double pendulum):

- energy drift **1.24e-08 relative** over the full integration (RK4, h=0.00049 s)
- chaos is real: two pendulums started **1e-3 rad** apart diverge to a
  **2.596 rad** max separation — a 2596x growth, which is the money shot
- trajectory table: 4 columns x 3001 samples, as designed

## What is missing

- `engine.js` — the canvas renderer (the big one, ~900-1200 lines). Model it on
  `../datareel/datareel/engine.js`: same layout helpers, chrome, transitions.
- `template.html` — boot/HUD chrome. Copy `../datareel/datareel/template.html`
  nearly verbatim.
- `render.py` — spec → self-contained HTML. Copy `../datareel/datareel/render.py`
  and adapt; it MUST keep the `<` → `\u003c` escaping and the
  Google-Fonts-only external-URL rule.
- `cli.py` (+ `__main__.py` where absent) — mirror `../datareel/datareel/cli.py`.
- `tests/` — the correctness tests named in the brief, plus palette contrast
  floors (≥200 seeds), spec determinism, render escaping, PRNG parity.
- `examples/*.json`, `README.md`, `pyproject.toml` where absent.

## How to resume

Read `../datareel` first — it is the closest complete sibling and the intended
model for the missing files. The house architecture is: seeded stdlib-only
Python spec → one self-contained HTML that draws everything on a single
`<canvas>` → MP4 via the vendored `record.py`, all honoring the shared harness
contract (`?autostart/?seed/?hud/?fixedstep/?loop/?music/?t`,
`__start/__READY__/__FATAL__/__tick/__seek/__DURATION__`).

Because this domain is stateful, motion stays a pure function of `t` by
**precomputing in Python** and shipping the trajectory/event table in the spec;
the JS engine only indexes into it. Do not move integration or algorithm state
into JS — that breaks exact seeking and deterministic recording.

Before declaring any of this done, render stills with
`record.py --shots` and LOOK at them. A green test suite has already been shown
to coexist with invisible and colliding elements in this family of repos.
