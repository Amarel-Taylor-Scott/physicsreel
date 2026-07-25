# physicsreel

Deterministic **physics-simulation reels**: one scene in, one self-contained HTML
out, social-ready MP4 from the bundled recorder. Portrait 1080×1920, everything
drawn on a single `<canvas>` — a double pendulum diverging from its twin, fifteen
pendulums dephasing into a travelling wave, three bodies on the figure-eight
orbit — framed by a title card, live physical readouts and a takeaway.

No AI at render time and no frame-by-frame authoring. You give it a system and a
seed; the physics decides what happens.

## Quick start

```bash
# 1. Make a reel (no dependencies — stdlib only)
python3 -m physicsreel generate --system double_pendulum --theme lab --seed 42
# → out/double_pendulum-lab-42.html  (open it in a browser)  + .spec.json

# 2. Record it to MP4 (needs playwright; ffmpeg is auto-discovered)
python3 -m physicsreel record out/double_pendulum-lab-42.html
# → 1080x1920 @30fps, with a generated soundtrack
```

More:

```bash
python3 -m physicsreel systems                    # the nine simulations
python3 -m physicsreel params double_pendulum     # one system's parameters
python3 -m physicsreel themes                     # the four visual engines
python3 -m physicsreel demo --seed 42             # one reel per system
python3 -m physicsreel generate --system orbit --params preset=two_body,orbits=2.5
python3 -m physicsreel generate --scene examples/wave.json --theme cosmos
```

## The nine systems

| system | what you see | conserves |
|---|---|---|
| `double_pendulum` | two chaotic pendulums started 0.001 rad apart, diverging on camera | energy |
| `pendulum_wave` | N pendulums whose periods form an arithmetic sequence: waves, then re-sync | energy, each independently |
| `orbit` | gravitational two-body ellipse, or the Chenciner–Montgomery figure-eight | energy (symplectic) |
| `spring` | damped oscillator: under vs critical vs over, with the displacement graph | **nothing** — damping removes it |
| `projectile` | vacuum vs quadratic air drag, two shots racing, apex and range marked | only the vacuum shot |
| `lorenz` | **3D** — the Lorenz attractor drawing itself, with a twin started 1e-5 away | nothing: it is dissipative |
| `spherical_pendulum` | **3D** — a pendulum swinging in three dimensions, tracing a precessing rosette | energy *and* vertical angular momentum Lz |
| `wave` | 1D superposition: beats, standing waves or interference | closed form |
| `lissajous` | x = A·sin(at+δ), y = B·sin(bt) drawn progressively | closed form |

Each reel prints what it does *not* conserve, too. A damped spring that claimed
to conserve energy would be teaching something false.

## Scenes

A scene is a small JSON file. Every parameter is optional — `physicsreel params
<system>` lists the defaults, ranges and meanings.

```json
{
  "title": "A thousandth of a radian",
  "kicker": "deterministic chaos",
  "system": "double_pendulum",
  "params": { "theta1_deg": 125.0, "delta": 0.001, "time_scale": 0.55 },
  "takeaway": "Both pendulums obey the same equations, started 0.001 rad apart. Determinism does not mean predictability.",
  "cta": "follow for more physics"
}
```

Validation reports **every** problem at once, with the range and the meaning of
the offending field, and it catches things a range check cannot — a pendulum
array tuned too fast to read, "beats" whose two frequencies are nowhere near
each other, a spring with nothing to make it move, a Lissajous ratio that
degenerates to a straight line.

## Why the physics runs in Python

The house rule across these repos is that every frame must be a **pure function
of `t`**: that is what makes seeking exact and `?fixedstep=1` recording
deterministic. Physics is integrated, not closed-form, so it cannot obey that
rule in the browser.

So it doesn't run there. `spec.py` integrates the system at generate time on a
fixed grid — RK4 for the general systems, velocity-Verlet for the gravitational
ones, where bounded energy error matters more than local accuracy — and samples
the state into a **trajectory table** shipped inside the spec. The engine only
interpolates that table (Catmull-Rom, clamped). Consequences:

- Seeking to 14.3 s renders identically whether you played there or jumped.
- The same seed produces the same reel on any machine, frame for frame.
- **Motion trails are free and exact**, because the whole future and past of the
  trajectory is already known — the engine just samples backwards in time.
- `spec.sample_at` is a Python mirror of the engine's `sampleAt`, and
  `tests/test_sampler.py` pulls the real function out of `engine.js`, runs it
  under node against a real table, and asserts they agree to 1e-12.

Cost: bytes. A 25 s double-pendulum reel is ~133 KB of HTML, a 15-pendulum wave
~251 KB, and the closed-form systems (`wave`, `lissajous`) ship parameters
instead of a table at ~60 KB. Samples are rounded and only the columns the
renderer needs are stored. `--rate` trades size against temporal resolution;
smooth sinusoidal systems get fewer samples because the interpolation covers
them.

Reel length is derived from the physics, not a constant. A `pendulum_wave` runs
exactly one re-sync cycle. A `spring` runs until it has **finished settling** —
4.6/ζωₙ, on the slowest setup on screen — because a flat 20 s left the classic
ζ=0.12 triptych motionless for most of the reel.

## 3D without a 3D library

`lorenz` and `spherical_pendulum` are genuinely three-dimensional, rendered by a
perspective camera written by hand in `engine.js`. There is no three.js and no
WebGL: the output HTML has to stay self-contained, and a hand-rolled camera also
stays a pure function of `t`, so a seek lands on the exact same view.

- The camera orbits (or **sweeps**, via `osc`) as a function of `t`. Sweeping
  matters: some scenes have a canonical view that a full orbit destroys — the
  Lorenz butterfly collapses to a line edge-on — so it rocks ±0.22 rad around
  the x–z plane instead, which keeps both wings open while still giving parallax.
- Depth is returned with every projected point and used for **fog and line
  weight** rather than a z-buffer. These scenes are thin curves and wireframes,
  where depth cueing reads more clearly than true occlusion.
- The path is drawn by walking the **table rows directly** rather than
  resampling — the samples *are* the curve — so an attractor accumulates its
  full history at ~1500 segments a frame without cost.
- A wireframe bounding box (Lorenz) and a wire sphere plus ground track
  (spherical pendulum) give the eye something rigid to read the rotation
  against. The pendulum's ground track is also the clearest view of the rosette.

## Themes

| theme | look |
|---|---|
| `lab` | near-black bench, fine graph paper, electric traces |
| `slate` | deep jewel field, dot lattice, luminous bodies |
| `chalk` | warm stock, engineering squares, editorial ink |
| `cosmos` | interstellar black, sparse starfield, warm stellar accent |

A theme fixes the family; the seed picks the palette (with hard WCAG contrast
floors, tested across 200 seeds per recipe), the type pairing, the background
parameters and the soundtrack's key, mode and tempo. The physics never varies
with the seed — only the look does, and a test pins that down.

## Recording

`physicsreel record` has two modes:

- **`--mode frames` (default)** — offline frame-stepping (`?fixedstep=1` +
  `__tick(dt)`): deterministic, judder-free, assembled at perfect CFR, with
  audio captured in a lightweight realtime pass and muxed in. Use this for
  anything you post.
- **`--mode av`** — realtime capture through MediaRecorder. Faster drafts.

QA stills: `--shots "1.6,9,20"`. Sizes: `portrait` (default), `square`,
`landscape`, or any `WxH`.

## Verifying

```bash
python3 -m pytest tests/ -q     # 140 tests
node --check physicsreel/engine.js
```

The tests that matter are the physics ones: the exact pendulum period round-trips
through `T = 4√(L/g)·K(sin²(θ₀/2))`; the undamped double pendulum holds energy to
better than 1e-6 relative; the figure-eight closes and stays bounded; the vacuum
range matches `v²sin(2θ)/g`; a damped oscillator stays inside `x₀e^(−ζωₙt)`.

Several come in pairs, because a passing assertion alone can be vacuous — the
chaos test is matched by a small-angle control that must *not* diverge, the
"critical damping does not overshoot" test by an underdamped one that must, and
the drag test by a `k=0` case that must reproduce the vacuum shot exactly.

Console-clean is not the same as correct: render stills and look at them. That
pass caught a pendulum array swinging off the canvas, and a beat envelope drawn
with a spurious x-dependence.

## Sibling frameworks

Same architecture, different format — a seeded Python spec, one self-contained
HTML drawn entirely on a `<canvas>`, and the same harness contract, so any of
these repos' recorders can drive any other's output:

- [`slidesmith`](../slidesmith) — slideshow decks: hooks, lists, stats, quotes, memes, headlines, chart replays
- [`kinetype`](../kinetype) — kinetic-typography reels, one line per beat
- [`datareel`](../datareel) — animated data stories: bar races, line draws, counters, leaderboards
- [`quizreel`](../quizreel) — quiz shorts: question → countdown ring → reveal

MIT © 2026 Amarel Taylor-Scott
