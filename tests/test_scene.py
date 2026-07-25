"""Scene validation: every problem reported at once, with a usable message."""

from __future__ import annotations

import json

import pytest

from physicsreel.scene import (SYSTEMS, defaults, load_scene, parse_params,
                               resolve_params, validate_scene)

BASE = {"title": "T", "takeaway": "K", "system": "double_pendulum"}


def errs(scene):
    return validate_scene(scene)


def test_every_example_scene_is_valid():
    from pathlib import Path
    ex = Path(__file__).resolve().parent.parent / "examples"
    files = sorted(ex.glob("*.json"))
    assert len(files) == len(SYSTEMS), "one example per system"
    for f in files:
        scene = load_scene(f)          # raises on invalid
        assert scene["system"] in SYSTEMS


def test_minimal_scene_is_valid():
    assert errs(BASE) == []


def test_defaults_cover_every_declared_param():
    for name, meta in SYSTEMS.items():
        d = defaults(name)
        assert set(d) == set(meta["params"])
        assert errs({**BASE, "system": name}) == []


@pytest.mark.parametrize("bad,needle", [
    ({}, "title"),
    ({"title": "", "takeaway": "k", "system": "spring"}, "title"),
    ({"title": "t", "system": "spring"}, "takeaway"),
    ({"title": "t", "takeaway": "k", "system": "nope"}, "not one of"),
    ({"title": "t" * 400, "takeaway": "k", "system": "spring"}, "200 max"),
    ({**BASE, "params": []}, "must be an object"),
    ({**BASE, "cta": 5}, "must be a string"),
])
def test_structural_errors(bad, needle):
    found = " ".join(errs(bad))
    assert needle in found, found


def test_unknown_param_is_named_and_alternatives_listed():
    e = errs({**BASE, "params": {"gravity": 9.8}})
    assert any("gravity" in x and "valid:" in x for x in e)


def test_out_of_range_param_reports_the_range_and_the_meaning():
    e = errs({**BASE, "params": {"l1": 99.0}})
    assert any("outside 0.05..5.0" in x and "upper rod length" in x for x in e)


def test_non_numeric_and_non_integer_params():
    assert any("finite number" in x for x in errs({**BASE, "params": {"l1": "long"}}))
    assert any("whole number" in x
               for x in errs({**BASE, "system": "pendulum_wave", "params": {"n": 6.5}}))


def test_bad_choice_lists_the_choices():
    e = errs({**BASE, "system": "orbit", "params": {"preset": "spiral"}})
    assert any("two_body" in x for x in e)


def test_all_errors_are_reported_at_once():
    e = errs({"title": "", "system": "spring", "params": {"m": -5, "k": "x"}})
    assert len(e) >= 3, e


# ---------------------------------------------------------------- cross-checks

def test_pendulum_wave_rejects_unreadably_fast_array():
    e = errs({**BASE, "system": "pendulum_wave",
              "params": {"n": 26, "cycle": 4.0, "base_swings": 90}})
    assert any("too fast to read" in x for x in e)


def test_beats_reject_equal_frequencies():
    e = errs({**BASE, "system": "wave", "params": {"kind": "beats", "f1": 2.0, "f2": 2.0}})
    assert any("beats need two different" in x for x in e)


def test_beats_reject_wildly_separated_frequencies():
    e = errs({**BASE, "system": "wave", "params": {"kind": "beats", "f1": 1.0, "f2": 9.0}})
    assert any("not a beat" in x for x in e)


def test_spring_rejects_a_scene_where_nothing_moves():
    e = errs({**BASE, "system": "spring",
              "params": {"x0": 0.0, "v0": 0.0, "drive_force": 0.0}})
    assert any("nothing would move" in x for x in e)


def test_lissajous_rejects_a_degenerate_line():
    e = errs({**BASE, "system": "lissajous",
              "params": {"a": 3, "b": 3, "delta_deg": 0.0}})
    assert any("straight line" in x for x in e)


def test_legal_edge_cases_are_accepted():
    # undamped free oscillation is a legitimate control, not an error
    assert errs({**BASE, "system": "spring",
                 "params": {"compare": "single", "zeta": 0.0, "x0": 0.3}}) == []
    # a:b equal with a phase offset traces a genuine figure (a circle)
    assert errs({**BASE, "system": "lissajous",
                 "params": {"a": 2, "b": 2, "delta_deg": 90.0}}) == []


# ---------------------------------------------------------------- params parsing

def test_parse_params_types_by_declaration():
    p = parse_params("pendulum_wave", "n=9,cycle=18.5,amplitude_deg=10")
    assert p == {"n": 9, "cycle": 18.5, "amplitude_deg": 10.0}
    assert isinstance(p["n"], int)


def test_parse_params_accepts_choices_and_hex_ints():
    assert parse_params("orbit", "preset=two_body")["preset"] == "two_body"
    assert parse_params("lissajous", "a=0x3")["a"] == 3


@pytest.mark.parametrize("text,needle", [
    ("n", "not k=v"),
    ("nope=3", "unknown param"),
    ("n=many", "whole number"),
    ("cycle=soon", "must be a number"),
])
def test_parse_params_errors(text, needle):
    with pytest.raises(ValueError) as e:
        parse_params("pendulum_wave", text)
    assert needle in str(e.value)


def test_resolve_params_coerces_and_fills():
    p = resolve_params("pendulum_wave", {"n": 8.0})
    assert p["n"] == 8 and isinstance(p["n"], int)
    assert p["cycle"] == SYSTEMS["pendulum_wave"]["params"]["cycle"]["default"]
    assert isinstance(p["g"], float)


def test_load_scene_rejects_invalid_file(tmp_path):
    f = tmp_path / "bad.json"
    f.write_text(json.dumps({"title": "t", "system": "spring"}), encoding="utf-8")
    with pytest.raises(ValueError) as e:
        load_scene(f)
    assert "takeaway" in str(e.value)
