"""physicsreel — deterministic physics-simulation reels.

Seeded scene + theme → one self-contained HTML that draws a real simulation on a
single `<canvas>` → social MP4 via the bundled recorder.

The physics is integrated in Python at generate time and shipped as a sampled
trajectory table, so every frame stays a pure function of `t`: seeks are exact,
`?fixedstep=1` recording is deterministic, and the same seed reproduces the same
reel on any machine.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
