# CLAUDE.md — agent notes for physicsreel

Purpose: deterministic physics-simulation reels → one self-contained HTML each →
social MP4 via the bundled recorder. Sibling of `../datareel`, `../slidesmith`
and `../web_animation` (same harness contract and recording technique — read
those repos' CLAUDE.md for the recording war stories; they all apply here).

## Hard conventions

- **The physics runs in Python, never in the browser.** `spec.build_sim`
  integrates on a fixed grid (RK4 generally; velocity-Verlet for gravitational
  systems, where bounded energy error beats local accuracy) and ships a sampled
  **trajectory table** in `spec.sim`. The engine only interpolates it. Moving
  integration into JS would break exact seeking and deterministic recording —
  don't.
- `spec.sample_at` (Python) and `sampleAt` (engine.js) are the same Catmull-Rom
  sampler, clamped at both ends. `tests/test_sampler.py` extracts the JS
  function and runs it under node against a real table. **Change both or
  neither.**
- **Everything visible is drawn on the single `<canvas>`** — readouts, labels,
  grain. DOM is only boot/HUD chrome, which `?hud=0` hides and canvas capture
  never sees. Never put content in DOM.
- The generated HTML honors the harness contract: `?autostart/?seed/?hud/
  ?fixedstep/?loop/?music/?t`, `__start/__READY__/__FATAL__/__tick/__seek/
  __DURATION__`.
- All motion is a **pure function of t**. Trails are drawn by sampling the table
  *backwards* in time rather than by accumulating state — keep it that way.
- **The physics must not depend on the seed.** The seed picks palette, fonts,
  background and music only; `tests/test_spec.py` pins this. A reel whose
  trajectory changed with its colour scheme would be lying.
- **Say what is not conserved.** `SYSTEMS[...]["conserves"]` is rendered on
  screen; the damped spring says "nothing — damping removes energy". Never let a
  dissipative system imply conservation.
- Reel length is derived from the physics: one full re-sync cycle for
  `pendulum_wave`, settling time (4.6/ζωₙ on the slowest setup) for `spring`.
  If you add a system, give it a natural duration in `spec.natural_seconds`.
- Palettes keep the contrast floors (`tests/test_spec.py`): ink ≥ 6.5:1,
  dim ≥ 3.4:1, accents and every `series` colour ≥ 2.6:1, for EVERY seed. New
  recipes go through `_finish()`.
- `render.py` escapes every `<` in the spec JSON as the six-char sequence
  backslash-u003c (blocks `</script>` breakout). The only allowed external URL
  in output HTML is Google Fonts.
- Adding a system means: an entry in `scene.SYSTEMS` (params with ranges, units
  and a one-line meaning — the CLI, validation and README table all read it), a
  simulator in `physics.SIMULATORS` (or `ANALYTIC`), a rate in `spec.RATES`,
  readout keys in `spec.READOUTS` **with matching `case` branches in the
  engine's `readoutFor`**, a renderer in the engine's `RENDERERS`, an
  `examples/<system>.json`, and a correctness test. `tests/test_spec.py` fails
  loudly if any of those are missing.
- Uppercase readout labels with `asciiUpper`, not `toUpperCase()`: `'ζ'` becomes
  a Greek capital that reads as a Latin Z, and `'ω'` becomes `Ω`, which changes
  the quantity being named.
- Python side is stdlib-only (`math` is enough for RK4 — no numpy, even though
  it is installed). Only `record.py` needs playwright, imported lazily; it must
  keep working as a standalone script. It is vendored from slidesmith — prefer
  porting fixes over diverging.

## 3D scenes

`makeCam` is a hand-written perspective camera (no library — the HTML must stay
self-contained). Conventions: world z is up, yaw turns about z, pitch tilts
after that, and the projection returns `[sx, sy, depth, f]` so callers can fog
by `f` instead of z-buffering. Prefer `osc` (a bounded sweep) over a full orbit
whenever a scene has a canonical view — a full turn takes the Lorenz butterfly
edge-on, where it reads as a line. Draw long paths with `drawPath3`, which walks
table rows directly; `drawTrail3` resamples and is only worth it for short
windows.

## Environment facts (this host)

- Playwright lives in `/home/username/code_projects/repos/image_gen_v1/.venv` and
  drives system `google-chrome`. No system ffmpeg; playwright's bundled ffmpeg
  is WEBM-ONLY (no libx264/aac/mp4). The full build is
  `~/.local/share/aidr-tools/ffmpeg` (imageio_ffmpeg v7.0.2) — `record.py`
  capability-probes candidates and picks it automatically.
- One Chrome at a time — host RAM is tight (root CLAUDE.md / memory).
- Realtime (`--mode av`) capture can judder under load; masters go through
  `--mode frames` (offline stepping + audio-pass mux).
- This repo only WRITES files. Posting goes through the guardrailed pipelines
  elsewhere; never wire posting in here.

## Verifying work (always, before declaring a change done)

```bash
python3 -m pytest tests/ -q            # 140 tests
node --check physicsreel/engine.js
python3 -m physicsreel demo --seed 42 --out out/demo
PY=/home/username/code_projects/repos/image_gen_v1/.venv/bin/python
$PY physicsreel/record.py out/demo/double_pendulum-lab.html --shots "9,18"
```

Then LOOK at the shots (Read tool). Console clean ≠ looks right — the first QA
pass on this repo found a pendulum array swinging clean off the canvas, a beat
envelope drawn with a spurious x-dependence (it should be a function of time
only), readout rows colliding, and every system framed at under half the
available area. None of that was visible to the test suite.

Good shot times: mid-simulation and late (for `double_pendulum` the twins are
still overlapping early — the divergence is the late shot), plus one full
`record` (mean_volume ≈ -90 dB means the soundtrack broke).
