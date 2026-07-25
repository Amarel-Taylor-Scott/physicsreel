"""Spec → one self-contained HTML file.

The engine is inlined and the spec is embedded as JSON with every `<` escaped
to \\u003c (blocks </script> breakout). The ONLY external reference the output
may contain is fonts.googleapis.com, which degrades gracefully to system stacks
offline (tests/test_render.py enforces this).
"""

from __future__ import annotations

import json
from pathlib import Path

FONT_META = {
    "Playfair Display": {"google": "Playfair+Display:ital,wght@0,500;0,600;0,700;1,500;1,600",
                         "display_weight": 600, "fallback": "serif", "italic": True},
    "Fraunces": {"google": "Fraunces:ital,wght@0,500;0,600;1,500", "display_weight": 600,
                 "fallback": "serif", "italic": True},
    "Inter": {"google": "Inter:wght@400;500;600", "display_weight": 600,
              "fallback": "sans-serif", "italic": False},
    "Manrope": {"google": "Manrope:wght@400;500;600;800", "display_weight": 800,
                "fallback": "sans-serif", "italic": False},
    "Space Grotesk": {"google": "Space+Grotesk:wght@400;500;700", "display_weight": 700,
                      "fallback": "sans-serif", "italic": False},
    "JetBrains Mono": {"google": "JetBrains+Mono:wght@400;500;700", "display_weight": 700,
                       "fallback": "monospace", "italic": False},
}

HERE = Path(__file__).parent


def _font_links(spec: dict) -> str:
    fams = {spec["fonts"]["display"], spec["fonts"]["body"]}
    parts = [f"family={FONT_META[f]['google']}" for f in sorted(fams) if f in FONT_META]
    if not parts:
        return ""
    url = "https://fonts.googleapis.com/css2?" + "&".join(parts) + "&display=swap"
    return f'<link href="{url}" rel="stylesheet">'


def finalize_fonts(spec: dict) -> dict:
    """Attach weights/fallbacks the engine needs (idempotent)."""
    f = spec["fonts"]
    dmeta = FONT_META.get(f["display"], {})
    bmeta = FONT_META.get(f["body"], {})
    f.setdefault("display_weight", dmeta.get("display_weight", 600))
    f.setdefault("body_weight", 400)
    f.setdefault("display_fallback", dmeta.get("fallback", "sans-serif"))
    f.setdefault("body_fallback", bmeta.get("fallback", "sans-serif"))
    f.setdefault("display_italic", dmeta.get("italic", False))
    return spec


def build_html(spec: dict) -> str:
    spec = finalize_fonts(spec)
    template = (HERE / "template.html").read_text(encoding="utf-8")
    engine = (HERE / "engine.js").read_text(encoding="utf-8")
    f = spec["fonts"]
    p = spec["palette"]
    # "<" only occurs inside JSON strings — escaping it neutralizes </script> and <script alike.
    spec_json = json.dumps(spec, separators=(",", ":")).replace("<", "\\u003c")

    def esc(s: str) -> str:
        return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    subs = {
        "@@TITLE@@": esc(spec["title"]),
        "@@VERSION@@": str(spec.get("physicsreel", "?")),
        "@@SEED@@": str(spec["seed"]),
        "@@THEME@@": spec["theme"],
        "@@SYSTEM@@": spec["system"],
        "@@FONT_LINKS@@": _font_links(spec),
        "@@C_BG@@": p["bg"], "@@C_INK@@": p["ink"], "@@C_DIM@@": p["dim"],
        "@@C_ACCENT@@": p["accent"],
        "@@BODY_STACK@@": f'"{f["body"]}", {f["body_fallback"]}',
        "@@DISPLAY_STACK@@": f'"{f["display"]}", {f["display_fallback"]}',
        "@@DISPLAY_WEIGHT@@": str(f["display_weight"]),
        "@@BOOT_TITLE@@": esc(spec["title"]),
        "@@BOOT_SUB@@": esc(f'{spec["system"]} · {spec["theme"]} · seed {spec["seed"]}'
                            f' · {spec["duration"]:.0f}s'),
        "@@SPEC_JSON@@": spec_json,
        "@@ENGINE_JS@@": engine,
    }
    html = template
    for k, v in subs.items():
        html = html.replace(k, v)
    return html


def write_reel(spec: dict, out_dir: str | Path, name: str) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    html_path = out / f"{name}.html"
    spec_path = out / f"{name}.spec.json"
    html_path.write_text(build_html(spec), encoding="utf-8")
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    return {"html": str(html_path), "spec": str(spec_path)}
