/* physicsreel engine — canvas-first physics-simulation renderer.
 *
 * Everything visible is drawn on ONE <canvas> (text included), so canvas-only
 * recorders capture the full frame. Honors the web_animation harness contract:
 *   ?autostart=1  ?seed=N  ?hud=0  ?fixedstep=1  ?loop=0  ?music=0  ?t=SEC
 *   window.__start()  window.__READY__  window.__FATAL__
 *   window.__tick(dt)  window.__seek(t)  window.__DURATION__
 *
 * The physics does NOT run here. It was integrated in Python at generate time
 * (RK4, or velocity-Verlet for the gravitational systems) and ships as a
 * sampled trajectory table in SPEC.sim.data. This engine only interpolates that
 * table, so every frame is a pure function of t: seeking is exact, frame
 * stepping is deterministic, and motion trails come for free by sampling
 * backwards in time. `sampleAt` below is a mirror of spec.sample_at in Python
 * and tests pin the two together — keep them identical.
 *
 * Closed-form systems (wave, lissajous) ship parameters instead of a table and
 * are evaluated directly, which is still a pure function of t.
 *
 * Structure: title card → simulation (with live readouts) → takeaway card.
 * Audio is synthesized (WebAudio).
 */
(() => {
'use strict';

const PARAMS = new URLSearchParams(location.search);
const SPEC = window.SPEC;

function showFatal(title, msg) {
  window.__FATAL__ = title;
  const d = document.createElement('div');
  d.style.cssText = 'position:fixed;inset:0;z-index:99;display:flex;flex-direction:column;' +
    'align-items:center;justify-content:center;gap:14px;text-align:center;padding:32px;' +
    'background:#0a0a12;color:#e8ecff;font-family:system-ui,sans-serif';
  d.innerHTML = '<div style="font-size:13px;letter-spacing:.22em;opacity:.7">' + title + '</div>' +
    '<div style="max-width:520px;line-height:1.8;font-size:13px;opacity:.55">' + (msg || '') + '</div>';
  document.body.appendChild(d);
}

if (!SPEC || !SPEC.sim || !SPEC.system) {
  showFatal('NO SPEC', 'window.SPEC is missing, or has no sim/system.');
  return;
}

const FIXED = PARAMS.get('fixedstep') === '1';
const HUD_OFF = PARAMS.get('hud') === '0';
const AUTOSTART = PARAMS.get('autostart') === '1';
const NO_MUSIC = PARAMS.get('music') === '0' || !(SPEC.music && SPEC.music.enabled);
const SEED = PARAMS.get('seed') !== null ? (parseInt(PARAMS.get('seed'), 10) >>> 0) : (SPEC.seed >>> 0);
let LOOP = (HUD_OFF || FIXED) ? false : PARAMS.get('loop') !== '0';

/* ---------------------------------------------------------------- rng */
function mulberry32(a) {
  a >>>= 0;
  return function () {
    a |= 0; a = a + 0x6D2B79F5 | 0;
    let t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };
}
function rngFor(label) {
  let h = 0x811C9DC5;
  for (let i = 0; i < label.length; i++) { h ^= label.charCodeAt(i); h = Math.imul(h, 0x01000193); }
  const f = mulberry32((SEED ^ h) >>> 0);
  return {
    f, u: (a, b) => a + (b - a) * f(), i: (a, b) => a + Math.floor(f() * (b - a + 1)),
    pick: (arr) => arr[(f() * arr.length) | 0], chance: (p) => f() < p,
  };
}

/* ---------------------------------------------------------------- utils */
const TAU = Math.PI * 2;
const clamp = (v, a = 0, b = 1) => v < a ? a : v > b ? b : v;
const lerp = (a, b, t) => a + (b - a) * t;
const eQuint = (t) => 1 - Math.pow(1 - t, 5);
const eExpo = (t) => t >= 1 ? 1 : 1 - Math.pow(2, -10 * t);
const smooth = (t) => t * t * (3 - 2 * t);

function hexRgb(hx) {
  hx = hx.replace('#', '');
  return [parseInt(hx.slice(0, 2), 16), parseInt(hx.slice(2, 4), 16), parseInt(hx.slice(4, 6), 16)];
}
const rgba = (hx, a) => { const c = hexRgb(hx); return `rgba(${c[0]},${c[1]},${c[2]},${a})`; };
function mixHex(a, b, t) {
  const x = hexRgb(a), y = hexRgb(b);
  const c = x.map((v, i) => Math.round(v + (y[i] - v) * t));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

/* ---------------------------------------------------------------- canvas */
const canvas = document.getElementById('stage');
const ctx = canvas.getContext('2d', { alpha: false });
if (!ctx) { showFatal('NO 2D CONTEXT', 'This browser refused a 2d canvas context.'); return; }

let W = 0, H = 0, DPR = 1, BASE = 0;
const L = (() => { const c = document.createElement('canvas'); return { c, x: c.getContext('2d') }; })();

function sizeAll() {
  W = window.innerWidth; H = window.innerHeight;
  DPR = FIXED ? 1 : Math.min(window.devicePixelRatio || 1, 2);
  BASE = Math.min(W, H);
  for (const [c, x] of [[canvas, ctx], [L.c, L.x]]) {
    c.width = Math.round(W * DPR); c.height = Math.round(H * DPR);
    x.setTransform(DPR, 0, 0, DPR, 0, 0);
  }
  canvas.style.width = W + 'px'; canvas.style.height = H + 'px';
}

const P = SPEC.palette;
const F = SPEC.fonts;
const SIM = SPEC.sim;                 // trajectory table, or an analytic plan
const SYS = SPEC.system;
const PR = SPEC.params;               // resolved, validated scene parameters
const ST = SIM.stats || {};           // measured physics (energy, periods, ...)
const PLAN = SIM.plan || null;        // closed-form systems only
const TL = SPEC.timeline;
const BG = SPEC.bg;
const TABLE = SIM.kind === 'table';
const CONS = SPEC.conserves ? 'conserves ' + SPEC.conserves : '';

function fontStr(role, px, o = {}) {
  const fam = role === 'display' ? F.display : F.body;
  const fb = role === 'display' ? (F.display_fallback || 'serif') : (F.body_fallback || 'sans-serif');
  const w = o.w || (role === 'display' ? (F.display_weight || 600) : (F.body_weight || 400));
  return (o.i ? 'italic ' : '') + w + ' ' + px + 'px "' + fam + '", ' + fb;
}
const margins = () => ({ x: Math.max(40, W * 0.085), top: H * 0.10, bot: H * 0.12 });
const upperIf = (s) => F.title_case === 'upper' ? String(s).toUpperCase() : String(s);
const seriesCol = (ci) => P.series[ci % P.series.length];

/* ---------------------------------------------------------------- timeline */
const DUR = SPEC.duration;
window.__DURATION__ = DUR;
const T1 = TL.title_dur, T2 = TL.title_dur + TL.sim_dur;
const XF = 0.7; // section crossfade

/* ---------------------------------------------------------------- format */
/* Physical quantities, not money: fixed significant-ish decimals, thin
 * thousands separators, and a compact form only for genuinely large numbers. */
function fmtValue(v, dec) {
  if (!isFinite(v)) return '—';
  const d = dec === undefined ? (Number.isInteger(v) ? 0 : 2) : dec;
  const av = Math.abs(v);
  if (av >= 1e6) {
    for (const [u, suf] of [[1e12, 'T'], [1e9, 'B'], [1e6, 'M']]) {
      if (av >= u) {
        let m = (v / u).toFixed(Math.abs(v / u) < 10 ? 1 : 0);
        if (m.endsWith('.0')) m = m.slice(0, -2);
        return m + suf;
      }
    }
  }
  return v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}

/* 1.24e-08 reads better than 0.0000000124 for drift figures. */
function fmtSci(v, sig) {
  if (!isFinite(v)) return '—';
  if (v === 0) return '0';
  const av = Math.abs(v);
  if (av >= 1e-3 && av < 1e5) return fmtValue(v, av < 1 ? 3 : 2);
  const e = Math.floor(Math.log10(av));
  const m = v / Math.pow(10, e);
  return m.toFixed(sig === undefined ? 2 : sig) + 'e' + (e < 0 ? '' : '+') + e;
}

/* ---------------------------------------------------------------- text layout */
function wrapText(x2, text, maxW) {
  const words = String(text).split(/\s+/).filter(Boolean);
  const lines = []; let cur = [], curW = 0;
  const spaceW = x2.measureText(' ').width;
  for (const w of words) {
    const ww = x2.measureText(w).width;
    if (cur.length && curW + spaceW + ww > maxW) { lines.push({ words: cur, width: curW }); cur = []; curW = 0; }
    if (cur.length) curW += spaceW;
    cur.push({ t: w, w: ww, x: curW });
    curW += ww;
  }
  if (cur.length) lines.push({ words: cur, width: curW });
  return lines;
}

function fitBlock(x2, text, o) {
  const lh = o.lh || 1.16, tracking = o.tracking || 0;
  let lo = o.minPx || 13, hi = Math.max(lo, Math.round(o.maxPx));
  const test = (px) => {
    x2.letterSpacing = (tracking * px) + 'px';
    x2.font = o.font(px);
    const lines = wrapText(x2, text, o.maxW);
    const fitsW = lines.every(Ln => Ln.width <= o.maxW + 0.5);
    const fitsH = lines.length * px * lh <= o.maxH;
    return fitsW && fitsH ? lines : null;
  };
  let best = test(lo) || [{ words: [{ t: String(text), w: o.maxW, x: 0 }], width: o.maxW }];
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    const r = test(mid);
    if (r) { lo = mid; best = r; } else hi = mid - 1;
  }
  x2.letterSpacing = (tracking * lo) + 'px';
  x2.font = o.font(lo);
  best = test(lo) || best;
  return { px: lo, lines: best, h: best.length * lo * lh, lh, tracking };
}

function toTokens(fit, cx, y0) {
  const out = [];
  fit.lines.forEach((Ln, li) => {
    const lx = cx - Ln.width / 2;
    const y = y0 + li * fit.px * fit.lh + fit.px * 0.82;
    for (const w of Ln.words) out.push({ t: w.t, x: lx + w.x, y });
  });
  return out;
}

function drawGlowText(x2, text, x, y, px, col) {
  x2.save();
  x2.shadowColor = col || P.accent; x2.shadowBlur = px * 0.45;
  x2.globalAlpha *= 0.85; x2.fillText(text, x, y);
  x2.shadowBlur = px * 0.16; x2.fillText(text, x, y);
  x2.restore();
}

/* Word-by-word rise reveal for fitted blocks. */
function drawWordReveal(x2, b, base) {
  x2.save();
  x2.textBaseline = 'alphabetic';
  x2.letterSpacing = ((b.tracking || 0) * b.px) + 'px';
  x2.font = b.font;
  b.tokens.forEach((tok, k) => {
    const p = clamp((base - k * 0.07) / 0.6);
    if (p <= 0) return;
    const e = eQuint(p);
    x2.globalAlpha = e;
    x2.fillStyle = b.color;
    const yy = tok.y + (1 - e) * b.px * 0.45;
    if (b.glow) drawGlowText(x2, tok.t, tok.x, yy, b.px);
    x2.fillText(tok.t, tok.x, yy);
  });
  x2.restore();
}

/* Letter-tracking settle reveal for single lines (kickers, CTAs). */
function drawTracking(x2, o, base) {
  const p = clamp(base / 0.8);
  if (p <= 0) return;
  const e = eQuint(p);
  x2.save();
  x2.textBaseline = 'alphabetic';
  const spacing = (o.tracking || 0.3) * o.px + (1 - e) * o.px * 0.22;
  x2.letterSpacing = spacing + 'px';
  x2.font = fontStr(o.role || 'body', o.px, { w: o.weight || 600 });
  const w = x2.measureText(o.text).width;
  x2.globalAlpha = e * (o.alpha === undefined ? 1 : o.alpha);
  x2.fillStyle = o.color;
  x2.fillText(o.text, (o.cx === undefined ? W / 2 : o.cx) - w / 2, o.y);
  x2.restore();
}

function rrectPath(x2, x, y, w, h, r) {
  x2.beginPath();
  if (x2.roundRect) x2.roundRect(x, y, w, h, r);
  else x2.rect(x, y, w, h);
}

/* ---------------------------------------------------------------- layouts */
let LAY = null;

function buildLayouts() {
  const m = margins();
  const maxW = W - m.x * 2;
  const x2 = L.x;
  x2.save();
  const lay = {};

  // Title card
  {
    const kick = (SPEC.kicker || SYS.replace(/_/g, ' ')).toUpperCase();
    const tFit = fitBlock(x2, upperIf(SPEC.title), {
      maxW: maxW, maxH: H * 0.34, maxPx: BASE * (F.title_case === 'upper' ? 0.105 : 0.13),
      font: (px) => fontStr('display', px), lh: 1.10,
      tracking: F.title_case === 'upper' ? 0.015 : 0,
    });
    const y0 = H * 0.44 - tFit.h / 2;
    lay.title = {
      kick, kickPx: clamp(BASE * 0.026, 13, 30),
      fit: tFit, y0,
      tokens: toTokens(tFit, W / 2, y0),
      font: fontStr('display', tFit.px),
      barY: y0 + tFit.h + BASE * 0.045,
    };
    if (CONS) {
      const sPx = clamp(BASE * 0.018, 11, 22);
      x2.letterSpacing = (sPx * 0.08) + 'px'; x2.font = fontStr('body', sPx, { w: 500 });
      let ct = CONS;
      while (ct.length > 12 && x2.measureText(ct).width > maxW * 0.9) ct = ct.slice(0, -2);
      if (ct !== CONS) ct = ct.trimEnd() + '…';
      lay.title.source = { text: ct, px: sPx, w: x2.measureText(ct).width };
    }
  }

  // Viz header (persistent small title) + source line
  {
    const hPx = clamp(BASE * 0.024, 12, 30);
    x2.letterSpacing = (hPx * 0.14) + 'px';
    x2.font = fontStr('body', hPx, { w: 600 });
    let ht = upperIf(SPEC.title);
    while (ht.length > 8 && x2.measureText(ht).width > maxW) ht = ht.slice(0, -2);
    if (ht !== upperIf(SPEC.title)) ht = ht.trimEnd() + '…';
    lay.header = { text: ht, px: hPx, w: x2.measureText(ht).width, y: H * 0.105 };
    if (CONS) {
      const sPx = clamp(BASE * 0.0155, 10, 19);
      x2.letterSpacing = (sPx * 0.06) + 'px'; x2.font = fontStr('body', sPx, { w: 500 });
      let ct = CONS;
      while (ct.length > 12 && x2.measureText(ct).width > maxW) ct = ct.slice(0, -2);
      if (ct !== CONS) ct = ct.trimEnd() + '…';
      lay.srcLine = { text: ct, px: sPx, w: x2.measureText(ct).width };
    }
  }

  // Outro card
  {
    const tFit = fitBlock(x2, SPEC.takeaway, {
      maxW: maxW * 0.94, maxH: H * 0.32, maxPx: BASE * 0.072,
      font: (px) => fontStr('display', px), lh: 1.24,
    });
    const ctaPx = clamp(BASE * 0.027, 13, 30);
    const total = tFit.h + (SPEC.cta ? ctaPx * 3.4 : BASE * 0.05);
    const y0 = H * 0.45 - total / 2;
    lay.outro = {
      fit: tFit, y0, tokens: toTokens(tFit, W / 2, y0),
      font: fontStr('display', tFit.px),
      barY: y0 + tFit.h + BASE * 0.04,
      ctaPx, ctaY: y0 + tFit.h + BASE * 0.085,
    };
  }

  // The simulation stage: a box between the header and the readout strip,
  // sized to the CONTENT's own aspect ratio and then centred. A fixed square
  // left a flat orbit (or a shallow trajectory) floating in dead space.
  {
    const top = H * 0.155, bot = H * 0.775;
    const boxW = maxW, boxH = bot - top;
    let asp;                                  // content width / height
    if (SYS === 'orbit') {
      const ex = tableExtent(ST.bodies);
      asp = clamp(ex.x / ex.y, 0.6, 3.4);
    } else if (SYS === 'projectile') {
      const apexMax = Math.max(ST.apexes[0].y, ST.apexes[1].y, 1e-6);
      asp = clamp(ST.range_vacuum / (apexMax * 1.55), 0.8, 3.4);
    } else if (SYS === 'wave') {
      asp = 1.30;
    } else if (SYS === 'spring') {
      asp = 1.15;
    } else {
      asp = 1.0;                              // pendulums, lissajous: square
    }
    let w = boxW, h = w / asp;
    if (h > boxH) { h = boxH; w = h * asp; }
    lay.stage = {
      x: W / 2 - w / 2, w,
      y: top + (boxH - h) / 2, h,
      cx: W / 2, top, bot,
    };
    lay.stage.cy = lay.stage.y + h / 2;
  }

  // Readout chips — the educational payload. Two columns, bottom strip.
  {
    const keys = SPEC.readouts || [];
    const px = clamp(BASE * 0.0225, 11, 26);
    const lblPx = clamp(BASE * 0.0155, 9, 18);
    const rowH = px * 3.35;
    const cols = keys.length > 2 ? 2 : 1;
    const colW = (maxW - (cols - 1) * BASE * 0.03) / cols;
    const rows = Math.ceil(keys.length / cols);
    const y0 = H * 0.815;
    lay.readouts = { keys, px, lblPx, rowH, cols, colW, rows, y0, x0: m.x };
  }

  x2.restore();
  LAY = lay;
}

/* ---------------------------------------------------------------- cards */
function drawTitleCard(x2, t) {
  const c = LAY.title;
  drawTracking(x2, {
    text: c.kick, px: c.kickPx, y: c.y0 - c.kickPx * 2.4,
    color: P.accent, tracking: 0.32, weight: 600,
  }, t - 0.1);
  drawWordReveal(x2, {
    tokens: c.tokens, px: c.fit.px, tracking: c.fit.tracking,
    font: c.font, color: P.ink, glow: !!BG.glow,
  }, t - 0.3);
  const e = eQuint(clamp((t - 0.75) / 0.6));
  if (e > 0) {
    x2.save();
    x2.fillStyle = P.accent; x2.globalAlpha = 0.95;
    const w = BASE * 0.14 * e;
    x2.fillRect(W / 2 - w / 2, c.barY, w, Math.max(3, BASE * 0.006));
    x2.restore();
  }
  if (c.source) {
    const p = clamp((t - 1.1) / 0.7);
    if (p > 0) {
      x2.save();
      x2.globalAlpha = eQuint(p) * 0.8;
      x2.fillStyle = P.dim;
      x2.letterSpacing = (c.source.px * 0.08) + 'px';
      x2.font = fontStr('body', c.source.px, { w: 500 });
      x2.fillText(c.source.text, W / 2 - c.source.w / 2, c.barY + BASE * 0.07);
      x2.restore();
    }
  }
}

function drawOutro(x2, t) {
  const c = LAY.outro;
  drawWordReveal(x2, {
    tokens: c.tokens, px: c.fit.px, tracking: c.fit.tracking,
    font: c.font, color: P.ink, glow: !!BG.glow,
  }, t - 0.15);
  const e = eQuint(clamp((t - 0.7) / 0.6));
  if (e > 0) {
    x2.save();
    x2.fillStyle = P.accent; x2.globalAlpha = 0.95;
    const w = BASE * 0.16 * e * (1 + 0.06 * Math.sin(t * 2.2));
    x2.fillRect(W / 2 - w / 2, c.barY, w, Math.max(3, BASE * 0.006));
    x2.restore();
  }
  if (SPEC.cta) {
    drawTracking(x2, {
      text: SPEC.cta.toUpperCase(), px: c.ctaPx, y: c.ctaY + c.ctaPx,
      color: P.accent, tracking: 0.3, weight: 600,
    }, t - 0.9);
  }
}

/* ---------------------------------------------------------------- viz chrome */
function drawVizChrome(x2, t) {
  const hd = LAY.header;
  const p = eQuint(clamp(t / 0.6));
  x2.save();
  x2.globalAlpha = p;
  x2.fillStyle = P.ink;
  x2.letterSpacing = (hd.px * 0.14) + 'px';
  x2.font = fontStr('body', hd.px, { w: 600 });
  x2.fillText(hd.text, W / 2 - hd.w / 2, hd.y);
  x2.fillStyle = P.accent;
  const bw = BASE * 0.07 * p;
  x2.fillRect(W / 2 - bw / 2, hd.y + hd.px * 0.9, bw, Math.max(2, BASE * 0.004));
  if (LAY.srcLine) {
    x2.globalAlpha = p * 0.75;
    x2.fillStyle = P.dim;
    x2.letterSpacing = (LAY.srcLine.px * 0.06) + 'px';
    x2.font = fontStr('body', LAY.srcLine.px, { w: 500 });
    x2.fillText(LAY.srcLine.text, W / 2 - LAY.srcLine.w / 2, H * 0.955);
  }
  x2.restore();
}

/* ---------------------------------------------------------------- sampling */
/* Mirror of spec.sample_at in Python (Catmull-Rom, clamped at both ends).
 * tests/test_sampler.py pins the two together — change both or neither. */
function sampleAt(tau) {
  const data = SIM.data, n = SIM.n;
  if (n === 1) return data.map((c) => c[0]);
  let f = tau / SIM.dt;
  if (!(f > 0)) f = 0;
  if (f > n - 1) f = n - 1;
  const i = Math.floor(f);
  if (i >= n - 1) return data.map((c) => c[n - 1]);
  const u = f - i;
  const i0 = Math.max(0, i - 1), i2 = Math.min(n - 1, i + 1), i3 = Math.min(n - 1, i + 2);
  const out = [];
  for (const c of data) {
    const p0 = c[i0], p1 = c[i], p2 = c[i2], p3 = c[i3];
    out.push(0.5 * ((2 * p1)
      + (-p0 + p2) * u
      + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u * u
      + (-p0 + 3 * p1 - 3 * p2 + p3) * u * u * u));
  }
  return out;
}
/* Wall seconds into the simulation section → physical state. */
const simTime = (tv) => Math.max(0, tv) * SIM.time_scale;
const sampleWall = (tv) => sampleAt(simTime(tv));

/* Fade the stage in once, so the physics does not pop on. */
const stageIn = (tv) => eQuint(clamp(tv / 0.7));

/* ---------------------------------------------------------------- readouts */
/* Greek letters must not be uppercased: 'ζ' → 'Ζ' looks like a Latin Z, and
 * 'ω' → 'Ω' changes the quantity being named. Touch ASCII only. */
const asciiUpper = (s2) => String(s2).replace(/[a-z]/g, (c) => c.toUpperCase());

function readoutFor(key, tv, st) {
  switch (key) {
    case 'theta1':
      return ['upper angle θ₁', fmtValue(st[0] * 180 / Math.PI, 1) + '°'];
    case 'separation': {
      const sep = Math.abs(st[0] - st[2]);
      return ['twin separation', sep < 0.01 ? fmtSci(sep) + ' rad' : fmtValue(sep, 3) + ' rad'];
    }
    case 'energy':
      return ['energy drift', fmtSci(ST.energy_drift) + ' (conserved)'];
    case 'pendulums':
      return ['pendulums', String(PR.n)];
    case 'periods':
      return ['period range', fmtValue(ST.period_min, 2) + '–' + fmtValue(ST.period_max, 2) + ' s'];
    case 'cycle':
      return ['re-sync cycle', fmtValue(ST.cycle, 1) + ' s'];
    case 'bodies':
      return ['bodies', String(ST.bodies) + (PR.preset === 'figure_eight' ? ' · figure-eight' : '')];
    case 'orbit_energy':
      return ['total energy', fmtValue(ST.energy, 3)];
    case 'drift':
      return ['energy drift', fmtSci(ST.energy_drift) + ' (symplectic)'];
    case 'orbit_period':
      return ['orbital period', fmtValue(ST.period, 2) + ' s'];
    case 'zeta':
      return ST.setups.length > 1
        ? ['damping ζ', ST.setups.map((s2) => fmtValue(s2.zeta, 2)).join('  ·  ')]
        : ['damping ζ', fmtValue(ST.setups[0].zeta, 2) + ' · ' + ST.setups[0].label];
    case 'omega_n':
      return ['natural ωₙ', fmtValue(ST.wn, 2) + ' rad/s'];
    case 'displacement':
      return ['displacement', fmtValue(st[0], 3) + ' m'];
    case 'launch':
      return ['launch', fmtValue(PR.v0, 0) + ' m/s at ' + fmtValue(PR.angle_deg, 0) + '°'];
    case 'drag':
      return ['drag k', fmtValue(PR.drag_k, 3) + ' 1/m'];
    case 'ranges':
      return ['range vacuum vs drag',
        fmtValue(ST.range_vacuum, 1) + ' m  vs  ' + fmtValue(ST.range_drag, 1) + ' m'];
    case 'slowmo':
      return ['playback', fmtValue(SIM.time_scale, 2) + '× real time'];
    case 'freqs':
      return ['frequencies', fmtValue(PLAN.f1, 2) + ' / ' + fmtValue(PLAN.f2, 2) + ' Hz'];
    case 'beat':
      return PLAN.beat > 1e-9
        ? ['beat', fmtValue(PLAN.beat, 2) + ' Hz · every ' + fmtValue(1 / PLAN.beat, 1) + ' s']
        : ['superposition', PLAN.note];
    case 'wavelength':
      return PLAN.node_spacing
        ? ['node spacing', fmtValue(PLAN.node_spacing, 2) + ' m']
        : ['wavelength', fmtValue(PLAN.wavelength1, 2) + ' m'];
    case 'lorenz_params':
      return ['parameters', 'σ ' + fmtValue(PR.sigma, 0) + '   ρ ' + fmtValue(PR.rho, 0)
                            + '   β ' + fmtValue(PR.beta, 2)];
    case 'lorenz_sep': {
      const d = Math.hypot(st[0] - st[3], st[1] - st[4], st[2] - st[5]);
      return ['twin separation', d < 0.01 ? fmtSci(d) : fmtValue(d, 2)];
    }
    case 'attractor':
      return ['unstable fixed points', '±' + fmtValue(ST.fixed_x, 2)
                                       + ',  z ' + fmtValue(ST.fixed_z, 0)];
    case 'tilt': {
      const th = Math.atan2(Math.hypot(st[0], st[1]), -st[2]) * 180 / Math.PI;
      return ['tilt θ', fmtValue(th, 1) + '°'];
    }
    case 'spin_rate':
      return ['azimuthal spin φ̇', fmtValue(PR.spin, 2) + ' rad/s'];
    case 'lz_drift':
      return ['Lz drift', fmtSci(ST.lz_drift) + ' (conserved)'];
    case 'ratio':
      return ['frequency ratio', PLAN.ratio];
    case 'phase':
      return ['phase δ', fmtValue(PLAN.delta_deg, 0) + '°'];
    case 'progress': {
      const turns = simTime(tv) / PLAN.period;
      return ['traversals', fmtValue(turns, 2) + ' / ' + fmtValue(PR.cycles, 2)];
    }
    default:
      return [key, '—'];
  }
}

function drawReadouts(x2, tv, st) {
  const R = LAY.readouts;
  if (!R || !R.keys.length) return;
  x2.save();
  x2.textBaseline = 'alphabetic';
  R.keys.forEach((key, k) => {
    const appear = eQuint(clamp((tv - 0.45 - k * 0.11) / 0.55));
    if (appear <= 0) return;
    const cx = k % R.cols, cy = (k / R.cols) | 0;
    const x = R.x0 + cx * (R.colW + BASE * 0.03);
    const y = R.y0 + cy * R.rowH;
    let pair;
    try { pair = readoutFor(key, tv, st); } catch (e) { pair = [key, '—']; }
    x2.globalAlpha = appear * 0.62;
    x2.fillStyle = P.dim;
    x2.letterSpacing = (R.lblPx * 0.16) + 'px';
    x2.font = fontStr('body', R.lblPx, { w: 600 });
    x2.fillText(asciiUpper(String(pair[0])), x, y + (1 - appear) * 6);
    x2.globalAlpha = appear;
    x2.fillStyle = P.ink;
    x2.letterSpacing = '0px';
    x2.font = fontStr('body', R.px, { w: 500 });
    let val = String(pair[1]);
    while (val.length > 4 && x2.measureText(val).width > R.colW) val = val.slice(0, -2);
    x2.fillText(val, x, y + R.px * 1.5 + (1 - appear) * 6);
    // accent tick
    x2.globalAlpha = appear * 0.9;
    x2.fillStyle = P.accent;
    x2.fillRect(x, y - R.lblPx * 1.35, Math.max(2, BASE * 0.018) * appear, Math.max(2, BASE * 0.0035));
  });
  x2.restore();
}

/* ---------------------------------------------------------------- helpers */
/* Largest |x| and |y| reached by any body, straight out of the trajectory
 * table — lets a wide orbit fill a portrait frame instead of being sized by a
 * single worst-case radius. */
function tableExtent(bodies) {
  let mx = 1e-9, my = 1e-9;
  for (let i = 0; i < bodies; i++) {
    for (const v of SIM.data[2 * i]) { const a = Math.abs(v); if (a > mx) mx = a; }
    for (const v of SIM.data[2 * i + 1]) { const a = Math.abs(v); if (a > my) my = a; }
  }
  return { x: mx, y: my };
}

/* Furthest the double pendulum's lower tip actually gets from the pivot. */
function tipRadius() {
  const l1 = PR.l1, l2 = PR.l2;
  let best = 1e-9;
  const A = SIM.data[0], B = SIM.data[1];
  for (let i = 0; i < A.length; i++) {
    const x = l1 * Math.sin(A[i]) + l2 * Math.sin(B[i]);
    const y = l1 * Math.cos(A[i]) + l2 * Math.cos(B[i]);
    const r = Math.sqrt(x * x + y * y);
    if (r > best) best = r;
  }
  return best;
}

/* A fading polyline built by sampling the table backwards in time. Trails are
 * free here precisely because the whole trajectory is already known. */
function drawTrail(x2, tv, back, steps, pick, col, width, alpha) {
  const pts = [];
  for (let k = steps; k >= 0; k--) {
    const tt = tv - back * (k / steps);
    if (tt < 0) continue;
    pts.push([pick(sampleWall(tt)), 1 - k / steps]);
  }
  if (pts.length < 2) return;
  x2.save();
  x2.lineCap = 'round'; x2.lineJoin = 'round';
  x2.lineWidth = width;
  for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1][0], b = pts[i][0];
    x2.globalAlpha = alpha * Math.pow(pts[i][1], 1.7);
    x2.strokeStyle = col;
    x2.beginPath(); x2.moveTo(a[0], a[1]); x2.lineTo(b[0], b[1]); x2.stroke();
  }
  x2.restore();
}

function drawBob(x2, x, y, r, col, glow) {
  x2.save();
  if (glow) { x2.shadowColor = col; x2.shadowBlur = r * 1.5; }
  x2.fillStyle = col;
  x2.beginPath(); x2.arc(x, y, r, 0, TAU); x2.fill();
  x2.restore();
}

function drawRod(x2, x1, y1, x2p, y2p, col, w) {
  x2.save();
  x2.strokeStyle = col; x2.lineWidth = w; x2.lineCap = 'round';
  x2.beginPath(); x2.moveTo(x1, y1); x2.lineTo(x2p, y2p); x2.stroke();
  x2.restore();
}

/* A drawn coil spring between two points — n zig-zags, honest rest length. */
function drawSpring(x2, x, y0, y1, coils, amp, col, w) {
  x2.save();
  x2.strokeStyle = col; x2.lineWidth = w; x2.lineJoin = 'round';
  x2.beginPath();
  x2.moveTo(x, y0);
  const span = y1 - y0, lead = Math.min(Math.abs(span) * 0.14, amp * 1.2);
  const cy0 = y0 + Math.sign(span) * lead, cy1 = y1 - Math.sign(span) * lead;
  x2.lineTo(x, cy0);
  const seg = (cy1 - cy0) / (coils * 2);
  for (let i = 0; i < coils * 2; i++) {
    x2.lineTo(x + (i % 2 === 0 ? amp : -amp), cy0 + seg * (i + 0.5));
  }
  x2.lineTo(x, cy1); x2.lineTo(x, y1);
  x2.stroke();
  x2.restore();
}

/* ---------------------------------------------------------------- double pendulum */
function drawDoublePendulum(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const st = sampleWall(tv);
  // Frame from the radius the trajectory actually uses, not the worst case:
  // a pendulum that never fully extends would otherwise render small.
  const scale = (Math.min(S.w, S.h) * 0.47) / tipRadius();
  // Pivot above centre: the bob spends most of its time below the pivot,
  // so this centres the *motion* rather than the mounting point.
  const pxv = S.cx, pyv = S.cy - S.h * 0.10;
  const l1 = PR.l1 * scale, l2 = PR.l2 * scale;
  const tip = (s, o) => {
    const x1 = pxv + l1 * Math.sin(s[o]), y1 = pyv + l1 * Math.cos(s[o]);
    return [x1 + l2 * Math.sin(s[o + 1]), y1 + l2 * Math.cos(s[o + 1])];
  };
  const joint = (s, o) => [pxv + l1 * Math.sin(s[o]), pyv + l1 * Math.cos(s[o])];

  x2.save();
  x2.globalAlpha = e;
  drawTrail(x2, tv, 2.2, 80, (s) => tip(s, 2), P.accent2, Math.max(2, BASE * 0.0055), 0.5 * e);
  drawTrail(x2, tv, 2.2, 80, (s) => tip(s, 0), P.accent, Math.max(2, BASE * 0.007), 0.85 * e);

  const rodW = Math.max(2.5, BASE * 0.0075);
  const bobR = Math.max(5, BASE * 0.019);
  // twin second so the "original" reads on top
  for (const [o, col, al] of [[2, P.accent2, 0.62], [0, P.accent, 1.0]]) {
    const j = joint(st, o), t2 = tip(st, o);
    x2.globalAlpha = e * al;
    drawRod(x2, pxv, pyv, j[0], j[1], col, rodW);
    drawRod(x2, j[0], j[1], t2[0], t2[1], col, rodW);
    drawBob(x2, j[0], j[1], bobR * 0.82, col, !!BG.glow);
    drawBob(x2, t2[0], t2[1], bobR, col, !!BG.glow);
  }
  x2.globalAlpha = e;
  x2.fillStyle = P.ink;
  x2.beginPath(); x2.arc(pxv, pyv, Math.max(3, BASE * 0.008), 0, TAU); x2.fill();
  x2.restore();

  drawReadouts(x2, tv, st);
}

/* ---------------------------------------------------------------- pendulum wave */
function drawPendulumWave(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const st = sampleWall(tv);
  const n = PR.n, lens = ST.lengths;
  const maxL = Math.max.apply(null, lens);
  // The longest pendulum sweeps ±L·sin(amplitude) horizontally. The pivot row
  // has to be inset by that, or the end pendulums swing outside the canvas.
  let scale = (S.h * 0.90) / maxL;
  const swingAt = (sc) => maxL * sc * Math.sin(ST.amplitude);
  const swingCap = S.w * 0.26;
  if (swingAt(scale) > swingCap) scale *= swingCap / swingAt(scale);
  const swing = swingAt(scale);
  const rowX = S.x + swing, rowW = S.w - 2 * swing;
  const rowY = S.y + S.h * 0.05;
  const bobR = Math.max(3.5, Math.min(BASE * 0.016, (rowW / n) * 0.36));

  x2.save();
  x2.globalAlpha = e * 0.5;
  x2.strokeStyle = P.dim; x2.lineWidth = Math.max(1.5, BASE * 0.003);
  x2.beginPath(); x2.moveTo(S.x, rowY); x2.lineTo(S.x + S.w, rowY); x2.stroke();

  for (let i = 0; i < n; i++) {
    const px2 = rowX + rowW * ((i + 0.5) / n);
    const Lp = lens[i] * scale;
    const th = st[i];
    const bx = px2 + Lp * Math.sin(th), by = rowY + Lp * Math.cos(th);
    const col = seriesCol(i);
    const ap = e * eQuint(clamp((tv - 0.25 - i * 0.035) / 0.5));
    x2.globalAlpha = ap * 0.45;
    drawRod(x2, px2, rowY, bx, by, col, Math.max(1.2, BASE * 0.0022));
    x2.globalAlpha = ap;
    drawBob(x2, bx, by, bobR, col, !!BG.glow);
  }
  x2.restore();

  drawReadouts(x2, tv, st);
}

/* ---------------------------------------------------------------- orbit */
function drawOrbit(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const st = sampleWall(tv);
  const nb = ST.bodies;
  const ex = tableExtent(nb);
  const scale = Math.min(S.w * 0.46 / ex.x, S.h * 0.46 / ex.y);
  const at = (s, i) => [S.cx + s[2 * i] * scale, S.cy + s[2 * i + 1] * scale];
  const back = Math.min(ST.period * 0.95 / Math.max(SIM.time_scale, 1e-9), tv + 0.001);
  const mMax = Math.max.apply(null, ST.masses);

  x2.save();
  x2.globalAlpha = e;
  for (let i = 0; i < nb; i++) {
    drawTrail(x2, tv, back, 110, (s) => at(s, i), seriesCol(i),
              Math.max(1.8, BASE * 0.0045), 0.7 * e);
  }
  for (let i = 0; i < nb; i++) {
    const q = at(st, i);
    const r = Math.max(4, BASE * 0.013 * Math.pow(ST.masses[i] / mMax, 1 / 3) + BASE * 0.005);
    x2.globalAlpha = e;
    drawBob(x2, q[0], q[1], r, seriesCol(i), !!BG.glow);
  }
  x2.restore();

  drawReadouts(x2, tv, st);
}

/* ---------------------------------------------------------------- spring */
function drawSpringSystem(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const st = sampleWall(tv);
  const setups = ST.setups, k = setups.length;
  const span = Math.max(ST.span, 1e-6);
  const colW = S.w / k;
  const anchorY = S.y + S.h * 0.05;
  const restY = S.y + S.h * 0.30;
  const travel = S.h * 0.17;
  const massW = Math.min(colW * 0.30, BASE * 0.075);

  x2.save();
  x2.globalAlpha = e * 0.55;
  x2.strokeStyle = P.dim; x2.lineWidth = Math.max(1.5, BASE * 0.003);
  x2.beginPath(); x2.moveTo(S.x, anchorY); x2.lineTo(S.x + S.w, anchorY); x2.stroke();

  for (let j = 0; j < k; j++) {
    const cx = S.x + colW * (j + 0.5);
    const y = restY + (st[j] / span) * travel;
    const col = seriesCol(j);
    x2.globalAlpha = e * 0.85;
    drawSpring(x2, cx, anchorY, y - massW * 0.5, 7, massW * 0.30, col,
               Math.max(1.6, BASE * 0.0032));
    x2.globalAlpha = e;
    x2.fillStyle = col;
    rrectPath(x2, cx - massW / 2, y - massW / 2, massW, massW, massW * 0.18);
    x2.fill();
    // rest line
    x2.globalAlpha = e * 0.28;
    x2.strokeStyle = P.ink; x2.lineWidth = 1;
    x2.setLineDash([4, 5]);
    x2.beginPath(); x2.moveTo(cx - colW * 0.32, restY); x2.lineTo(cx + colW * 0.32, restY); x2.stroke();
    x2.setLineDash([]);
    if (k > 1) {
      const lp = clamp(BASE * 0.017, 10, 20);
      x2.globalAlpha = e * 0.85;
      x2.fillStyle = P.dim;
      x2.letterSpacing = (lp * 0.10) + 'px';
      x2.font = fontStr('body', lp, { w: 600 });
      const lbl = setups[j].label.toUpperCase();
      x2.fillText(lbl, cx - x2.measureText(lbl).width / 2, S.y + S.h * 0.545);
      x2.letterSpacing = '0px';
    }
  }

  // Displacement traces: the graph is the physics lesson, so it gets real room.
  const gy = S.y + S.h * 0.62, gh = S.h * 0.34;
  const gx = S.x, gw = S.w;
  x2.globalAlpha = e * 0.35;
  x2.strokeStyle = P.ink; x2.lineWidth = 1;
  x2.beginPath(); x2.moveTo(gx, gy + gh / 2); x2.lineTo(gx + gw, gy + gh / 2); x2.stroke();
  const totalWall = TL.sim_dur;
  const steps = 240;
  const nowFrac = clamp(tv / totalWall);
  for (let j = 0; j < k; j++) {
    x2.globalAlpha = e * 0.95;
    x2.strokeStyle = seriesCol(j);
    x2.lineWidth = Math.max(1.8, BASE * 0.0035);
    x2.lineJoin = 'round';
    x2.beginPath();
    let first = true;
    for (let i = 0; i <= steps; i++) {
      const frac = nowFrac * (i / steps);
      const s2 = sampleWall(frac * totalWall);
      const X = gx + gw * frac;
      const Y = gy + gh / 2 - (s2[j] / span) * (gh * 0.44);
      if (first) { x2.moveTo(X, Y); first = false; } else x2.lineTo(X, Y);
    }
    x2.stroke();
    const Yh = gy + gh / 2 - (st[j] / span) * (gh * 0.44);
    drawBob(x2, gx + gw * nowFrac, Yh, Math.max(2.5, BASE * 0.005), seriesCol(j), !!BG.glow);
  }
  x2.restore();

  drawReadouts(x2, tv, st);
}

/* ---------------------------------------------------------------- projectile */
function drawProjectile(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const st = sampleWall(tv);
  const R = Math.max(ST.range_vacuum, ST.range_drag, 1e-6);
  const apexMax = Math.max(ST.apexes[0].y, ST.apexes[1].y, 1e-6);
  // Equal scale on both axes — a distorted trajectory would be a lie.
  const scale = Math.min(S.w * 0.90 / R, S.h * 0.78 / apexMax);
  const originX = S.cx - R * scale / 2;
  const groundY = S.y + S.h * 0.86;
  const map = (x, y) => [originX + x * scale, groundY - y * scale];

  x2.save();
  x2.globalAlpha = e * 0.5;
  x2.strokeStyle = P.dim; x2.lineWidth = Math.max(1.5, BASE * 0.003);
  x2.beginPath(); x2.moveTo(S.x, groundY); x2.lineTo(S.x + S.w, groundY); x2.stroke();

  const shots = [
    { ox: 0, col: P.accent, label: 'VACUUM', land: ST.lands[0], apex: ST.apexes[0] },
    { ox: 2, col: P.accent2, label: 'WITH DRAG', land: ST.lands[1], apex: ST.apexes[1] },
  ];
  const steps = 200;
  for (const sh of shots) {
    x2.globalAlpha = e * 0.95;
    x2.strokeStyle = sh.col;
    x2.lineWidth = Math.max(2, BASE * 0.0045);
    x2.lineCap = 'round'; x2.lineJoin = 'round';
    x2.beginPath();
    let first = true;
    for (let i = 0; i <= steps; i++) {
      const s2 = sampleWall(tv * (i / steps));
      const q = map(s2[sh.ox], s2[sh.ox + 1]);
      if (first) { x2.moveTo(q[0], q[1]); first = false; } else x2.lineTo(q[0], q[1]);
    }
    x2.stroke();
    const head = map(st[sh.ox], st[sh.ox + 1]);
    drawBob(x2, head[0], head[1], Math.max(4, BASE * 0.011), sh.col, !!BG.glow);

    // Apex + landing markers appear as the shot actually reaches them.
    const simT = simTime(tv);
    if (simT >= sh.apex.t) {
      const ap = map(sh.apex.x, sh.apex.y);
      const al = e * eQuint(clamp((simT - sh.apex.t) / 0.35));
      x2.globalAlpha = al * 0.7;
      x2.strokeStyle = sh.col; x2.lineWidth = 1; x2.setLineDash([3, 4]);
      x2.beginPath(); x2.moveTo(ap[0], ap[1]); x2.lineTo(ap[0], groundY); x2.stroke();
      x2.setLineDash([]);
      const tp = clamp(BASE * 0.016, 9, 19);
      x2.globalAlpha = al * 0.9;
      x2.fillStyle = sh.col;
      x2.font = fontStr('body', tp, { w: 600 });
      const txt = fmtValue(sh.apex.y, 1) + ' m';
      x2.fillText(txt, ap[0] - x2.measureText(txt).width / 2, ap[1] - tp * 0.7);
    }
    if (simT >= sh.land.t) {
      const lp = map(sh.land.x, 0);
      const al = e * eQuint(clamp((simT - sh.land.t) / 0.35));
      x2.globalAlpha = al;
      x2.fillStyle = sh.col;
      x2.fillRect(lp[0] - 1.5, groundY - BASE * 0.018, 3, BASE * 0.018);
      const tp = clamp(BASE * 0.017, 10, 20);
      x2.font = fontStr('body', tp, { w: 600 });
      const txt = fmtValue(sh.land.x, 1) + ' m';
      x2.globalAlpha = al * 0.95;
      x2.fillText(txt, lp[0] - x2.measureText(txt).width / 2, groundY + tp * 1.7);
    }
    // shot legend
    const gp = clamp(BASE * 0.017, 10, 21);
    x2.globalAlpha = e * 0.8;
    x2.fillStyle = sh.col;
    x2.letterSpacing = (gp * 0.14) + 'px';
    x2.font = fontStr('body', gp, { w: 600 });
    x2.fillText(sh.label, S.x, S.y + (sh.ox === 0 ? gp * 1.2 : gp * 2.9));
    x2.letterSpacing = '0px';
  }
  x2.restore();

  drawReadouts(x2, tv, st);
}

/* ---------------------------------------------------------------- wave */
function waveY(comps, x, t) {
  let y = 0;
  for (const c of comps) y += c.a * Math.sin(c.k * x - c.w * t + c.ph);
  return y;
}

function drawWave(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const t = simTime(tv);
  const comps = PLAN.components, span = PLAN.span;
  const amp = PLAN.amplitude * comps.length;
  const midY = S.y + S.h * 0.44;
  const yScale = (S.h * 0.30) / Math.max(amp, 1e-6);
  const N = 260;
  const mapX = (x) => S.x + S.w * (x / span);

  x2.save();
  x2.globalAlpha = e * 0.30;
  x2.strokeStyle = P.ink; x2.lineWidth = 1;
  x2.beginPath(); x2.moveTo(S.x, midY); x2.lineTo(S.x + S.w, midY); x2.stroke();

  // components, faint
  comps.forEach((c, ci) => {
    x2.globalAlpha = e * 0.42;
    x2.strokeStyle = seriesCol(ci + 1);
    x2.lineWidth = Math.max(1.4, BASE * 0.0026);
    x2.beginPath();
    for (let i = 0; i <= N; i++) {
      const x = span * (i / N);
      const Y = midY - c.a * Math.sin(c.k * x - c.w * t + c.ph) * yScale;
      if (i === 0) x2.moveTo(mapX(x), Y); else x2.lineTo(mapX(x), Y);
    }
    x2.stroke();
  });

  // resultant, bold
  x2.globalAlpha = e;
  x2.strokeStyle = P.accent;
  x2.lineWidth = Math.max(2.4, BASE * 0.0055);
  x2.lineJoin = 'round'; x2.lineCap = 'round';
  if (BG.glow) { x2.shadowColor = P.accent; x2.shadowBlur = BASE * 0.012; }
  x2.beginPath();
  for (let i = 0; i <= N; i++) {
    const x = span * (i / N);
    const Y = midY - waveY(comps, x, t) * yScale;
    if (i === 0) x2.moveTo(mapX(x), Y); else x2.lineTo(mapX(x), Y);
  }
  x2.stroke();
  x2.shadowBlur = 0;

  // A beat has an envelope, and showing it is the whole point.
  // sin(kx-ω₁t) + sin(kx-ω₂t) = 2·sin(kx-ω̄t)·cos(Δω·t/2): the envelope is a
  // function of TIME only (both components share k), so it is a pair of
  // horizontal lines that breathe — not a shape that varies across x.
  if (PLAN.kind === 'beats' && PLAN.beat > 1e-9) {
    const env = 2 * PLAN.amplitude * Math.abs(Math.cos(Math.PI * PLAN.beat * t));
    x2.globalAlpha = e * 0.40;
    x2.strokeStyle = P.accent2;
    x2.lineWidth = Math.max(1.4, BASE * 0.0028);
    x2.setLineDash([7, 7]);
    for (const sgn of [1, -1]) {
      const Y = midY - sgn * env * yScale;
      x2.beginPath(); x2.moveTo(S.x, Y); x2.lineTo(S.x + S.w, Y); x2.stroke();
    }
    x2.setLineDash([]);
  }

  // node markers make a standing wave legible as a standing wave
  if (PLAN.kind === 'standing' && PLAN.node_spacing) {
    x2.globalAlpha = e * 0.5;
    x2.fillStyle = P.accent2;
    for (let x = 0; x <= span + 1e-9; x += PLAN.node_spacing) {
      x2.beginPath(); x2.arc(mapX(x), midY, Math.max(2.5, BASE * 0.005), 0, TAU); x2.fill();
    }
  }
  x2.restore();

  drawReadouts(x2, tv, [waveY(comps, span / 2, t)]);
}

/* ---------------------------------------------------------------- lissajous */
function drawLissajous(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const t = simTime(tv);
  const scale = Math.min(S.w, S.h) * 0.42;
  const map = (u) => [
    S.cx + PLAN.A * Math.sin(PLAN.a * u + PLAN.delta) * scale / Math.max(PLAN.A, PLAN.B),
    S.cy - PLAN.B * Math.sin(PLAN.b * u) * scale / Math.max(PLAN.A, PLAN.B),
  ];
  const steps = 900;

  x2.save();
  x2.globalAlpha = e;
  x2.strokeStyle = P.accent;
  x2.lineWidth = Math.max(2.2, BASE * 0.005);
  x2.lineJoin = 'round'; x2.lineCap = 'round';
  if (BG.glow) { x2.shadowColor = P.accent; x2.shadowBlur = BASE * 0.014; }
  x2.beginPath();
  for (let i = 0; i <= steps; i++) {
    const q = map(t * (i / steps));
    if (i === 0) x2.moveTo(q[0], q[1]); else x2.lineTo(q[0], q[1]);
  }
  x2.stroke();
  x2.shadowBlur = 0;

  const head = map(t);
  drawBob(x2, head[0], head[1], Math.max(4, BASE * 0.011), P.ink, !!BG.glow);

  // the two generating oscillations, on the margins
  x2.globalAlpha = e * 0.5;
  x2.strokeStyle = P.accent2;
  x2.lineWidth = Math.max(1.4, BASE * 0.0026);
  const gx = S.x + S.w * 0.5 - scale, gy = S.cy + scale;
  x2.beginPath();
  for (let i = 0; i <= 200; i++) {
    const u = t - 2.2 * (1 - i / 200);
    const X = gx + (scale * 2) * (i / 200);
    const Y = gy + BASE * 0.035 - PLAN.A * Math.sin(PLAN.a * u + PLAN.delta) * BASE * 0.022;
    if (i === 0) x2.moveTo(X, Y); else x2.lineTo(X, Y);
  }
  x2.stroke();
  x2.restore();

  drawReadouts(x2, tv, [PLAN.A * Math.sin(PLAN.a * t + PLAN.delta)]);
}

/* ---------------------------------------------------------------- 3D camera */
/* A perspective camera written by hand — no library, because the output HTML
 * has to stay self-contained. The camera orbits as a pure function of t, so a
 * seek still lands on the exact same view. Depth is returned alongside the
 * screen position so callers can fog distant geometry instead of z-buffering:
 * these scenes are thin curves and wireframes, where depth cueing reads more
 * clearly than true occlusion would. */
function makeCam(tv, o) {
  // `osc` sweeps the camera back and forth instead of orbiting all the way
  // round. Some scenes have a canonical view that a full orbit ruins — the
  // Lorenz butterfly collapses to a line edge-on — but they still need parallax
  // to read as 3D at all.
  const rate = o.spin === undefined ? 0.18 : o.spin;
  const yaw = (o.yaw0 || 0) + (o.osc ? o.osc * Math.sin(tv * rate) : tv * rate);
  const pitch = o.pitch === undefined ? -0.38 : o.pitch;
  const cy = Math.cos(yaw), sy = Math.sin(yaw);
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  const c = o.center, dist = o.dist, k = o.scale;
  return function (x, y, z) {
    const dx = x - c[0], dy = y - c[1], dz = z - c[2];
    const X = dx * cy - dy * sy;             // yaw about the vertical axis
    const Y0 = dx * sy + dy * cy;
    const Y = Y0 * cp - dz * sp;             // then pitch
    const Z = Y0 * sp + dz * cp;
    const depth = dist + Y;
    const f = dist / (depth > 1e-3 ? depth : 1e-3);
    return [o.ox + X * k * f, o.oy - Z * k * f, depth, f];
  };
}

/* Bounds of three trajectory columns, for centring and scaling a 3D scene. */
function extent3(ix, iy, iz) {
  const idx = [ix, iy, iz];
  const mn = [1e30, 1e30, 1e30], mx = [-1e30, -1e30, -1e30];
  for (let a = 0; a < 3; a++) {
    for (const v of SIM.data[idx[a]]) {
      if (v < mn[a]) mn[a] = v;
      if (v > mx[a]) mx[a] = v;
    }
  }
  const mid = mn.map((v, i) => (v + mx[i]) / 2);
  const half = mn.map((v, i) => (mx[i] - v) / 2);
  return { mn, mx, mid, half, radius: Math.max(half[0], half[1], half[2], 1e-6) };
}

/* A depth-faded 3D polyline sampled backwards through the table. */
function drawTrail3(x2, tv, back, steps, proj, cols, col, width, alpha) {
  let prev = null;
  x2.save();
  x2.lineCap = 'round'; x2.lineJoin = 'round';
  for (let k = steps; k >= 0; k--) {
    const tt = tv - back * (k / steps);
    if (tt < 0) { prev = null; continue; }
    const s = sampleWall(tt);
    const q = proj(s[cols[0]], s[cols[1]], s[cols[2]]);
    if (prev) {
      const age = 1 - k / steps;
      const fog = clamp((q[3] - 0.55) / 0.75, 0.25, 1);
      x2.globalAlpha = alpha * Math.pow(age, 1.6) * fog;
      x2.lineWidth = width * (0.55 + 0.75 * q[3]);
      x2.strokeStyle = col;
      x2.beginPath(); x2.moveTo(prev[0], prev[1]); x2.lineTo(q[0], q[1]); x2.stroke();
    }
    prev = q;
  }
  x2.restore();
  return prev;
}

/* The path so far, walked straight down the table rows (no resampling: the
 * samples ARE the curve). Older parts stay visible but dimmer, so an attractor
 * fills in over the reel instead of chasing its own short tail. */
function drawPath3(x2, tv, proj, cols, col, width, alpha, opts) {
  const o = opts || {};
  const n = SIM.n;
  const fNow = clamp(simTime(tv) / SIM.dt, 0, n - 1);
  const upto = Math.floor(fNow);
  if (upto < 1) return null;
  const first = o.window ? Math.max(0, upto - Math.round(o.window / SIM.dt)) : 0;
  const span = upto - first;
  const maxSeg = o.maxSeg || 1400;
  const stride = Math.max(1, Math.ceil(span / maxSeg));
  const floor = o.floor === undefined ? 0.32 : o.floor;
  const A = SIM.data[cols[0]], B = SIM.data[cols[1]], C = SIM.data[cols[2]];

  x2.save();
  x2.lineCap = 'round'; x2.lineJoin = 'round';
  let prev = proj(A[first], B[first], C[first]);
  for (let i = first + stride; i <= upto; i += stride) {
    const q = proj(A[i], B[i], C[i]);
    const age = span > 0 ? (i - first) / span : 1;
    const fog = clamp((q[3] - 0.55) / 0.75, 0.28, 1);
    x2.globalAlpha = alpha * (floor + (1 - floor) * age) * fog;
    x2.lineWidth = width * (0.6 + 0.7 * q[3]);
    x2.strokeStyle = col;
    x2.beginPath(); x2.moveTo(prev[0], prev[1]); x2.lineTo(q[0], q[1]); x2.stroke();
    prev = q;
  }
  x2.restore();
  return prev;
}

/* Wireframe box round the data, so the rotation is legible as rotation. */
function drawBox3(x2, proj, e, col, alpha) {
  const [x0, y0, z0] = e.mn, [x1, y1, z1] = e.mx;
  const v = [[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
             [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]].map((q) => proj(q[0], q[1], q[2]));
  const edges = [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4],
                 [0, 4], [1, 5], [2, 6], [3, 7]];
  x2.save();
  x2.lineWidth = 1;
  for (const [a, b] of edges) {
    const fog = clamp(((v[a][3] + v[b][3]) / 2 - 0.5) / 0.8, 0.15, 1);
    x2.globalAlpha = alpha * fog;
    x2.strokeStyle = col;
    x2.beginPath(); x2.moveTo(v[a][0], v[a][1]); x2.lineTo(v[b][0], v[b][1]); x2.stroke();
  }
  x2.restore();
}

/* ---------------------------------------------------------------- lorenz */
function drawLorenz(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const st = sampleWall(tv);
  const ex = extent3(0, 1, 2);
  const proj = makeCam(tv, {
    center: ex.mid, dist: ex.radius * 3.1,
    scale: Math.min(S.w * 0.42 / Math.max(ex.half[0], 1e-6),
                    S.h * 0.42 / Math.max(ex.half[2], 1e-6)),
    // Canonical Lorenz view is the x-z plane (yaw 0). Sweep only ±0.22 rad:
    // enough parallax to read as 3D, not enough to turn a wing edge-on.
    ox: S.cx, oy: S.cy, yaw0: 0.0, osc: 0.22, spin: 0.26, pitch: -0.16,
  });

  x2.save();
  x2.globalAlpha = e;
  drawBox3(x2, proj, ex, P.ink, e * 0.10);

  // The two unstable fixed points: the centres the trajectory keeps swapping
  // between. Naming them is the difference between a squiggle and a lesson.
  for (const sgn of [1, -1]) {
    const q = proj(sgn * ST.fixed_x, sgn * ST.fixed_x, ST.fixed_z);
    x2.globalAlpha = e * 0.5;
    x2.strokeStyle = P.dim;
    x2.lineWidth = Math.max(1, BASE * 0.0018);
    const r = Math.max(3, BASE * 0.006) * q[3];
    x2.beginPath(); x2.arc(q[0], q[1], r, 0, TAU); x2.stroke();
    x2.beginPath(); x2.moveTo(q[0] - r * 1.7, q[1]); x2.lineTo(q[0] + r * 1.7, q[1]); x2.stroke();
    x2.beginPath(); x2.moveTo(q[0], q[1] - r * 1.7); x2.lineTo(q[0], q[1] + r * 1.7); x2.stroke();
  }

  const headB = drawPath3(x2, tv, proj, [3, 4, 5], P.accent2,
                          Math.max(1.4, BASE * 0.0028), 0.5 * e, { maxSeg: 1500 });
  const headA = drawPath3(x2, tv, proj, [0, 1, 2], P.accent,
                          Math.max(1.8, BASE * 0.0036), 0.85 * e, { maxSeg: 1500 });
  for (const [h, col] of [[headB, P.accent2], [headA, P.accent]]) {
    if (!h) continue;
    x2.globalAlpha = e;
    drawBob(x2, h[0], h[1], Math.max(3.5, BASE * 0.009 * h[3]), col, !!BG.glow);
  }
  x2.restore();

  drawReadouts(x2, tv, st);
}

/* ---------------------------------------------------------------- spherical pendulum */
function drawSphericalPendulum(x2, tv) {
  const S = LAY.stage, e = stageIn(tv);
  const st = sampleWall(tv);
  const L = ST.length;
  const proj = makeCam(tv, {
    center: [0, 0, -L * 0.25], dist: L * 3.4, scale: Math.min(S.w, S.h) * 0.36 / L,
    ox: S.cx, oy: S.cy, spin: 0.13, pitch: -0.42,
  });

  x2.save();
  x2.globalAlpha = e;

  // The sphere the bob is confined to, as a few latitude/longitude rings.
  x2.lineWidth = 1;
  for (let li = 1; li <= 3; li++) {
    const th = (Math.PI / 2) * (li / 3.4) + 0.35;
    const zr = -L * Math.cos(th), rr = L * Math.sin(th);
    x2.beginPath();
    for (let i = 0; i <= 72; i++) {
      const a = (i / 72) * TAU;
      const q = proj(rr * Math.cos(a), rr * Math.sin(a), zr);
      if (i === 0) x2.moveTo(q[0], q[1]); else x2.lineTo(q[0], q[1]);
    }
    x2.globalAlpha = e * 0.10;
    x2.strokeStyle = P.ink;
    x2.stroke();
  }
  for (let mi = 0; mi < 6; mi++) {
    const a = (mi / 6) * Math.PI;
    x2.beginPath();
    for (let i = 0; i <= 48; i++) {
      const th = 0.25 + (i / 48) * (Math.PI * 0.62);
      const q = proj(L * Math.sin(th) * Math.cos(a), L * Math.sin(th) * Math.sin(a),
                     -L * Math.cos(th));
      if (i === 0) x2.moveTo(q[0], q[1]); else x2.lineTo(q[0], q[1]);
    }
    x2.globalAlpha = e * 0.07;
    x2.strokeStyle = P.ink;
    x2.stroke();
  }

  // Ground track: the path projected onto the horizontal plane. The rosette is
  // much easier to read down there than on the sphere itself.
  const floorZ = -L * 1.06;
  let prevG = null;
  const gBack = Math.min(tv, 14.0);
  for (let k = 240; k >= 0; k--) {
    const tt = tv - gBack * (k / 240);
    if (tt < 0) { prevG = null; continue; }
    const s2 = sampleWall(tt);
    const q = proj(s2[0], s2[1], floorZ);
    if (prevG) {
      x2.globalAlpha = e * 0.32 * Math.pow(1 - k / 240, 1.5);
      x2.strokeStyle = P.accent2;
      x2.lineWidth = Math.max(1.2, BASE * 0.0022);
      x2.beginPath(); x2.moveTo(prevG[0], prevG[1]); x2.lineTo(q[0], q[1]); x2.stroke();
    }
    prevG = q;
  }

  const head = drawPath3(x2, tv, proj, [0, 1, 2], P.accent,
                         Math.max(1.9, BASE * 0.0038), 0.9 * e,
                         { maxSeg: 1200, floor: 0.28 });

  const pivot = proj(0, 0, 0);
  const bob = proj(st[0], st[1], st[2]);
  x2.globalAlpha = e * 0.85;
  drawRod(x2, pivot[0], pivot[1], bob[0], bob[1], P.ink, Math.max(1.6, BASE * 0.003));
  // vertical drop line to the ground track — sells the third dimension
  const under = proj(st[0], st[1], floorZ);
  x2.globalAlpha = e * 0.30;
  x2.setLineDash([4, 5]);
  drawRod(x2, bob[0], bob[1], under[0], under[1], P.dim, 1);
  x2.setLineDash([]);
  x2.globalAlpha = e;
  x2.fillStyle = P.ink;
  x2.beginPath(); x2.arc(pivot[0], pivot[1], Math.max(3, BASE * 0.0065), 0, TAU); x2.fill();
  drawBob(x2, bob[0], bob[1], Math.max(5, BASE * 0.016 * bob[3]), P.accent, !!BG.glow);
  x2.restore();

  drawReadouts(x2, tv, st);
}

/* ---------------------------------------------------------------- dispatch */
const RENDERERS = {
  double_pendulum: drawDoublePendulum,
  pendulum_wave: drawPendulumWave,
  orbit: drawOrbit,
  spring: drawSpringSystem,
  projectile: drawProjectile,
  wave: drawWave,
  lissajous: drawLissajous,
  lorenz: drawLorenz,
  spherical_pendulum: drawSphericalPendulum,
};

function drawViz(x2, tv) {
  drawVizChrome(x2, tv);
  const fn = RENDERERS[SYS];
  if (fn) fn(x2, tv);
}

/* ---------------------------------------------------------------- background */
let bgState = null;

function initBg() {
  const r = rngFor('bg');
  const st = { style: BG.style };
  if (BG.style === 'graph') {
    st.cells = BG.cells || 11;
    st.minor = BG.minor === undefined ? 0.04 : BG.minor;
    st.major = BG.major === undefined ? 0.09 : BG.major;
    st.drift = r.u(0.002, 0.007);
  } else if (BG.style === 'dots') {
    st.gap = BG.gap === undefined ? 0.044 : BG.gap;
    st.drift = r.u(0.002, 0.008);
  } else if (BG.style === 'stars') {
    const n = BG.density || 140;
    st.twinkle = BG.twinkle === undefined ? 0.18 : BG.twinkle;
    st.stars = [];
    for (let i = 0; i < n; i++) {
      st.stars.push({
        x: r.f(), y: r.f(), s: r.u(0.5, 1.9),
        ph: r.u(0, TAU), sp: r.u(0.25, 1.1), big: r.chance(0.05),
      });
    }
  }
  if (BG.glow) { st.glowX = r.u(0.3, 0.7); st.glowY = r.u(0.12, 0.34); }
  bgState = st;
}

function drawBg(t) {
  ctx.save();
  if (P.mode === 'light') {
    ctx.fillStyle = P.bg; ctx.fillRect(0, 0, W, H);
    const g = ctx.createRadialGradient(W / 2, H * 0.4, 0, W / 2, H * 0.4, Math.max(W, H) * 0.8);
    g.addColorStop(0, rgba(P.bg2, 0)); g.addColorStop(1, rgba(P.bg2, 0.55));
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
  } else {
    const g = ctx.createLinearGradient(0, 0, 0, H);
    g.addColorStop(0, P.bg); g.addColorStop(0.55, P.bg); g.addColorStop(1, mixHex(P.bg, P.bg2, 0.6));
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
  }

  if (bgState.style === 'graph') {
    // Engineering paper: fine minor squares, heavier majors every 4th line.
    const cell = W / bgState.cells;
    const minor = cell / 4;
    const off = (t * cell * bgState.drift) % minor;
    ctx.strokeStyle = rgba(P.ink, bgState.minor);
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = -minor + off; x < W + minor; x += minor) { ctx.moveTo(x, 0); ctx.lineTo(x, H); }
    for (let y = -minor + off; y < H + minor; y += minor) { ctx.moveTo(0, y); ctx.lineTo(W, y); }
    ctx.stroke();
    ctx.strokeStyle = rgba(P.ink, bgState.major);
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    for (let x = -cell + off * 4; x < W + cell; x += cell) { ctx.moveTo(x, 0); ctx.lineTo(x, H); }
    for (let y = -cell + off * 4; y < H + cell; y += cell) { ctx.moveTo(0, y); ctx.lineTo(W, y); }
    ctx.stroke();
  } else if (bgState.style === 'dots') {
    const gap = BASE * bgState.gap;
    const off = (t * gap * bgState.drift) % gap;
    ctx.fillStyle = rgba(P.ink, 0.075);
    for (let y = -gap + off; y < H + gap; y += gap) {
      for (let x = -gap + off; x < W + gap; x += gap) ctx.fillRect(x, y, 1.7, 1.7);
    }
  } else if (bgState.style === 'stars') {
    for (const s2 of bgState.stars) {
      const tw = 0.5 + 0.5 * Math.sin(t * s2.sp + s2.ph);
      ctx.globalAlpha = 0.22 + bgState.twinkle * 2.2 * tw * (s2.big ? 1.25 : 1);
      ctx.fillStyle = s2.big ? P.accent : P.ink;
      const X = s2.x * W, Y = s2.y * H;
      ctx.beginPath(); ctx.arc(X, Y, s2.s, 0, TAU); ctx.fill();
      if (s2.big) {
        const g = ctx.createRadialGradient(X, Y, 0, X, Y, s2.s * 8);
        g.addColorStop(0, rgba(P.accent, 0.22 * tw)); g.addColorStop(1, rgba(P.accent, 0));
        ctx.fillStyle = g;
        ctx.beginPath(); ctx.arc(X, Y, s2.s * 8, 0, TAU); ctx.fill();
      }
    }
    ctx.globalAlpha = 1;
  }

  if (BG.glow && bgState.glowX !== undefined) {
    const gx = W * bgState.glowX, gy = H * bgState.glowY;
    const g = ctx.createRadialGradient(gx, gy, 0, gx, gy, BASE * 0.75);
    g.addColorStop(0, rgba(P.accent, 0.07 + 0.02 * Math.sin(t * 0.4)));
    g.addColorStop(1, rgba(P.accent, 0));
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
  }
  ctx.restore();
}

/* ---------------------------------------------------------------- post fx
 * Post-processing used to cost 30-55 ms of every frame: ~60 tiled drawImages
 * for the grain (in `overlay` mode, i.e. a full-frame per-pixel blend each),
 * a pattern fill for the scanlines and a fresh radial gradient for the
 * vignette. All of it is static except the grain's offset, so it is baked once
 * per resize into two device-resolution layers and blitted twice per frame.
 */
let grainLayers = [], grainSeq = [], staticOverlay = null;
const GRAIN_PAD = 256;

function initPost() {
  const dw = Math.max(1, Math.round(W * DPR)), dh = Math.max(1, Math.round(H * DPR));
  grainLayers = []; grainSeq = [];
  const r = rngFor('grain');
  if ((BG.grain || 0) > 0.001) {
    // One 256px noise tile per layer, pre-tiled into a frame-sized canvas with
    // a margin, so the per-frame offset still animates it with ONE drawImage.
    for (let k = 0; k < 3; k++) {
      const tile = document.createElement('canvas');
      tile.width = 256; tile.height = 256;
      const tx = tile.getContext('2d');
      const id = tx.createImageData(256, 256);
      for (let i = 0; i < id.data.length; i += 4) {
        const v = (r.f() * 255) | 0;
        id.data[i] = v; id.data[i + 1] = v; id.data[i + 2] = v; id.data[i + 3] = 255;
      }
      tx.putImageData(id, 0, 0);
      const layer = document.createElement('canvas');
      layer.width = dw + GRAIN_PAD; layer.height = dh + GRAIN_PAD;
      const lx = layer.getContext('2d');
      for (let y = 0; y < layer.height; y += 256) {
        for (let x = 0; x < layer.width; x += 256) lx.drawImage(tile, x, y);
      }
      grainLayers.push(layer);
    }
    for (let i = 0; i < 64; i++) grainSeq.push([r.i(0, GRAIN_PAD - 1), r.i(0, GRAIN_PAD - 1), r.i(0, 2)]);
  }

  // Scanlines + vignette never change: bake both into one layer, alpha included.
  staticOverlay = null;
  const vig = BG.vignette || 0;
  if (BG.scanlines || vig > 0.005) {
    const c = document.createElement('canvas');
    c.width = dw; c.height = dh;
    const x2 = c.getContext('2d');
    if (BG.scanlines) {
      const pat = document.createElement('canvas');
      pat.width = 4; pat.height = 3;
      const px = pat.getContext('2d');
      px.fillStyle = 'rgba(0,0,0,1)';
      px.fillRect(0, 2, 4, 1);
      x2.globalAlpha = BG.scanlines;
      x2.fillStyle = x2.createPattern(pat, 'repeat');
      x2.fillRect(0, 0, dw, dh);
      x2.globalAlpha = 1;
    }
    if (vig > 0.005) {
      const dark = P.mode !== 'light';
      const base = Math.min(dw, dh);
      const g = x2.createRadialGradient(dw / 2, dh / 2, base * 0.35,
                                        dw / 2, dh / 2, Math.max(dw, dh) * 0.75);
      g.addColorStop(0, 'rgba(0,0,0,0)');
      g.addColorStop(1, dark ? `rgba(0,0,6,${vig})` : `rgba(46,32,14,${vig})`);
      x2.fillStyle = g; x2.fillRect(0, 0, dw, dh);
    }
    staticOverlay = c;
  }
}

function drawPost(t) {
  const grain = BG.grain || 0;
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);          // layers are device-resolution
  if (grain > 0.001 && grainLayers.length) {
    const [ox, oy, ti] = grainSeq[Math.floor(t * 24) % grainSeq.length];
    ctx.globalAlpha = grain;
    ctx.globalCompositeOperation = 'overlay';
    ctx.drawImage(grainLayers[ti], -ox, -oy);
    ctx.globalCompositeOperation = 'source-over';
    ctx.globalAlpha = 1;
  }
  if (staticOverlay) ctx.drawImage(staticOverlay, 0, 0);
  ctx.restore();
}


/* ---------------------------------------------------------------- audio */
let ac = null, master = null, schedTimer = null;
let plan = null;

const MOODS = {
  ambient:   { padType: 'sawtooth', padGain: 0.050, filter: 900,  pluck: 'triangle', pDecay: 0.55, pGain: 0.15, bass: 'held',  hat: 0 },
  warm:      { padType: 'triangle', padGain: 0.075, filter: 1400, pluck: 'marimba',  pDecay: 0.45, pGain: 0.17, bass: 'held',  hat: 0.30 },
  soft:      { padType: 'triangle', padGain: 0.045, filter: 1100, pluck: 'felt',     pDecay: 0.65, pGain: 0.15, bass: 'held',  hat: 0 },
  darksynth: { padType: 'sawtooth', padGain: 0.055, filter: 650,  pluck: 'square',   pDecay: 0.16, pGain: 0.07, bass: 'pulse', hat: 0.75 },
  playful:   { padType: 'triangle', padGain: 0.045, filter: 1600, pluck: 'marimba',  pDecay: 0.30, pGain: 0.17, bass: 'held',  hat: 0.45 },
  spacey:    { padType: 'sawtooth', padGain: 0.060, filter: 600,  pluck: 'sine',     pDecay: 1.1,  pGain: 0.12, bass: 'drone', hat: 0 },
  techy:     { padType: 'triangle', padGain: 0.030, filter: 1000, pluck: 'square',   pDecay: 0.11, pGain: 0.08, bass: 'drone', hat: 0.35 },
};

function midiF(m) { return 440 * Math.pow(2, (m - 69) / 12); }

function buildPlan() {
  const M = SPEC.music;
  if (!M || !M.enabled || NO_MUSIC) return null;
  const r = rngFor('music' + (M.seed || 0));
  const mood = MOODS[M.mood] || MOODS.ambient;
  const stepDur = 60 / M.tempo / 2;
  const totalSteps = Math.ceil(DUR / stepDur) + 8;
  const bars = Math.ceil(totalSteps / 8);
  const mode = M.mode, Lm = mode.length;
  const degAt = (i) => M.root + mode[((i % Lm) + Lm) % Lm] + 12 * Math.floor(i / Lm);
  const progPool = [0, 1, 2, 3, 4].slice(0, Lm);
  const prog = [0];
  for (let i = 1; i < 4; i++) {
    const opts = progPool.filter(d => d !== prog[i - 1]);
    prog.push(opts[r.i(0, opts.length - 1)]);
  }
  const chords = [];
  for (let b = 0; b < bars; b++) {
    const d = prog[b % 4];
    chords.push([degAt(d), degAt(d + 2), degAt(d + 4)]);
  }
  const steps = [];
  for (let k = 0; k < totalSteps; k++) {
    const bar = Math.floor(k / 8);
    const chord = chords[Math.min(bar, chords.length - 1)];
    let pluck = null;
    if (r.chance(M.density)) {
      const oct = r.chance(0.35) ? 24 : 12;
      pluck = (r.chance(0.7) ? chord[r.i(0, 2)] : degAt(prog[bar % 4] + r.i(0, Lm - 1))) + oct;
    }
    steps.push({
      pluck,
      hat: mood.hat > 0 && (M.mood === 'darksynth' ? k % 2 === 1 : r.chance(mood.hat * 0.5)),
      hatV: r.u(0.5, 1),
    });
  }
  return { stepDur, steps, chords, mood, M };
}

function initAudio() {
  if (!plan || ac) return;
  try {
    ac = new (window.AudioContext || window.webkitAudioContext)();
  } catch (e) { return; }
  const mood = plan.mood;
  master = ac.createGain(); master.gain.value = 0.8;
  const comp = ac.createDynamicsCompressor();
  comp.threshold.value = -20; comp.knee.value = 18; comp.ratio.value = 3;
  comp.attack.value = 0.01; comp.release.value = 0.24;
  master.connect(comp); comp.connect(ac.destination);

  const bus = ac.createGain(); bus.gain.value = 1; bus.connect(master);
  const echo = ac.createDelay(2.0);
  echo.delayTime.value = plan.stepDur * 3;
  const fb = ac.createGain(); fb.gain.value = 0.30;
  const elp = ac.createBiquadFilter(); elp.type = 'lowpass'; elp.frequency.value = 3200;
  echo.connect(fb); fb.connect(elp); elp.connect(echo);
  const wet = ac.createGain(); wet.gain.value = 0.18;
  echo.connect(wet); wet.connect(master);

  const padFilter = ac.createBiquadFilter();
  padFilter.type = 'lowpass'; padFilter.frequency.value = mood.filter; padFilter.Q.value = 0.6;
  const lfo = ac.createOscillator(); lfo.frequency.value = 0.07;
  const lfoG = ac.createGain(); lfoG.gain.value = mood.filter * 0.4;
  lfo.connect(lfoG); lfoG.connect(padFilter.frequency); lfo.start();
  padFilter.connect(bus);

  const noiseBuf = ac.createBuffer(1, ac.sampleRate * 0.2, ac.sampleRate);
  { const d = noiseBuf.getChannelData(0); const nr = rngFor('noise'); for (let i = 0; i < d.length; i++) d[i] = nr.f() * 2 - 1; }

  const t0 = ac.currentTime + 0.12;
  const stepDur = plan.stepDur;
  const barDur = stepDur * 8;
  const endT = t0 + DUR;

  const padVoice = (freq, at, dur) => {
    const g = ac.createGain(); g.gain.value = 0;
    g.gain.setValueAtTime(0, at);
    g.gain.linearRampToValueAtTime(plan.mood.padGain, at + Math.min(1.2, dur * 0.4));
    g.gain.setValueAtTime(plan.mood.padGain, Math.max(at, at + dur - 0.4));
    g.gain.linearRampToValueAtTime(0.0001, at + dur + 0.3);
    for (const det of [-6, 6]) {
      const o = ac.createOscillator();
      o.type = plan.mood.padType; o.frequency.value = freq; o.detune.value = det;
      o.connect(g); o.start(at); o.stop(at + dur + 0.5);
    }
    g.connect(padFilter);
  };
  const pluckAt = (midi, at, vel) => {
    const f = midiF(midi);
    const g = ac.createGain();
    const peak = plan.mood.pGain * vel;
    g.gain.setValueAtTime(0, at);
    g.gain.linearRampToValueAtTime(peak, at + 0.010);
    g.gain.exponentialRampToValueAtTime(0.0001, at + plan.mood.pDecay);
    const mk = (type, freq, mult) => {
      const o = ac.createOscillator(); o.type = type; o.frequency.value = freq;
      const og = ac.createGain(); og.gain.value = mult;
      o.connect(og); og.connect(g); o.start(at); o.stop(at + plan.mood.pDecay + 0.1);
    };
    if (plan.mood.pluck === 'marimba') { mk('sine', f, 0.8); mk('sine', f * 3.02, 0.15); }
    else if (plan.mood.pluck === 'felt') { mk('triangle', f, 0.75); mk('sine', f * 2, 0.12); }
    else mk(plan.mood.pluck, f, 0.85);
    g.connect(bus); g.connect(echo);
  };
  const bassAt = (midi, at, dur, gain) => {
    const o = ac.createOscillator(); o.type = 'sine'; o.frequency.value = midiF(midi - 12);
    const g = ac.createGain();
    g.gain.setValueAtTime(0, at);
    g.gain.linearRampToValueAtTime(gain, at + 0.06);
    g.gain.setValueAtTime(gain, Math.max(at, at + dur - 0.15));
    g.gain.linearRampToValueAtTime(0.0001, at + dur);
    o.connect(g); g.connect(bus); o.start(at); o.stop(at + dur + 0.1);
  };
  const hatAt = (at, vel) => {
    const src = ac.createBufferSource(); src.buffer = noiseBuf;
    const hp = ac.createBiquadFilter(); hp.type = 'highpass'; hp.frequency.value = 6500;
    const g = ac.createGain();
    g.gain.setValueAtTime(0.045 * vel, at);
    g.gain.exponentialRampToValueAtTime(0.0001, at + 0.045);
    src.connect(hp); hp.connect(g); g.connect(bus);
    src.start(at); src.stop(at + 0.06);
  };

  let bar = 0, step = 0;
  const nBars = Math.ceil(DUR / barDur);
  const schedule = () => {
    const horizon = ac.currentTime + 0.45;
    while (bar < nBars && t0 + bar * barDur < horizon) {
      const at = t0 + bar * barDur;
      if (at < endT - 0.5) {
        const chord = plan.chords[Math.min(bar, plan.chords.length - 1)];
        for (const m of chord) padVoice(midiF(m), at, barDur);
        if (plan.mood.bass === 'held') bassAt(chord[0], at, barDur, 0.13);
        else if (plan.mood.bass === 'drone') bassAt(chord[0], at, barDur + 0.2, 0.11);
      }
      bar++;
    }
    while (step < plan.steps.length && t0 + step * stepDur < horizon) {
      const at = t0 + step * stepDur;
      if (at < endT - 0.6) {
        const st = plan.steps[step];
        if (st.pluck !== null) pluckAt(st.pluck, at, 1);
        if (st.hat) hatAt(at, st.hatV);
        if (plan.mood.bass === 'pulse' && step % 2 === 0) {
          const chord = plan.chords[Math.min(Math.floor(step / 8), plan.chords.length - 1)];
          bassAt(chord[0], at, stepDur * 0.85, 0.12);
        }
      }
      step++;
    }
    if (ac.currentTime > endT + 0.5 && schedTimer) { clearInterval(schedTimer); schedTimer = null; }
  };
  master.gain.setValueAtTime(0.8, endT - 1.0);
  master.gain.linearRampToValueAtTime(0.0001, endT - 0.05);
  schedule();
  schedTimer = setInterval(schedule, 110);
}

function stopAudio() {
  if (schedTimer) { clearInterval(schedTimer); schedTimer = null; }
  if (ac) { try { ac.close(); } catch (e) {} ac = null; master = null; }
}

/* ---------------------------------------------------------------- frame */
function renderSection(fn, tLocal, alpha) {
  // Opaque section: draw straight to the stage. The offscreen layer only earns
  // its full-frame clear + composite during the two crossfades.
  if (alpha >= 0.999) {
    ctx.save();
    fn(ctx, tLocal);
    ctx.restore();
    return;
  }
  const x2 = L.x;
  x2.save();
  x2.setTransform(DPR, 0, 0, DPR, 0, 0);
  x2.clearRect(0, 0, W, H);
  fn(x2, tLocal);
  x2.restore();
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.drawImage(L.c, 0, 0, W, H);
  ctx.restore();
}


const xfp = (t, b) => smooth(clamp((t - (b - XF / 2)) / XF));

function renderFrame(t) {
  t = clamp(t, 0, DUR);
  drawBg(t);
  const p1 = xfp(t, T1), p2 = xfp(t, T2);
  if (p1 < 1) renderSection(drawTitleCard, t, 1 - p1);
  const vizA = p1 * (1 - p2);
  if (vizA > 0.001) renderSection(drawViz, t - T1, vizA);
  if (p2 > 0.001) renderSection(drawOutro, t - T2, p2);
  drawPost(t);
  updateHud(t);
}

/* ---------------------------------------------------------------- playback */
let started = false, paused = false, tPlay = 0, lastNow = 0, elapsed = 0;

const $ = (id) => document.getElementById(id);

function updateHud(t) {
  if (HUD_OFF) return;
  const bar = $('barfill');
  if (bar) bar.style.width = (clamp(t / DUR) * 100).toFixed(2) + '%';
}

function start() {
  if (started) return;
  started = true;
  const boot = $('boot');
  if (boot) boot.classList.add('gone');
  const hud = $('hud');
  if (hud && !HUD_OFF) {
    hud.classList.add('on');
    setTimeout(() => { const k = $('keys'); if (k) k.classList.add('ghost'); }, 4200);
  }
  if (!FIXED && !NO_MUSIC) { try { initAudio(); if (ac && ac.state === 'suspended') ac.resume(); } catch (e) {} }
  lastNow = performance.now();
}

function restart() {
  tPlay = 0;
  stopAudio();
  if (started && !FIXED && !NO_MUSIC) { try { initAudio(); } catch (e) {} }
}

function animate() {
  requestAnimationFrame(animate);
  const now = performance.now();
  let dt = (now - lastNow) / 1000;
  lastNow = now;
  if (dt > 0.1) dt = 0.1;
  if (started && !paused) {
    tPlay += dt;
    if (tPlay >= DUR) {
      if (LOOP) restart();
      else tPlay = DUR;
    }
  }
  renderFrame(started ? tPlay : Math.min(0.0, tPlay));
}

/* controls */
window.addEventListener('pointerdown', start);
window.addEventListener('keydown', (e) => {
  if (e.code === 'Space') { if (!started) start(); else { paused = !paused; if (ac) (paused ? ac.suspend() : ac.resume()); const pi = $('paused'); if (pi) pi.style.opacity = paused ? 1 : 0; } e.preventDefault(); }
  else if (e.key === 'ArrowRight') { tPlay = clamp(tPlay + 5, 0, DUR); }
  else if (e.key === 'ArrowLeft') { tPlay = clamp(tPlay - 5, 0, DUR); }
  else if (e.key === 'r' || e.key === 'R') restart();
  else if (e.key === 'l' || e.key === 'L') { LOOP = !LOOP; }
  else if (e.key === 'h' || e.key === 'H') { const hud = $('hud'); if (hud) hud.classList.toggle('on'); }
});

let resizeT = null;
window.addEventListener('resize', () => {
  clearTimeout(resizeT);
  resizeT = setTimeout(() => { sizeAll(); initBg(); initPost(); buildLayouts(); renderFrame(started ? tPlay : 0); }, 140);
});

/* ---------------------------------------------------------------- harness */
window.__start = start;
window.__tick = (dt) => { elapsed = clamp(elapsed + dt, 0, DUR); tPlay = elapsed; if (!started) started = true; renderFrame(elapsed); };
window.__seek = (t) => { elapsed = clamp(t, 0, DUR); tPlay = elapsed; if (!started) started = true; renderFrame(elapsed); };

/* ---------------------------------------------------------------- boot */
async function preloadFonts() {
  const wants = [
    fontStr('display', 64),
    fontStr('body', 32),
    fontStr('body', 32, { w: 500 }),
    fontStr('body', 32, { w: 600 }),
  ];
  try {
    await Promise.race([
      Promise.allSettled(wants.map(f => document.fonts.load(f, 'AaBb019'))).then(() => document.fonts.ready),
      new Promise(res => setTimeout(res, 2500)),
    ]);
  } catch (e) { /* fallback stacks are fine */ }
}

(async function init() {
  try {
    sizeAll();
    await preloadFonts();
    plan = buildPlan();
    initBg();
    initPost();
    buildLayouts();
    const t0 = parseFloat(PARAMS.get('t') || '0') || 0;
    if (t0 > 0) tPlay = elapsed = clamp(t0, 0, DUR);
    renderFrame(tPlay);
    if (!FIXED) animate();
    window.__READY__ = true;
    if (AUTOSTART) setTimeout(start, 120);
  } catch (err) {
    showFatal('ENGINE INIT FAILED', String(err && err.stack || err));
  }
})();

})();
