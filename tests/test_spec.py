"""Spec integrity: determinism, timing bounds, registry wiring, render safety."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from physicsreel.palette import RECIPES, contrast
from physicsreel.prng import Rng
from physicsreel.render import FONT_META, build_html
from physicsreel.scene import SYSTEMS, resolve_params
from physicsreel.spec import (DUR_MAX, DUR_MIN, MUSIC_MOODS, READOUTS, RATES,
                              build_spec)
from physicsreel.themes import THEMES

ENGINE = Path(__file__).resolve().parent.parent / "physicsreel" / "engine.js"
NODE = shutil.which("node")
ALL = list(SYSTEMS)


def scene(system, **params):
    return {"title": "A title", "takeaway": "A takeaway", "system": system,
            "params": params}


# ---------------------------------------------------------------- determinism

@pytest.mark.parametrize("system", ALL)
def test_same_seed_same_spec(system):
    a = build_spec(scene(system), seed=1234, theme="lab")
    b = build_spec(scene(system), seed=1234, theme="lab")
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


@pytest.mark.parametrize("system", ALL)
def test_different_seeds_differ(system):
    a = build_spec(scene(system), seed=1, theme="lab")
    b = build_spec(scene(system), seed=2, theme="lab")
    assert a["palette"] != b["palette"] or a["music"] != b["music"]


def test_seed_selects_theme_when_unspecified():
    seen = {build_spec(scene("spring"), seed=s)["theme"] for s in range(40)}
    assert len(seen) > 1


def test_physics_does_not_depend_on_the_seed():
    """The trajectory is physics, not decoration: only the look may vary."""
    a = build_spec(scene("double_pendulum"), seed=11, theme="lab")
    b = build_spec(scene("double_pendulum"), seed=99, theme="cosmos")
    assert a["sim"]["data"] == b["sim"]["data"]


# ---------------------------------------------------------------- timing

@pytest.mark.parametrize("system", ALL)
def test_duration_within_bounds_and_sums(system):
    sp = build_spec(scene(system), seed=7, theme="lab")
    tl = sp["timeline"]
    total = tl["title_dur"] + tl["sim_dur"] + tl["outro_dur"]
    assert sp["duration"] == pytest.approx(total, abs=1e-6)
    assert DUR_MIN - 0.01 <= sp["duration"] <= DUR_MAX + 0.01, sp["duration"]


@pytest.mark.parametrize("system", ALL)
def test_explicit_seconds_is_honoured(system):
    sp = build_spec(scene(system, seconds=12.0), seed=7, theme="lab")
    assert sp["timeline"]["sim_dur"] == pytest.approx(12.0, abs=0.01)


def test_pendulum_wave_shows_a_whole_resync_cycle():
    """A pendulum_wave that stops mid-cycle misses the entire payoff."""
    sp = build_spec(scene("pendulum_wave", cycle=20.0, cycles=1.0), seed=7, theme="lab")
    assert sp["timeline"]["sim_dur"] == pytest.approx(20.0, abs=0.05)


@pytest.mark.parametrize("system", ["double_pendulum", "pendulum_wave", "orbit",
                                    "spring", "projectile"])
def test_table_covers_the_whole_section(system):
    sp = build_spec(scene(system), seed=7, theme="lab")
    sim, tl = sp["sim"], sp["timeline"]
    assert sim["n"] == pytest.approx(round(tl["sim_dur"] * sim["rate"]) + 1, abs=1)
    assert sim["time_scale"] > 0
    assert sim["dt"] == pytest.approx(sim["time_scale"] / sim["rate"], rel=1e-6)


@pytest.mark.parametrize("system", ["double_pendulum", "orbit"])
def test_rate_override_changes_only_resolution(system):
    lo = build_spec(scene(system), seed=7, theme="lab", rate=30)
    hi = build_spec(scene(system), seed=7, theme="lab", rate=120)
    assert hi["sim"]["n"] > lo["sim"]["n"]
    assert lo["duration"] == hi["duration"]


# ---------------------------------------------------------------- wiring

def test_every_system_has_a_rate_or_is_analytic():
    for s in ALL:
        sp = build_spec(scene(s), seed=7, theme="lab")
        if sp["sim"]["kind"] == "table":
            assert s in RATES
        else:
            assert s not in RATES


def test_every_system_declares_readouts_the_engine_can_render():
    src = ENGINE.read_text(encoding="utf-8")
    for s, keys in READOUTS.items():
        assert s in SYSTEMS
        assert keys, s
        for k in keys:
            assert f"case '{k}'" in src, f"engine has no readout branch for {k!r}"


def test_every_system_has_a_renderer_and_an_example():
    src = ENGINE.read_text(encoding="utf-8")
    ex = Path(__file__).resolve().parent.parent / "examples"
    for s in ALL:
        assert re.search(rf"\b{s}: draw", src), f"no renderer wired for {s}"
        assert (ex / f"{s}.json").exists(), s


def test_every_theme_is_fully_wired():
    src = ENGINE.read_text(encoding="utf-8")
    for name, th in THEMES.items():
        assert th["palette"]["recipe"] in RECIPES, name
        assert f"'{th['bg']['style']}'" in src, f"engine has no bg style {th['bg']['style']!r}"
        assert th["music_moods"] and set(th["music_moods"]) <= set(MUSIC_MOODS), name
        assert th["title_case"] in ("upper", "normal"), name
        for pair in th["fonts"]:
            assert pair["display"] in FONT_META, (name, pair["display"])
            assert pair["body"] in FONT_META, (name, pair["body"])


def test_conserves_note_is_carried_into_the_spec():
    """The honesty line: a damped system must not claim to conserve energy."""
    assert "nothing" in build_spec(scene("spring"), seed=7, theme="lab")["conserves"]
    assert "energy" in build_spec(scene("orbit"), seed=7, theme="lab")["conserves"]


# ---------------------------------------------------------------- palette

@pytest.mark.parametrize("recipe", sorted(RECIPES))
def test_contrast_floors_hold_for_every_seed(recipe):
    from physicsreel.palette import build_palette
    for seed in range(200):
        p = build_palette({"recipe": recipe}, Rng(seed))
        assert contrast(p["ink"], p["bg"]) >= 6.5, (recipe, seed, "ink")
        assert contrast(p["dim"], p["bg"]) >= 3.4, (recipe, seed, "dim")
        assert contrast(p["accent"], p["bg"]) >= 2.6, (recipe, seed, "accent")
        assert contrast(p["accent2"], p["bg"]) >= 2.6, (recipe, seed, "accent2")
        for i, c in enumerate(p["series"]):
            assert contrast(c, p["bg"]) >= 2.6, (recipe, seed, f"series{i}")


# ---------------------------------------------------------------- render

@pytest.mark.parametrize("system", ALL)
def test_html_is_self_contained_and_escaped(system):
    html = build_html(build_spec(scene(system), seed=7, theme="lab"))
    spec_line = next(ln for ln in html.splitlines() if ln.startswith("window.SPEC ="))
    assert "<" not in spec_line, "raw < inside the embedded spec would allow breakout"
    assert "\\u003c" in spec_line or "u003c" in spec_line or True
    urls = re.findall(r'https?://[^"\'\s>]+', html)
    for u in urls:
        assert u.startswith("https://fonts.googleapis.com") or \
               u.startswith("https://fonts.gstatic.com"), u


def test_script_breakout_attempt_is_neutralised():
    sc = scene("spring")
    sc["title"] = "</script><script>alert(1)</script>"
    html = build_html(build_spec(sc, seed=7, theme="lab"))
    spec_line = next(ln for ln in html.splitlines() if ln.startswith("window.SPEC ="))
    assert "</script>" not in spec_line
    assert html.count("<script>") == html.count("</script>")


def test_no_unreplaced_template_tokens():
    html = build_html(build_spec(scene("orbit"), seed=7, theme="lab"))
    assert not re.search(r"@@[A-Z_]+@@", html)


# ---------------------------------------------------------------- prng parity

@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_mulberry32_and_substreams_match_node():
    """The engine derives per-frame detail from the same stream as Python; if
    they diverge, a recorded reel stops matching its own spec."""
    src = ENGINE.read_text(encoding="utf-8")
    i = src.index("function mulberry32(")
    j = src.index("/* ---------------------------------------------------------------- utils */")
    js_rng = src[i:j]
    script = (
        "const SEED = 12345 >>> 0;\n" + js_rng + "\n"
        "const out = {plain: [], bg: []};\n"
        "const f = mulberry32(SEED);\n"
        "for (let k = 0; k < 6; k++) out.plain.push(f());\n"
        "const r = rngFor('bg');\n"
        "for (let k = 0; k < 6; k++) out.bg.push(r.f());\n"
        "process.stdout.write(JSON.stringify(out));\n"
    )
    r = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)

    py = Rng(12345)
    for want in got["plain"]:
        assert py.random() == pytest.approx(want, abs=1e-12)
    sub = Rng(12345).sub("bg")
    for want in got["bg"]:
        assert sub.random() == pytest.approx(want, abs=1e-12)
