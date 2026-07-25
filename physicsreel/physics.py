"""The physics: real equations of motion, integrated in Python at generate time.

Nothing here is faked or eyeballed. Each system is written as its textbook
ODE, integrated with a fixed timestep (RK4 for general systems, velocity-Verlet
for the gravitational ones because bounded energy error matters more than local
accuracy there), and *sampled* onto a fixed grid. The sampled table is what
ships inside the spec, so the JS engine holds no integration state and every
frame is a pure function of t.

Units are SI unless a system says otherwise (`orbit` runs in the natural units
its initial conditions are published in: G = 1, masses of order 1).

stdlib only — `math` is all RK4 needs.
"""

from __future__ import annotations

import math

G_EARTH = 9.80665           # m/s^2, standard gravity
TAU = math.pi * 2

# Chenciner-Montgomery figure-eight three-body orbit (G = m = 1).
# Published initial conditions; period from the same source.
FIG8_X = 0.97000436
FIG8_Y = 0.24308753
FIG8_VX = 0.93240737
FIG8_VY = 0.86473146
FIG8_PERIOD = 6.32591398


# ---------------------------------------------------------------- integrators

def rk4_step(deriv, t: float, y: list[float], h: float) -> list[float]:
    """One classical Runge-Kutta 4 step of y' = deriv(t, y)."""
    k1 = deriv(t, y)
    y2 = [y[i] + 0.5 * h * k1[i] for i in range(len(y))]
    k2 = deriv(t + 0.5 * h, y2)
    y3 = [y[i] + 0.5 * h * k2[i] for i in range(len(y))]
    k3 = deriv(t + 0.5 * h, y3)
    y4 = [y[i] + h * k3[i] for i in range(len(y))]
    k4 = deriv(t + h, y4)
    return [y[i] + (h / 6.0) * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i])
            for i in range(len(y))]


def verlet_step(accel, pos: list[float], vel: list[float], acc: list[float],
                h: float) -> tuple[list[float], list[float], list[float]]:
    """One velocity-Verlet step (symplectic: energy error stays bounded instead
    of drifting secularly, which is what you want for orbits)."""
    n = len(pos)
    p = [pos[i] + h * vel[i] + 0.5 * h * h * acc[i] for i in range(n)]
    a2 = accel(p)
    v = [vel[i] + 0.5 * h * (acc[i] + a2[i]) for i in range(n)]
    return p, v, a2


# ---------------------------------------------------------------- pendulum math

def ellipk(m: float) -> float:
    """Complete elliptic integral of the first kind K(m), m = k^2, via AGM."""
    a, b = 1.0, math.sqrt(max(0.0, 1.0 - m))
    for _ in range(60):
        if abs(a - b) < 1e-16:
            break
        a, b = 0.5 * (a + b), math.sqrt(a * b)
    return math.pi / (2.0 * a)


def pendulum_period(length: float, g: float, theta0: float) -> float:
    """EXACT period of a simple pendulum of amplitude theta0 (not the
    small-angle approximation): T = 4 sqrt(L/g) K(sin^2(theta0/2))."""
    k = math.sin(abs(theta0) / 2.0)
    return 4.0 * math.sqrt(length / g) * ellipk(k * k)


def pendulum_length_for_period(period: float, g: float, theta0: float) -> float:
    """Inverse of pendulum_period: the length whose exact period is `period`."""
    k = math.sin(abs(theta0) / 2.0)
    return g * (period / (4.0 * ellipk(k * k))) ** 2


def small_angle_period(length: float, g: float) -> float:
    return TAU * math.sqrt(length / g)


# ---------------------------------------------------------------- sampling

MAX_DECIMALS = 6


def round_column(col: list[float], rel: float = 1e-4) -> list[float]:
    """Round a column to the coarsest grid still finer than `rel` of its range.

    This is the whole size/quality tradeoff of the shipped table: at rel = 1e-4
    a full-screen quantity moves by well under a tenth of a pixel between
    representable values, and the JSON shrinks by roughly a third.
    """
    lo, hi = min(col), max(col)
    span = max(abs(hi - lo), abs(hi), abs(lo), 1e-12)
    dec = int(math.ceil(-math.log10(span * rel)))
    dec = max(0, min(MAX_DECIMALS, dec))
    return [round(v, dec) for v in col]


class Trajectory:
    """A sampled state table plus the numbers the readouts and tests need."""

    def __init__(self, cols: list[str], data: list[list[float]], dt: float,
                 rate: int, time_scale: float, sim_dur: float, stats: dict):
        self.cols = cols
        self.data = data                  # column-major, len(data) == len(cols)
        self.dt = dt                      # sim seconds between samples
        self.rate = rate                  # samples per WALL second
        self.time_scale = time_scale      # sim seconds per wall second
        self.sim_dur = sim_dur
        self.stats = stats

    @property
    def n(self) -> int:
        return len(self.data[0]) if self.data else 0

    def to_spec(self) -> dict:
        return {
            "cols": self.cols,
            "n": self.n,
            "dt": self.dt,
            "rate": self.rate,
            "time_scale": round(self.time_scale, 9),
            "sim_dur": round(self.sim_dur, 6),
            "data": [round_column(c) for c in self.data],
        }


def _grid(wall_dur: float, rate: int, sim_dur: float, h_max: float):
    """Sample/step layout: n samples over `wall_dur` wall seconds covering
    `sim_dur` seconds of physics, with an integer number of integrator steps
    per sample so every sample lands exactly on a step boundary."""
    n = int(round(wall_dur * rate)) + 1
    time_scale = sim_dur / wall_dur
    dt = time_scale / rate                       # sim seconds per sample
    substeps = max(1, int(math.ceil(dt / h_max)))
    return n, dt, substeps, dt / substeps, time_scale


def _integrate(deriv, y0: list[float], n: int, dt: float, substeps: int, h: float,
               emit, probe=None):
    """RK4 from t=0, emitting `emit(t, y)` at each of the n sample points.
    `probe(t, y)` is called at every *step* (not just samples) — used for
    honest energy-drift statistics over the whole integration, not a subsample.
    """
    y = list(y0)
    t = 0.0
    rows = [emit(t, y)]
    if probe:
        probe(t, y)
    for i in range(1, n):
        for _ in range(substeps):
            y = rk4_step(deriv, t, y, h)
            t += h
            if probe:
                probe(t, y)
        t = i * dt                          # kill accumulated float drift
        rows.append(emit(t, y))
    return rows, y


def _columns(rows: list[list[float]]) -> list[list[float]]:
    return [list(c) for c in zip(*rows)]


class _Drift:
    """Tracks min/max of a conserved quantity across every integration step."""

    def __init__(self, e0: float):
        self.e0 = e0
        self.lo = e0
        self.hi = e0

    def add(self, e: float) -> None:
        if e < self.lo:
            self.lo = e
        if e > self.hi:
            self.hi = e

    @property
    def rel(self) -> float:
        """Max |E - E0| / |E0| seen anywhere in the run."""
        scale = abs(self.e0) or 1.0
        return max(abs(self.hi - self.e0), abs(self.lo - self.e0)) / scale


# ---------------------------------------------------------------- double pendulum

def dp_deriv(m1: float, m2: float, l1: float, l2: float, g: float):
    """Lagrangian equations of motion for a planar double pendulum of point
    masses on massless rods (the standard closed form)."""
    def f(_t, y):
        th1, w1, th2, w2 = y
        d = th1 - th2
        sd, cd = math.sin(d), math.cos(d)
        den = 2 * m1 + m2 - m2 * math.cos(2 * d)
        a1 = (-g * (2 * m1 + m2) * math.sin(th1)
              - m2 * g * math.sin(th1 - 2 * th2)
              - 2 * sd * m2 * (w2 * w2 * l2 + w1 * w1 * l1 * cd)) / (l1 * den)
        a2 = (2 * sd * (w1 * w1 * l1 * (m1 + m2)
                        + g * (m1 + m2) * math.cos(th1)
                        + w2 * w2 * l2 * m2 * cd)) / (l2 * den)
        return [w1, a1, w2, a2]
    return f


def dp_energy(y, m1: float, m2: float, l1: float, l2: float, g: float) -> float:
    th1, w1, th2, w2 = y
    ke = (0.5 * m1 * (l1 * w1) ** 2
          + 0.5 * m2 * ((l1 * w1) ** 2 + (l2 * w2) ** 2
                        + 2 * l1 * l2 * w1 * w2 * math.cos(th1 - th2)))
    pe = -(m1 + m2) * g * l1 * math.cos(th1) - m2 * g * l2 * math.cos(th2)
    return ke + pe


def sim_double_pendulum(p: dict, wall_dur: float, rate: int) -> Trajectory:
    m1, m2 = p["m1"], p["m2"]
    l1, l2 = p["l1"], p["l2"]
    g = p["g"]
    th1 = math.radians(p["theta1_deg"])
    th2 = math.radians(p["theta2_deg"])
    delta = p["delta"]
    sim_dur = wall_dur * p["time_scale"]
    n, dt, substeps, h, ts = _grid(wall_dur, rate, sim_dur, 1.0 / 2000)

    deriv = dp_deriv(m1, m2, l1, l2, g)
    yA = [th1, 0.0, th2, 0.0]
    yB = [th1 + delta, 0.0, th2, 0.0]
    dA = _Drift(dp_energy(yA, m1, m2, l1, l2, g))
    rowsA, _ = _integrate(deriv, yA, n, dt, substeps, h,
                          lambda _t, y: [y[0], y[2]],
                          probe=lambda _t, y: dA.add(dp_energy(y, m1, m2, l1, l2, g)))
    rowsB, _ = _integrate(deriv, yB, n, dt, substeps, h,
                          lambda _t, y: [y[0], y[2]])
    rows = [a + b for a, b in zip(rowsA, rowsB)]

    seps = [abs(a[0] - b[0]) for a, b in zip(rowsA, rowsB)]
    return Trajectory(
        ["th1a", "th2a", "th1b", "th2b"], _columns(rows), dt, rate, ts, sim_dur,
        {"energy": dA.e0, "energy_drift": dA.rel, "step_h": h,
         "sep0": delta, "sep_max": max(seps),
         "reach": l1 + l2},
    )


# ---------------------------------------------------------------- pendulum wave

def pendulum_deriv(length: float, g: float):
    """theta'' = -(g/L) sin(theta) — the real pendulum, not the linearized one."""
    def f(_t, y):
        return [y[1], -(g / length) * math.sin(y[0])]
    return f


def wave_lengths(p: dict) -> list[float]:
    """Lengths whose EXACT periods make pendulum i complete (base + i)
    oscillations in one cycle — so the array really does re-sync at `cycle`."""
    g, cycle = p["g"], p["cycle"]
    theta0 = math.radians(p["amplitude_deg"])
    base = p["base_swings"]
    return [pendulum_length_for_period(cycle / (base + i), g, theta0)
            for i in range(p["n"])]


def sim_pendulum_wave(p: dict, wall_dur: float, rate: int) -> Trajectory:
    g = p["g"]
    theta0 = math.radians(p["amplitude_deg"])
    lengths = wave_lengths(p)
    sim_dur = p["cycle"] * p["cycles"]
    n, dt, substeps, h, ts = _grid(wall_dur, rate, sim_dur, 1.0 / 480)

    cols = []
    for L in lengths:
        rows, _ = _integrate(pendulum_deriv(L, g), [theta0, 0.0], n, dt, substeps, h,
                             lambda _t, y: [y[0]])
        cols.append([r[0] for r in rows])
    periods = [pendulum_period(L, g, theta0) for L in lengths]
    return Trajectory(
        [f"th{i}" for i in range(len(lengths))], cols, dt, rate, ts, sim_dur,
        {"lengths": [round(L, 6) for L in lengths],
         "periods": [round(t, 6) for t in periods],
         "period_min": min(periods), "period_max": max(periods),
         "amplitude": theta0, "cycle": p["cycle"], "step_h": h,
         "reach": max(lengths)},
    )


# ---------------------------------------------------------------- orbits

def nbody_setup(p: dict):
    """Initial state for the requested orbital preset, in the units the preset
    is published in. Returns (masses, pos, vel, G, period_hint)."""
    preset = p["preset"]
    if preset == "figure_eight":
        # Chenciner & Montgomery (2000): three equal masses on a figure-eight.
        m = [1.0, 1.0, 1.0]
        pos = [FIG8_X, -FIG8_Y, -FIG8_X, FIG8_Y, 0.0, 0.0]
        vel = [FIG8_VX / 2, FIG8_VY / 2, FIG8_VX / 2, FIG8_VY / 2,
               -FIG8_VX, -FIG8_VY]
        return m, pos, vel, 1.0, FIG8_PERIOD
    # Two-body Kepler ellipse in units where G(M+m) = 1 and a = 1 -> T = 2 pi.
    e = p["eccentricity"]
    q = p["mass_ratio"]                  # secondary / primary
    total = 1.0
    m2 = total * q / (1.0 + q)
    m1 = total - m2
    r_apo = 1.0 + e                      # a = 1, start at apoapsis
    v_apo = math.sqrt((1.0 - e) / (1.0 + e))   # vis-viva at apoapsis with GM=1, a=1
    # Place both bodies about a barycenter at the origin.
    pos = [-m2 * r_apo, 0.0, m1 * r_apo, 0.0]
    vel = [0.0, m2 * v_apo, 0.0, -m1 * v_apo]
    return [m1, m2], pos, vel, 1.0, TAU


def nbody_accel(masses: list[float], G: float):
    n = len(masses)

    def acc(pos):
        a = [0.0] * (2 * n)
        for i in range(n):
            xi, yi = pos[2 * i], pos[2 * i + 1]
            for j in range(i + 1, n):
                dx = pos[2 * j] - xi
                dy = pos[2 * j + 1] - yi
                r2 = dx * dx + dy * dy
                inv = G / (r2 * math.sqrt(r2))
                a[2 * i] += inv * masses[j] * dx
                a[2 * i + 1] += inv * masses[j] * dy
                a[2 * j] -= inv * masses[i] * dx
                a[2 * j + 1] -= inv * masses[i] * dy
        return a
    return acc


def nbody_energy(masses: list[float], G: float, pos: list[float], vel: list[float]) -> float:
    n = len(masses)
    e = 0.0
    for i in range(n):
        e += 0.5 * masses[i] * (vel[2 * i] ** 2 + vel[2 * i + 1] ** 2)
    for i in range(n):
        for j in range(i + 1, n):
            dx = pos[2 * j] - pos[2 * i]
            dy = pos[2 * j + 1] - pos[2 * i + 1]
            e -= G * masses[i] * masses[j] / math.sqrt(dx * dx + dy * dy)
    return e


def sim_orbit(p: dict, wall_dur: float, rate: int) -> Trajectory:
    masses, pos, vel, G, period = nbody_setup(p)
    nb = len(masses)
    sim_dur = period * p["orbits"] if p["orbits"] > 0 else wall_dur
    n, dt, substeps, h, ts = _grid(wall_dur, rate, sim_dur, 2.0e-4)

    accel = nbody_accel(masses, G)
    acc = accel(pos)
    e0 = nbody_energy(masses, G, pos, vel)
    drift = _Drift(e0)
    rows = [list(pos) + [0.0]]
    extent = max(max(abs(v) for v in pos), 1e-9)
    for i in range(1, n):
        for _ in range(substeps):
            pos, vel, acc = verlet_step(accel, pos, vel, acc, h)
            drift.add(nbody_energy(masses, G, pos, vel))
        e = nbody_energy(masses, G, pos, vel)
        extent = max(extent, max(abs(v) for v in pos))
        # Relative energy error in parts per billion — the honest readout for
        # "the symplectic integrator is not quietly leaking energy".
        rows.append(list(pos) + [(e - e0) / abs(e0) * 1e9])

    cols = []
    for i in range(nb):
        cols.append(f"x{i}")
        cols.append(f"y{i}")
    cols.append("de")
    return Trajectory(
        cols, _columns(rows), dt, rate, ts, sim_dur,
        {"masses": masses, "G": G, "energy": e0, "energy_drift": drift.rel,
         "period": period, "bodies": nb, "extent": extent, "step_h": h,
         "reach": extent},
    )


# ---------------------------------------------------------------- spring

def spring_deriv(m: float, c: float, k: float, f0: float, omega: float):
    """m x'' + c x' + k x = F0 cos(omega t) — the driven damped oscillator."""
    def f(t, y):
        return [y[1], (f0 * math.cos(omega * t) - c * y[1] - k * y[0]) / m]
    return f


def spring_setups(p: dict) -> list[dict]:
    """The oscillators drawn side by side. `compare=damping` is the classic
    under / critical / over triptych at the same natural frequency."""
    m, k = p["m"], p["k"]
    wn = math.sqrt(k / m)
    c_crit = 2.0 * math.sqrt(k * m)
    if p["compare"] == "damping":
        zetas = [0.12, 1.0, 1.8]
        labels = ["underdamped", "critical", "overdamped"]
    else:
        zetas = [p["zeta"]]
        labels = ["damped"]
    return [{"zeta": z, "label": lab, "m": m, "k": k, "c": z * c_crit, "wn": wn}
            for z, lab in zip(zetas, labels)]


def sim_spring(p: dict, wall_dur: float, rate: int) -> Trajectory:
    setups = spring_setups(p)
    f0, omega = p["drive_force"], p["drive_omega"]
    sim_dur = wall_dur * p["time_scale"]
    n, dt, substeps, h, ts = _grid(wall_dur, rate, sim_dur, 1.0 / 2000)

    cols = []
    for s in setups:
        rows, _ = _integrate(spring_deriv(s["m"], s["c"], s["k"], f0, omega),
                             [p["x0"], p["v0"]], n, dt, substeps, h,
                             lambda _t, y: [y[0]])
        cols.append([r[0] for r in rows])
    span = max(max(abs(v) for v in c) for c in cols) or 1.0
    return Trajectory(
        [f"x{i}" for i in range(len(setups))], cols, dt, rate, ts, sim_dur,
        {"setups": [{k2: (round(v, 6) if isinstance(v, float) else v)
                     for k2, v in s.items()} for s in setups],
         "wn": setups[0]["wn"], "drive_force": f0, "drive_omega": omega,
         "span": span, "step_h": h, "reach": span},
    )


# ---------------------------------------------------------------- projectile

def projectile_deriv(g: float, drag_k: float):
    """Quadratic drag: a = -g j - k |v| v  (k = 0 gives the vacuum case)."""
    def f(_t, y):
        vx, vy = y[2], y[3]
        sp = math.hypot(vx, vy)
        return [vx, vy, -drag_k * sp * vx, -g - drag_k * sp * vy]
    return f


def _flight_time(g: float, drag_k: float, v0: float, ang: float, h: float) -> float:
    """Integrate until the shot comes back to y = 0, then interpolate the
    crossing time so the sim window ends exactly when the slower shot lands."""
    y = [0.0, 0.0, v0 * math.cos(ang), v0 * math.sin(ang)]
    deriv = projectile_deriv(g, drag_k)
    t = 0.0
    while t < 600.0:
        prev_y, prev_t = y[1], t
        y = rk4_step(deriv, t, y, h)
        t += h
        if y[1] <= 0.0 and t > h * 2:
            frac = prev_y / (prev_y - y[1]) if prev_y != y[1] else 0.0
            return prev_t + frac * h
    return t


def sim_projectile(p: dict, wall_dur: float, rate: int) -> Trajectory:
    g, v0 = p["g"], p["v0"]
    ang = math.radians(p["angle_deg"])
    k = p["drag_k"]
    h_probe = 1.0 / 2000
    flight = max(_flight_time(g, 0.0, v0, ang, h_probe),
                 _flight_time(g, k, v0, ang, h_probe))
    sim_dur = flight * 1.04
    n, dt, substeps, h, ts = _grid(wall_dur, rate, sim_dur, 1.0 / 1000)

    out = []
    lands = []
    apexes = []
    for kk in (0.0, k):
        deriv = projectile_deriv(g, kk)
        y = [0.0, 0.0, v0 * math.cos(ang), v0 * math.sin(ang)]
        land_t, land_x, apex_t, apex_y, apex_x = None, None, 0.0, 0.0, 0.0
        rows = [[0.0, 0.0]]
        t = 0.0
        for i in range(1, n):
            for _ in range(substeps):
                prev = y
                y = rk4_step(deriv, t, y, h)
                t += h
                if y[1] > apex_y:
                    apex_y, apex_t, apex_x = y[1], t, y[0]
                if land_t is None and y[1] <= 0.0 and t > h * 2:
                    frac = prev[1] / (prev[1] - y[1]) if prev[1] != y[1] else 0.0
                    land_t = t - h + frac * h
                    land_x = prev[0] + frac * (y[0] - prev[0])
            t = i * dt
            # Freeze the shot where it landed instead of letting it burrow.
            rows.append([land_x, 0.0] if land_t is not None and t >= land_t
                        else [y[0], max(0.0, y[1])])
        out.append(rows)
        lands.append({"t": land_t if land_t is not None else sim_dur,
                      "x": land_x if land_x is not None else rows[-1][0]})
        apexes.append({"t": apex_t, "x": apex_x, "y": apex_y})

    rows = [a + b for a, b in zip(out[0], out[1])]
    vac_range = v0 * v0 * math.sin(2 * ang) / g      # closed form, for the readout
    return Trajectory(
        ["xv", "yv", "xd", "yd"], _columns(rows), dt, rate, ts, sim_dur,
        {"flight": flight, "lands": lands, "apexes": apexes,
         "range_vacuum_closed_form": vac_range,
         "range_vacuum": lands[0]["x"], "range_drag": lands[1]["x"],
         "drag_k": k, "v0": v0, "angle": ang, "g": g, "step_h": h,
         "reach": max(lands[0]["x"], lands[1]["x"], apexes[0]["y"])},
    )


# ---------------------------------------------------------------- analytic systems

def wave_plan(p: dict) -> dict:
    """1D superposition. Closed form, so the engine evaluates it directly —
    still a pure function of t, and no table needs shipping.

    y(x, t) = sum_i A_i sin(k_i x - w_i t + phase_i),  k = 2 pi / lambda,
    w = 2 pi f  (a left-moving component just carries a negative k).
    """
    kind = p["kind"]
    f1, f2 = p["f1"], p["f2"]
    lam1, lam2 = p["wavelength1"], p["wavelength2"]
    amp = p["amplitude"]
    if kind == "standing":
        f2, lam2 = f1, lam1
        comps = [{"a": amp, "k": TAU / lam1, "w": TAU * f1, "ph": 0.0},
                 {"a": amp, "k": -TAU / lam1, "w": TAU * f1, "ph": 0.0}]
        note = "two identical waves, opposite directions"
    elif kind == "beats":
        comps = [{"a": amp, "k": TAU / lam1, "w": TAU * f1, "ph": 0.0},
                 {"a": amp, "k": TAU / lam1, "w": TAU * f2, "ph": 0.0}]
        note = "same wavelength, close frequencies"
    else:  # interference
        comps = [{"a": amp, "k": TAU / lam1, "w": TAU * f1, "ph": 0.0},
                 {"a": amp, "k": TAU / lam2, "w": TAU * f2, "ph": 0.0}]
        note = "two sources, different wavelengths"
    beat = abs(f1 - f2)
    return {
        "kind": kind, "components": comps, "note": note,
        "f1": f1, "f2": f2, "beat": beat, "amplitude": amp,
        "wavelength1": lam1, "wavelength2": lam2,
        "span": p["span"],
        "node_spacing": lam1 / 2 if kind == "standing" else None,
        "natural_period": (1.0 / beat if beat > 1e-9 else
                           max(1.0 / f1, lam1 / max(f1 * lam1, 1e-9))),
    }


def lissajous_plan(p: dict) -> dict:
    """x = A sin(a t + delta), y = B sin(b t). Closed form; closes after
    2 pi / gcd(a, b) when a and b are integers."""
    a, b = p["a"], p["b"]
    gcd = math.gcd(int(a), int(b))
    period = TAU / gcd
    return {
        "a": a, "b": b, "gcd": gcd,
        "delta": math.radians(p["delta_deg"]), "delta_deg": p["delta_deg"],
        "A": p["A"], "B": p["B"],
        "period": period, "natural_period": period,
        "ratio": f"{a // gcd}:{b // gcd}",
    }


def lissajous_point(plan: dict, t: float) -> tuple[float, float]:
    return (plan["A"] * math.sin(plan["a"] * t + plan["delta"]),
            plan["B"] * math.sin(plan["b"] * t))


def wave_value(plan: dict, x: float, t: float) -> float:
    return sum(c["a"] * math.sin(c["k"] * x - c["w"] * t + c["ph"])
               for c in plan["components"])



# ---------------------------------------------------------------- 3D systems

def lorenz_deriv(sigma: float, rho: float, beta: float):
    """The Lorenz system — the original demonstration that a deterministic,
    three-equation model can be unpredictable."""
    def f(_t, y):
        x, yy, z = y
        return [sigma * (yy - x), x * (rho - z) - yy, x * yy - beta * z]
    return f


def sim_lorenz(p: dict, wall_dur: float, rate: int) -> Trajectory:
    sigma, rho, beta = p["sigma"], p["rho"], p["beta"]
    sim_dur = wall_dur * p["time_scale"]
    n, dt, substeps, h, ts = _grid(wall_dur, rate, sim_dur, 1.0 / 4000)

    deriv = lorenz_deriv(sigma, rho, beta)
    yA = [p["x0"], p["y0"], p["z0"]]
    yB = [p["x0"] + p["delta"], p["y0"], p["z0"]]
    rowsA, _ = _integrate(deriv, yA, n, dt, substeps, h, lambda _t, y: [y[0], y[1], y[2]])
    rowsB, _ = _integrate(deriv, yB, n, dt, substeps, h, lambda _t, y: [y[0], y[1], y[2]])
    rows = [a + b for a, b in zip(rowsA, rowsB)]

    seps = [math.dist(a, b) for a, b in zip(rowsA, rowsB)]
    ext = [max(abs(r[i]) for r in rowsA) for i in range(3)]
    zs = [r[2] for r in rowsA]
    # The two fixed points either side of the origin — the wings' centres.
    fixed_z = rho - 1.0
    fixed_x = math.sqrt(beta * fixed_z) if beta * fixed_z > 0 else 0.0
    return Trajectory(
        ["xa", "ya", "za", "xb", "yb", "zb"], _columns(rows), dt, rate, ts, sim_dur,
        {"sigma": sigma, "rho": rho, "beta": beta,
         "sep0": p["delta"], "sep_max": max(seps),
         "extent": ext, "z_lo": min(zs), "z_hi": max(zs),
         "fixed_x": fixed_x, "fixed_z": fixed_z,
         "step_h": h, "reach": max(ext), "dims": 3},
    )


def spherical_deriv(g: float, L: float):
    """A pendulum free to swing in 3D. State is (θ, θ̇, φ, φ̇) in spherical
    coordinates measured from straight down; φ̇ blows up near θ=0, which is the
    coordinate singularity, not physics — scenes keep θ away from it."""
    def f(_t, y):
        th, thd, _ph, phd = y
        s, c = math.sin(th), math.cos(th)
        if abs(s) < 1e-7:
            s = math.copysign(1e-7, s if s != 0 else 1.0)
        thdd = s * c * phd * phd - (g / L) * s
        phdd = -2.0 * (c / s) * thd * phd
        return [thd, thdd, phd, phdd]
    return f


def sim_spherical_pendulum(p: dict, wall_dur: float, rate: int) -> Trajectory:
    L, g = p["length"], p["g"]
    sim_dur = wall_dur * p["time_scale"]
    n, dt, substeps, h, ts = _grid(wall_dur, rate, sim_dur, 1.0 / 3000)

    th0 = math.radians(p["theta_deg"])
    phd0 = p["spin"]
    y0 = [th0, 0.0, 0.0, phd0]
    deriv = spherical_deriv(g, L)

    def energy(y):
        th, thd, _ph, phd = y
        v2 = L * L * (thd * thd + math.sin(th) ** 2 * phd * phd)
        return 0.5 * v2 - g * L * math.cos(th)

    # Lz = m L² sin²θ · φ̇ is conserved (no torque about the vertical), which is
    # a second, independent check on the integrator.
    def lz(y):
        return L * L * math.sin(y[0]) ** 2 * y[3]

    dE = _Drift(energy(y0))
    dL = _Drift(lz(y0) if abs(lz(y0)) > 1e-12 else 1.0)
    lz0 = lz(y0)

    def emit(_t, y):
        th, _thd, ph, _phd = y
        return [L * math.sin(th) * math.cos(ph),
                L * math.sin(th) * math.sin(ph),
                -L * math.cos(th)]

    def probe(_t, y):
        dE.add(energy(y))
        dL.add(lz(y) if abs(lz0) > 1e-12 else 1.0)

    rows, _ = _integrate(deriv, y0, n, dt, substeps, h, emit, probe=probe)
    cols = _columns(rows)
    ext = [max(abs(v) for v in c) for c in cols]
    return Trajectory(
        ["x", "y", "z"], cols, dt, rate, ts, sim_dur,
        {"length": L, "g": g, "theta0": th0, "spin": phd0,
         "energy": dE.e0, "energy_drift": dE.rel, "lz": lz0, "lz_drift": dL.rel,
         "extent": ext, "step_h": h, "reach": L, "dims": 3},
    )


SIMULATORS = {
    "double_pendulum": sim_double_pendulum,
    "pendulum_wave": sim_pendulum_wave,
    "orbit": sim_orbit,
    "spring": sim_spring,
    "projectile": sim_projectile,
    "lorenz": sim_lorenz,
    "spherical_pendulum": sim_spherical_pendulum,
}

ANALYTIC = {
    "wave": wave_plan,
    "lissajous": lissajous_plan,
}
