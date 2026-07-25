"""Physics correctness — the tests that actually matter here.

A reel that looks smooth but integrates badly is worse than useless: it teaches
something false. Every simulation is checked against a closed-form result or a
conservation law, not merely against "it produced numbers".
"""

from __future__ import annotations

import math

import pytest

from physicsreel import physics
from physicsreel.scene import resolve_params
from physicsreel.spec import build_sim, spring_seconds

G = 9.80665


def sim(system, wall=20.0, rate=120, **over):
    p = resolve_params(system, over)
    return physics.SIMULATORS[system](p, wall, rate), p


# ---------------------------------------------------------------- pendulums

def test_lengths_round_trip_through_the_exact_period():
    """The array is tuned with the EXACT pendulum period,
    T = 4√(L/g)·K(sin²(θ₀/2)), not the small-angle approximation — so each
    derived length must reproduce its target period through that same relation."""
    tr, p = sim("pendulum_wave", wall=24.0, rate=60)
    lengths, periods = tr.stats["lengths"], tr.stats["periods"]
    theta0 = math.radians(p["amplitude_deg"])
    assert len(lengths) == len(periods) == p["n"]
    for L, T in zip(lengths, periods):
        assert physics.pendulum_period(L, p["g"], theta0) == pytest.approx(T, rel=1e-5)


def test_exact_period_exceeds_the_small_angle_estimate():
    """Why the lengths are not 2π√(L/g): a real pendulum at 15° swings SLOWER
    than the linear approximation, by about θ₀²/16. Tuning without this would
    make the array drift out of its re-sync cycle."""
    theta0 = math.radians(15.0)
    L, g = 0.25, G
    exact = physics.pendulum_period(L, g, theta0)
    linear = 2 * math.pi * math.sqrt(L / g)
    assert exact > linear
    assert exact / linear == pytest.approx(1 + theta0 ** 2 / 16, rel=2e-3)


def test_exact_period_converges_to_small_angle_limit():
    """True-negative control for the correction: as θ₀ → 0 the exact period
    must collapse onto 2π√(L/g)."""
    L, g = 0.25, G
    linear = 2 * math.pi * math.sqrt(L / g)
    tiny = physics.pendulum_period(L, g, math.radians(0.05))
    assert tiny == pytest.approx(linear, rel=1e-7)


def test_pendulum_wave_periods_form_arithmetic_sequence():
    """The re-sync illusion only works if the swing COUNTS are consecutive
    integers over one cycle."""
    tr, p = sim("pendulum_wave", wall=24.0, rate=60)
    cycle = tr.stats["cycle"]
    counts = [cycle / T for T in tr.stats["periods"]]
    for i, c in enumerate(counts):
        assert c == pytest.approx(p["base_swings"] + i, abs=1e-4)


def test_pendulum_wave_amplitude_respected():
    tr, p = sim("pendulum_wave", wall=24.0, rate=60, amplitude_deg=12.0)
    peak = max(max(abs(v) for v in col) for col in tr.data)
    assert peak == pytest.approx(math.radians(12.0), rel=1e-3)


def test_double_pendulum_conserves_energy():
    """RK4 on the undamped double pendulum: energy is the only invariant we
    have, so it is the integrator's report card."""
    tr, _ = sim("double_pendulum", wall=25.0, rate=120)
    assert tr.stats["energy_drift"] < 1e-6, tr.stats["energy_drift"]


def test_double_pendulum_is_chaotic():
    """The premise of the reel: a 1e-3 rad difference has to blow up. If this
    ever fails, the twin is not actually being perturbed."""
    tr, _ = sim("double_pendulum", wall=25.0, rate=120,
                theta1_deg=125.0, theta2_deg=-15.0, delta=1e-3)
    assert tr.stats["sep0"] == pytest.approx(1e-3)
    assert tr.stats["sep_max"] > 0.5, tr.stats["sep_max"]


def test_double_pendulum_small_angle_is_not_chaotic():
    """True-negative control: at tiny amplitude the system is near-linear, so
    the twins must stay close. Without this, `sep_max` growing could just mean
    the integrator is unstable for every input."""
    tr, _ = sim("double_pendulum", wall=25.0, rate=120,
                theta1_deg=1.0, theta2_deg=0.5, delta=1e-3)
    assert tr.stats["sep_max"] < 0.05, tr.stats["sep_max"]


# ---------------------------------------------------------------- orbits

def test_figure_eight_conserves_energy_and_stays_bounded():
    tr, _ = sim("orbit", wall=22.0, rate=120, preset="figure_eight")
    assert tr.stats["energy_drift"] < 1e-5, tr.stats["energy_drift"]
    assert tr.stats["extent"] < 3.0, tr.stats["extent"]
    for col in tr.data:
        assert all(math.isfinite(v) for v in col)


def test_figure_eight_is_periodic():
    """The Chenciner-Montgomery orbit closes: after one period every body is
    back where it started."""
    tr, _ = sim("orbit", wall=22.0, rate=240, preset="figure_eight", orbits=1.0)
    n = len(tr.data[0])
    start = [c[0] for c in tr.data[:6]]
    end = [c[n - 1] for c in tr.data[:6]]
    for a, b in zip(start, end):
        assert abs(a - b) < 0.05, (start, end)


def test_two_body_conserves_energy():
    tr, _ = sim("orbit", wall=22.0, rate=120, preset="two_body", eccentricity=0.5)
    assert tr.stats["energy_drift"] < 1e-5
    assert tr.stats["bodies"] == 2


# ---------------------------------------------------------------- spring

def test_damped_decay_follows_envelope():
    """An underdamped oscillator released from rest must stay inside
    x0·e^(−ζωₙt). Exceeding it means energy is being created."""
    tr, p = sim("spring", wall=18.0, rate=120, compare="single", zeta=0.18,
                x0=0.4, v0=0.0, time_scale=1.0)
    wn = tr.stats["wn"]
    zeta = tr.stats["setups"][0]["zeta"]
    col = tr.data[0]
    dt = tr.dt
    for i, x in enumerate(col):
        bound = abs(p["x0"]) * math.exp(-zeta * wn * (i * dt)) + 1e-9
        assert abs(x) <= bound * 1.02, (i, x, bound)


def test_critical_damping_does_not_overshoot():
    """ζ = 1 released from +x0 with no initial velocity must not cross zero."""
    tr, _ = sim("spring", wall=18.0, rate=120, compare="single", zeta=1.0,
                x0=0.4, v0=0.0, time_scale=1.0)
    assert min(tr.data[0]) > -1e-6, min(tr.data[0])


def test_underdamped_does_overshoot():
    """True-negative control for the test above: a lightly damped spring MUST
    cross zero, otherwise 'no overshoot' proves nothing."""
    tr, _ = sim("spring", wall=18.0, rate=120, compare="single", zeta=0.1,
                x0=0.4, v0=0.0, time_scale=1.0)
    assert min(tr.data[0]) < -0.05, min(tr.data[0])


def test_undamped_spring_conserves_amplitude():
    tr, _ = sim("spring", wall=18.0, rate=120, compare="single", zeta=0.0,
                x0=0.4, v0=0.0, time_scale=1.0)
    assert max(tr.data[0]) == pytest.approx(0.4, rel=2e-3)
    assert min(tr.data[0]) == pytest.approx(-0.4, rel=2e-3)


def test_spring_duration_tracks_settling_time():
    """The reel should be as long as the physics is interesting: heavier
    damping settles sooner, so it earns a shorter reel."""
    light = spring_seconds(resolve_params("spring", {"compare": "single", "zeta": 0.05}))
    heavy = spring_seconds(resolve_params("spring", {"compare": "single", "zeta": 0.7}))
    assert light > heavy
    driven = spring_seconds(resolve_params(
        "spring", {"drive_force": 5.0, "drive_omega": 4.0}))
    assert driven == 18.0          # a driven oscillator never settles


# ---------------------------------------------------------------- projectile

def test_vacuum_range_matches_closed_form():
    """R = v²·sin(2θ)/g. The simulator ships both numbers so they can be
    compared without re-deriving anything here."""
    tr, p = sim("projectile", wall=18.0, rate=120, v0=32.0, angle_deg=48.0)
    closed = p["v0"] ** 2 * math.sin(2 * math.radians(p["angle_deg"])) / p["g"]
    assert tr.stats["range_vacuum_closed_form"] == pytest.approx(closed, rel=1e-9)
    assert tr.stats["range_vacuum"] == pytest.approx(closed, rel=1e-3)


def test_vacuum_apex_matches_closed_form():
    tr, p = sim("projectile", wall=18.0, rate=120, v0=30.0, angle_deg=50.0)
    vy = p["v0"] * math.sin(math.radians(p["angle_deg"]))
    expected = vy * vy / (2 * p["g"])
    assert tr.stats["apexes"][0]["y"] == pytest.approx(expected, rel=5e-3)


def test_drag_shortens_the_flight():
    tr, _ = sim("projectile", wall=18.0, rate=120, drag_k=0.02)
    assert tr.stats["range_drag"] < tr.stats["range_vacuum"]
    assert tr.stats["apexes"][1]["y"] < tr.stats["apexes"][0]["y"]


def test_zero_drag_matches_the_vacuum_shot():
    """True-negative control: with k = 0 the two trajectories must coincide."""
    tr, _ = sim("projectile", wall=18.0, rate=120, drag_k=0.0)
    assert tr.stats["range_drag"] == pytest.approx(tr.stats["range_vacuum"], rel=1e-6)


# ---------------------------------------------------------------- closed form

def test_wave_beat_frequency_is_the_difference():
    p = resolve_params("wave", {"kind": "beats", "f1": 2.0, "f2": 2.3})
    plan = physics.wave_plan(p)
    assert plan["beat"] == pytest.approx(0.3)
    assert plan["natural_period"] == pytest.approx(1 / 0.3, rel=1e-9)


def test_standing_wave_components_are_counter_propagating():
    p = resolve_params("wave", {"kind": "standing"})
    plan = physics.wave_plan(p)
    a, b = plan["components"]
    assert a["k"] == pytest.approx(-b["k"])
    assert plan["node_spacing"] == pytest.approx(p["wavelength1"] / 2)


def test_lissajous_closes_after_the_expected_period():
    """x = A sin(at+δ), y = B sin(bt) closes after 2π/gcd(a,b)."""
    p = resolve_params("lissajous", {"a": 3, "b": 2})
    plan = physics.lissajous_plan(p)
    assert plan["gcd"] == 1
    assert plan["period"] == pytest.approx(2 * math.pi)
    for u in (0.0, 1.0, 2.5):
        x0 = plan["A"] * math.sin(plan["a"] * u + plan["delta"])
        y0 = plan["B"] * math.sin(plan["b"] * u)
        x1 = plan["A"] * math.sin(plan["a"] * (u + plan["period"]) + plan["delta"])
        y1 = plan["B"] * math.sin(plan["b"] * (u + plan["period"]))
        assert x0 == pytest.approx(x1, abs=1e-9)
        assert y0 == pytest.approx(y1, abs=1e-9)


def test_lissajous_ratio_reduces():
    p = resolve_params("lissajous", {"a": 6, "b": 4})
    plan = physics.lissajous_plan(p)
    assert plan["gcd"] == 2
    assert plan["period"] == pytest.approx(2 * math.pi / 2)


# ---------------------------------------------------------------- table shape

@pytest.mark.parametrize("system", ["double_pendulum", "pendulum_wave", "orbit",
                                    "spring", "projectile"])
def test_table_is_finite_and_correctly_shaped(system):
    p = resolve_params(system, {})
    block = build_sim(system, p, 18.0)
    assert block["kind"] == "table"
    assert len(block["data"]) == len(block["cols"])
    for col in block["data"]:
        assert len(col) == block["n"]
        assert all(math.isfinite(v) for v in col)


@pytest.mark.parametrize("system", ["wave", "lissajous"])
def test_analytic_systems_ship_no_table(system):
    p = resolve_params(system, {})
    block = build_sim(system, p, 18.0)
    assert block["kind"] == "analytic"
    assert "data" not in block
    assert block["plan"]


# ---------------------------------------------------------------- 3D systems

def test_lorenz_fixed_points_match_the_algebra():
    """The two wing centres sit at (±√(β(ρ−1)), ±√(β(ρ−1)), ρ−1)."""
    tr, p = sim("lorenz", wall=20.0, rate=120)
    assert tr.stats["fixed_z"] == pytest.approx(p["rho"] - 1.0)
    assert tr.stats["fixed_x"] == pytest.approx(
        math.sqrt(p["beta"] * (p["rho"] - 1.0)), rel=1e-9)


def test_lorenz_is_chaotic_and_bounded():
    tr, _ = sim("lorenz", wall=20.0, rate=120, rho=28.0, delta=1e-5)
    assert tr.stats["sep0"] == pytest.approx(1e-5)
    assert tr.stats["sep_max"] > 5.0, tr.stats["sep_max"]
    for col in tr.data:
        assert all(math.isfinite(v) for v in col)
        assert max(abs(v) for v in col) < 200.0     # stays on the attractor


def test_lorenz_below_the_chaotic_threshold_settles():
    """True-negative control: at ρ = 13 (below ≈24.74) the wing centres are
    stable, so the twins converge instead of diverging. Without this, 'sep_max
    is large' could just mean the integrator is blowing up for any input."""
    tr, _ = sim("lorenz", wall=20.0, rate=120, rho=13.0, delta=1e-5)
    assert tr.stats["sep_max"] < 1.0, tr.stats["sep_max"]
    n = len(tr.data[0])
    tail = math.dist([c[n - 1] for c in tr.data[:3]], [c[n - 1] for c in tr.data[3:]])
    assert tail < 1e-3, tail


def test_spherical_pendulum_conserves_energy_and_lz():
    """Two independent invariants: energy, and Lz (no torque about vertical)."""
    tr, _ = sim("spherical_pendulum", wall=20.0, rate=120)
    assert tr.stats["energy_drift"] < 1e-7, tr.stats["energy_drift"]
    assert tr.stats["lz_drift"] < 1e-7, tr.stats["lz_drift"]


def test_spherical_pendulum_stays_on_its_sphere():
    """The rod is rigid: every sampled position must sit at radius L."""
    tr, p = sim("spherical_pendulum", wall=20.0, rate=120)
    xs, ys, zs = tr.data
    for x, y, z in zip(xs, ys, zs):
        assert math.sqrt(x * x + y * y + z * z) == pytest.approx(p["length"], rel=1e-9)


def test_spherical_pendulum_with_no_spin_stays_planar():
    """Reduction control: with φ̇ = 0 it degenerates to an ordinary planar
    pendulum, so the out-of-plane coordinate must stay at zero."""
    tr, _ = sim("spherical_pendulum", wall=20.0, rate=120, spin=0.0, theta_deg=40.0)
    assert max(abs(v) for v in tr.data[1]) < 1e-9
    assert tr.stats["lz"] == pytest.approx(0.0, abs=1e-12)


def test_spherical_pendulum_planar_limit_matches_the_exact_period():
    """With no spin the motion IS a simple pendulum, so its period must match
    the exact elliptic-integral period for that amplitude."""
    tr, p = sim("spherical_pendulum", wall=30.0, rate=240, spin=0.0,
                theta_deg=40.0, time_scale=1.0)
    xs = tr.data[0]
    dt = tr.dt
    # time between successive upward zero-crossings of x = one full period
    crossings = [i * dt for i in range(1, len(xs))
                 if xs[i - 1] <= 0 < xs[i]]
    assert len(crossings) >= 2
    measured = crossings[1] - crossings[0]
    expected = physics.pendulum_period(p["length"], p["g"], math.radians(40.0))
    assert measured == pytest.approx(expected, rel=5e-3)
