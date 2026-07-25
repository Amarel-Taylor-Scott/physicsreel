"""The Python reference sampler and the engine's `sampleAt` must agree exactly.

`spec.sample_at` documents itself as a mirror of the JS. That claim is worthless
unless something checks it, so this pulls the real function out of engine.js,
runs it under node against the real trajectory table, and compares.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from physicsreel.scene import resolve_params
from physicsreel.spec import build_sim, sample_at

ENGINE = Path(__file__).resolve().parent.parent / "physicsreel" / "engine.js"
NODE = shutil.which("node")


def extract_fn(src: str, name: str) -> str:
    """Slice out one top-level `function name(...) { ... }` by brace matching."""
    start = src.index(f"function {name}(")
    i = src.index("{", start)
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[start:j + 1]
    raise AssertionError(f"unbalanced braces extracting {name}")


def test_sampler_exists_and_is_extractable():
    fn = extract_fn(ENGINE.read_text(encoding="utf-8"), "sampleAt")
    assert "Catmull-Rom" in fn or "0.5 * ((2 * p1)" in fn


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_engine_sampler_matches_python_reference():
    sim = build_sim("double_pendulum", resolve_params("double_pendulum", {}), 12.0)
    fn = extract_fn(ENGINE.read_text(encoding="utf-8"), "sampleAt")

    taus = [0.0, 1e-9, sim["dt"] * 0.5, sim["dt"], sim["dt"] * 1.5,
            sim["dt"] * 7.25, sim["sim_dur"] * 0.5, sim["sim_dur"] * 0.999,
            sim["sim_dur"], sim["sim_dur"] * 2, -5.0]

    script = (
        "const SIM = " + json.dumps({k: sim[k] for k in ("data", "n", "dt")}) + ";\n"
        + fn + "\n"
        "const out = " + json.dumps(taus) + ".map(sampleAt);\n"
        "process.stdout.write(JSON.stringify(out));\n"
    )
    r = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    js = json.loads(r.stdout)

    for tau, row in zip(taus, js):
        ref = sample_at(sim, tau)
        assert len(row) == len(ref)
        for a, b in zip(row, ref):
            assert a == pytest.approx(b, abs=1e-12, rel=1e-12), tau


def test_sampler_is_exact_at_knots():
    """At a sample time the interpolator must return the stored value, not a
    smoothed neighbour — otherwise a seek would not land where the table says."""
    sim = build_sim("spring", resolve_params("spring", {}), 12.0)
    for i in (0, 1, 5, sim["n"] // 2, sim["n"] - 2, sim["n"] - 1):
        got = sample_at(sim, i * sim["dt"])
        for c, v in zip(sim["data"], got):
            assert v == pytest.approx(c[i], abs=1e-12)


def test_sampler_clamps_outside_the_table():
    sim = build_sim("spring", resolve_params("spring", {}), 12.0)
    first = [c[0] for c in sim["data"]]
    last = [c[sim["n"] - 1] for c in sim["data"]]
    assert sample_at(sim, -1.0) == pytest.approx(first)
    assert sample_at(sim, 1e6) == pytest.approx(last)


def test_sampler_is_continuous():
    """No visible jumps: consecutive samples a hair apart must stay close."""
    sim = build_sim("double_pendulum", resolve_params("double_pendulum", {}), 12.0)
    step = sim["dt"] / 16
    prev = sample_at(sim, 0.0)
    tau = step
    while tau < sim["sim_dur"]:
        cur = sample_at(sim, tau)
        for a, b in zip(prev, cur):
            assert abs(a - b) < 0.25, tau
        prev = cur
        tau += step


def test_sampler_never_returns_nan():
    for system in ("double_pendulum", "pendulum_wave", "orbit", "spring", "projectile"):
        sim = build_sim(system, resolve_params(system, {}), 12.0)
        for k in range(0, 200):
            tau = sim["sim_dur"] * k / 199
            assert all(math.isfinite(v) for v in sample_at(sim, tau)), (system, tau)
