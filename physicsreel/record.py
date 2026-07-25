#!/usr/bin/env python3
"""Record a physicsreel reel (or any contract-honoring scene) to social-ready MP4.

Vendored from sibling repo slidesmith (same harness contract; recording
technique originally from web_animation/record_scene.py).

Two modes:
  frames (default) — offline frame-stepping via ?fixedstep=1 + __tick(dt):
      every frame gets as long as it needs, ffmpeg assembles at perfect CFR,
      audio comes from a separate tiny-canvas realtime pass and is muxed in.
      This is the quality path (realtime capture judders under load).
  av — realtime canvas.captureStream + WebAudio tap via MediaRecorder:
      faster for drafts, records exactly as long as the reel plays.

Also: --shots "1.5,6,12" renders QA stills at those times (no video).

Duration defaults to the reel's own window.__DURATION__.

Standalone on purpose: stdlib + playwright only. If playwright is missing,
run under a venv that has it, e.g.:
  /home/username/code_projects/repos/image_gen_v1/.venv/bin/python -m physicsreel record reel.html
"""

from __future__ import annotations

import argparse
import base64
import glob
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

SIZES = {
    "landscape": (1920, 1080),
    "portrait": (1080, 1920),
    "square": (1080, 1080),
}

CHROME_FLAGS = [
    "--autoplay-policy=no-user-gesture-required",
    "--hide-scrollbars",
    "--force-color-profile=srgb",
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--font-render-hinting=none",
]

CAPTURE_JS = r"""
(() => {
  const taps = new WeakMap();
  window.__tapStreams = [];
  const origConnect = AudioNode.prototype.connect;
  AudioNode.prototype.connect = function (dest, ...rest) {
    try {
      if (dest && (dest instanceof AudioDestinationNode)) {
        const ctx = dest.context;
        let tap = taps.get(ctx);
        if (!tap) {
          tap = ctx.createMediaStreamDestination();
          taps.set(ctx, tap);
          window.__tapStreams.push(tap.stream);
        }
        origConnect.call(this, tap);
      }
    } catch (e) { /* capture is best-effort; never break the scene */ }
    return origConnect.call(this, dest, ...rest);
  };

  window.__capSeq = 0;
  window.__capDone = false;
  window.__capError = null;

  window.__startCapture = (fps, ms, videoBps) => {
    const canvas = document.querySelector('canvas');
    if (!canvas) { window.__capError = 'no <canvas>'; window.__capDone = true; return false; }
    const stream = canvas.captureStream(fps);
    const tracks = (window.__tapStreams[0] || { getAudioTracks: () => [] }).getAudioTracks();
    if (tracks.length) stream.addTrack(tracks[0]);
    let mime = '';
    for (const m of ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm']) {
      if (MediaRecorder.isTypeSupported(m)) { mime = m; break; }
    }
    const rec = new MediaRecorder(stream, {
      mimeType: mime || undefined,
      videoBitsPerSecond: videoBps,
      audioBitsPerSecond: 192000,
    });
    window.__rec = rec;
    rec.ondataavailable = (e) => {
      if (!e.data || !e.data.size) return;
      const seq = window.__capSeq++;
      e.data.arrayBuffer().then((buf) => {
        let bin = '';
        const bytes = new Uint8Array(buf);
        for (let i = 0; i < bytes.length; i += 0x8000) {
          bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
        }
        window.__pushChunk(seq, btoa(bin));
      });
    };
    rec.onstop = () => { setTimeout(() => { window.__capDone = true; }, 300); };
    rec.onerror = (e) => { window.__capError = String(e.error || e); window.__capDone = true; };
    rec.start(1000);
    setTimeout(() => { if (rec.state !== 'inactive') rec.stop(); }, ms);
    return true;
  };
})();
"""


def _encodes_h264(ff):
    try:
        out = subprocess.run([ff, "-hide_banner", "-encoders"],
                             capture_output=True, text=True, timeout=10)
        return "libx264" in out.stdout
    except Exception:
        return False


def find_ffmpeg():
    """First ffmpeg that can actually make an mp4 (playwright's bundled build
    is webm-only — no libx264/aac — so candidates are capability-probed)."""
    cands = []
    local = Path.home() / ".local/share/aidr-tools/ffmpeg"
    if local.exists():
        cands.append(str(local))
    on_path = shutil.which("ffmpeg")
    if on_path:
        cands.append(on_path)
    cands += sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/ffmpeg-*/ffmpeg-linux")), reverse=True)
    for c in cands:
        if _encodes_h264(c):
            return c
    return cands[0] if cands else None


def parse_size(s):
    if s in SIZES:
        return SIZES[s]
    m = re.fullmatch(r"(\d+)x(\d+)", s)
    if not m:
        sys.exit(f"--size must be one of {list(SIZES)} or WxH, got {s!r}")
    return int(m.group(1)), int(m.group(2))


def launch(p, headed):
    opts = dict(headless=not headed, args=CHROME_FLAGS)
    try:
        return p.chromium.launch(channel="chrome", **opts)
    except Exception as channel_error:
        for exe in (shutil.which("chromium"), shutil.which("chromium-browser"),
                    shutil.which("google-chrome"), "/snap/bin/chromium", "/usr/bin/google-chrome"):
            if not exe or not Path(exe).exists():
                continue
            try:
                return p.chromium.launch(executable_path=exe, **opts)
            except Exception:
                pass
        try:
            return p.chromium.launch(**opts)
        except Exception as bundled_error:
            raise RuntimeError(
                f"could not launch Chrome channel ({channel_error}) or bundled ({bundled_error})"
            ) from bundled_error


def reel_url(deck: str, extra: str, forced: dict) -> str:
    if re.match(r"^(file|https?)://", deck):
        url = deck
    else:
        path = Path(deck).resolve()
        if not path.exists():
            sys.exit(f"reel not found: {path}")
        url = path.as_uri()
    qs = [p for p in (extra or "").split("&") if p]
    for key, val in forced.items():
        if not any(q.startswith(key + "=") for q in qs):
            qs.append(f"{key}={val}")
    return url + ("&" if "?" in url else "?") + "&".join(qs)


def open_page(pw, args, w, h, url, capture=False, chunks=None, console_errors=None):
    browser = launch(pw, args.headed)
    ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
    page = ctx.new_page()
    if console_errors is not None:
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))
    if capture:
        page.add_init_script(CAPTURE_JS)
        page.expose_binding("__pushChunk", lambda _s, seq, b64: chunks.__setitem__(seq, base64.b64decode(b64)))
    page.goto(url)
    page.wait_for_function("window.__READY__ === true || !!window.__FATAL__", timeout=30_000)
    fatal = page.evaluate("window.__FATAL__ || null")
    if fatal:
        sys.exit(f"✗ reel reported fatal: {fatal}")
    return browser, ctx, page


def transcode(ff, webm, mp4, fps):
    r = subprocess.run(
        [ff, "-y", "-fflags", "+genpts", "-i", str(webm),
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
         "-vsync", "cfr", "-r", str(fps),
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(mp4)],
        capture_output=True, text=True)
    return r.returncode == 0, r.stderr


def probe(ff, path):
    info = subprocess.run([ff, "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                          capture_output=True, text=True).stderr
    return "\n   ".join(l.strip() for l in info.splitlines()
                        if "Stream #" in l or "mean_volume" in l or "Duration" in l)


def record_av(pw, args, w, h, base, seconds):
    console_errors, chunks = [], {}
    url = reel_url(args.reel, args.params, {"hud": "0", "autostart": "1"})
    print(f"▶ av {url}\n  {w}x{h} @ {args.fps}fps · {seconds:.1f}s")
    browser, ctx, page = open_page(pw, args, w, h, url, capture=True,
                                   chunks=chunks, console_errors=console_errors)
    if seconds is None:
        seconds = (page.evaluate("window.__DURATION__ || 20") or 20) + 0.3
    page.evaluate("window.__start && window.__start()")
    page.wait_for_timeout(350)  # start() builds the audio graph — the tap needs it before capture
    ms = int(seconds * 1000)
    ok = page.evaluate(f"window.__startCapture({args.fps}, {ms}, {args.bitrate})")
    if not ok:
        sys.exit(f"✗ capture could not start: {page.evaluate('window.__capError')}")
    page.wait_for_function("window.__capDone === true", timeout=ms + 40_000)
    err = page.evaluate("window.__capError")
    page.wait_for_timeout(500)
    ctx.close(); browser.close()
    if err:
        sys.exit(f"✗ MediaRecorder error: {err}")
    raw = b"".join(chunks[k] for k in sorted(chunks))
    webm = Path(f"{base}.webm")
    webm.write_bytes(raw)
    print(f"  captured {len(raw)/1e6:.1f} MB ({len(chunks)} chunks)")
    if console_errors:
        print("  console errors:\n   " + "\n   ".join(console_errors[:8]))
    return webm


def record_frames(pw, args, w, h, base, seconds, outdir):
    console_errors = []
    url = reel_url(args.reel, args.params, {"hud": "0", "autostart": "1", "fixedstep": "1"})
    browser, ctx, page = open_page(pw, args, w, h, url, console_errors=console_errors)
    if seconds is None:
        seconds = (page.evaluate("window.__DURATION__ || 20") or 20)
    total = int(round(seconds * args.fps))
    dt = 1.0 / args.fps
    frames_dir = outdir / f".frames-{base.name}"
    frames_dir.mkdir(exist_ok=True)
    print(f"▶ frames {url}\n  {w}x{h} · {total} frames @ {args.fps}fps")
    t0 = time.time()
    page.evaluate("window.__start && window.__start()")
    for i in range(total):
        data = page.evaluate(
            f"(function(){{window.__tick({dt});"
            "return document.querySelector('canvas').toDataURL('image/jpeg',0.93);})()")
        (frames_dir / f"f{i:05d}.jpg").write_bytes(base64.b64decode(data.split(",", 1)[1]))
        if i and i % 200 == 0:
            rate = i / (time.time() - t0)
            print(f"  frame {i}/{total} · {rate:.1f} fps render · ETA {(total-i)/max(rate,.01)/60:.1f} min", flush=True)
    ctx.close(); browser.close()
    print(f"  {total} frames in {(time.time()-t0)/60:.1f} min")
    if console_errors:
        print("  console errors:\n   " + "\n   ".join(console_errors[:6]))

    ff = find_ffmpeg()
    if not ff:
        sys.exit(f"✗ no ffmpeg found — frames kept in {frames_dir}")
    video_only = outdir / f"{base.name}-video.mp4"
    r = subprocess.run(
        [ff, "-y", "-framerate", str(args.fps), "-i", str(frames_dir / "f%05d.jpg"),
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", str(video_only)],
        capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"✗ ffmpeg assembly failed: {r.stderr.strip().splitlines()[-1] if r.stderr else '?'}")
    if not args.keep_frames:
        shutil.rmtree(frames_dir, ignore_errors=True)

    final = Path(f"{base}.mp4")
    if args.no_audio:
        shutil.move(video_only, final)
        return final, ff, seconds

    print("  audio pass (realtime, tiny canvas)…", flush=True)
    aud_webm = Path(f"{base}-audpass.webm")
    aud_args = argparse.Namespace(**vars(args))
    aud_args.fps = 15
    aud_args.bitrate = 500_000
    aud_webm_path = record_av(pw, aud_args, 200, 356, str(aud_webm)[:-5], seconds + 0.4)
    aud_mp4 = Path(f"{base}-audpass.mp4")
    ok, err = transcode(ff, aud_webm_path, aud_mp4, 15)
    if not ok:
        print(f"  ⚠ audio pass transcode failed ({err.strip().splitlines()[-1] if err else '?'}) — shipping video-only")
        shutil.move(video_only, final)
    else:
        r = subprocess.run(
            [ff, "-y", "-i", str(video_only), "-i", str(aud_mp4),
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "copy",
             "-movflags", "+faststart", "-shortest", str(final)],
            capture_output=True, text=True)
        if r.returncode != 0:
            print(f"  ⚠ mux failed ({r.stderr.strip().splitlines()[-1] if r.stderr else '?'}) — shipping video-only")
            shutil.move(video_only, final)
        else:
            video_only.unlink()
    aud_mp4.unlink(missing_ok=True)
    aud_webm_path.unlink(missing_ok=True)
    return final, ff, seconds


def shots(pw, args, w, h, base):
    times = [float(x) for x in args.shots.split(",") if x.strip()]
    url = reel_url(args.reel, args.params, {"hud": "0", "autostart": "1", "fixedstep": "1"})
    console_errors = []
    browser, ctx, page = open_page(pw, args, w, h, url, console_errors=console_errors)
    page.evaluate("window.__start && window.__start()")
    out = []
    for t in times:
        page.evaluate(f"window.__seek({t})")
        data = page.evaluate("document.querySelector('canvas').toDataURL('image/png')")
        p = Path(f"{base}-shot-{t:g}s.png")
        p.write_bytes(base64.b64decode(data.split(",", 1)[1]))
        out.append(p)
    ctx.close(); browser.close()
    for p in out:
        print(f"✓ {p}")
    if console_errors:
        print("  console errors:\n   " + "\n   ".join(console_errors[:8]))
        sys.exit(1)
    print("  console clean")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("reel", help="path to a reel .html (or file:// / http:// URL)")
    ap.add_argument("--mode", choices=["frames", "av"], default="frames",
                    help="frames: offline frame-step + audio pass (default, judder-free) · av: realtime draft")
    ap.add_argument("--seconds", type=float, default=None, help="default: the reel's __DURATION__")
    ap.add_argument("--size", default="portrait", help=f"{list(SIZES)} or WxH (default portrait)")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--bitrate", type=int, default=12_000_000)
    ap.add_argument("--params", default="", help="extra URL params, e.g. 'seed=7&brand=X&music=0'")
    ap.add_argument("--out", default=None, help="output dir (default: next to the deck)")
    ap.add_argument("--name", default=None)
    ap.add_argument("--shots", default=None, help="comma-separated times: QA stills instead of video")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--keep-frames", action="store_true")
    ap.add_argument("--keep-webm", action="store_true")
    args = ap.parse_args(argv)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        venv = Path("/home/username/code_projects/repos/image_gen_v1/.venv/bin/python")
        hint = f"\n  try: {venv} -m physicsreel record ..." if venv.exists() else ""
        sys.exit(f"✗ playwright not importable under {sys.executable}{hint}")

    w, h = parse_size(args.size)
    reel_path = Path(args.reel.split("?")[0])
    outdir = Path(args.out) if args.out else (reel_path.parent if reel_path.exists() else Path.cwd())
    outdir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"\.html?$", "", reel_path.name) or "reel"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = outdir / (args.name or f"{stem}-{args.size}-{stamp}")

    with sync_playwright() as pw:
        if args.shots:
            shots(pw, args, w, h, base)
            return

        if args.mode == "frames":
            final, ff, _seconds = record_frames(pw, args, w, h, base, args.seconds, outdir)
            print(f"✓ {final}\n   {probe(ff, final)}")
            return

        webm = record_av(pw, args, w, h, base, args.seconds)

    ff = find_ffmpeg()
    if not ff:
        print(f"✓ {webm}  (no ffmpeg — kept as webm)")
        return
    mp4 = Path(f"{base}.mp4")
    ok, err = transcode(ff, webm, mp4, args.fps)
    if not ok:
        print(f"✓ {webm}  (mp4 transcode failed: {err.strip().splitlines()[-1] if err else '?'})")
        return
    if not args.keep_webm:
        webm.unlink()
    print(f"✓ {mp4}\n   {probe(ff, mp4)}")


if __name__ == "__main__":
    main()
