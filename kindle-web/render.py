#!/usr/bin/env python3
"""
Render the dashboard template to the Kindle PNG.

  data (data.py) -> Jinja2 template (HTML) -> headless Chromium screenshot at
  800x600 -> rotate 90° -> grayscale -> atomic write to --output

If the template fails to render, falls back to the original Pillow renderer
(mta-display/mta_display.py) so the Kindle never shows a stale image because of
a template mistake.

Usage:
  render.py [--template FILE] [--data FILE.json] [--output FILE.png]
            [--save-data FILE.json] [--no-fallback] [--landscape]
"""

import argparse
import json
import os
import re
import sys
import tempfile
import traceback

from jinja2.sandbox import SandboxedEnvironment
from PIL import Image, ImageChops, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.normpath(os.path.join(HERE, "..", "mta-display"))  # fonts/, icons/
DEFAULT_TEMPLATE = os.path.join(HERE, "templates", "default.html")
STATE_DIR = os.environ.get("KDASH_STATE", os.path.expanduser("~/kindle-dash/state"))
PUBLISHED_TEMPLATE = os.path.join(STATE_DIR, "published.html")


def smooth_path(points):
    """SVG path data for a smooth curve through [[x, y], ...] (x increasing).

    Monotone cubic interpolation (like d3's curveMonotoneX): smooth, passes through
    every point, and never overshoots between them, so a rain chance can't dip below
    0% and a temperature curve can't bulge past the real hourly values."""
    pts = [(float(x), float(y)) for x, y in points]
    if len(pts) < 2:
        return f"M{pts[0][0]:.2f},{pts[0][1]:.2f}" if pts else ""
    n = len(pts)
    h = [pts[i + 1][0] - pts[i][0] for i in range(n - 1)]
    s = [(pts[i + 1][1] - pts[i][1]) / h[i] if h[i] else 0.0 for i in range(n - 1)]
    sign = lambda v: (v > 0) - (v < 0)
    t = [0.0] * n  # tangent (dy/dx) at each point
    for i in range(1, n - 1):
        p = (s[i - 1] * h[i] + s[i] * h[i - 1]) / (h[i - 1] + h[i])
        t[i] = (sign(s[i - 1]) + sign(s[i])) * min(abs(s[i - 1]), abs(s[i]), 0.5 * abs(p))
    t[0] = (3 * s[0] - t[1]) / 2 if n > 2 else s[0]
    t[-1] = (3 * s[-1] - t[-2]) / 2 if n > 2 else s[-1]
    out = [f"M{pts[0][0]:.2f},{pts[0][1]:.2f}"]
    for i in range(n - 1):
        (x0, y0), (x1, y1) = pts[i], pts[i + 1]
        dx = (x1 - x0) / 3
        out.append(f"C{x0 + dx:.2f},{y0 + dx * t[i]:.2f} {x1 - dx:.2f},{y1 - dx * t[i + 1]:.2f} {x1:.2f},{y1:.2f}")
    return " ".join(out)


def render_html(template_src, data, assets_url):
    # Sandboxed: templates are edited through the web editor, so they must not
    # be able to reach Python internals.
    env = SandboxedEnvironment(autoescape=True)
    env.globals["smooth_path"] = smooth_path
    return env.from_string(template_src).render(**data, assets=assets_url)


# Render at 2x and downscale: smoother anti-aliasing than Chromium's 1x text, and
# no colored subpixel fringes (which turn into gray smudges in the grayscale PNG).
SUPERSAMPLE = 2
CHROMIUM_ARGS = ["--allow-file-access-from-files", "--disable-lcd-text", "--font-render-hinting=none"]


def screenshot(html, width=800, height=600):
    """Render HTML in headless Chromium; return a PIL image at width x height."""
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory() as tmp:
        page_path = os.path.join(tmp, "dashboard.html")
        shot_path = os.path.join(tmp, "shot.png")
        with open(page_path, "w") as f:
            f.write(html)
        with sync_playwright() as p:
            browser = p.chromium.launch(args=CHROMIUM_ARGS)
            try:
                page = browser.new_page(viewport={"width": width, "height": height},
                                        device_scale_factor=SUPERSAMPLE)
                page.goto("file://" + page_path, wait_until="load", timeout=20000)
                page.evaluate("document.fonts.ready")
                page.screenshot(path=shot_path, clip={"x": 0, "y": 0, "width": width, "height": height})
            finally:
                browser.close()
        img = Image.open(shot_path).convert("RGB")
        if img.size != (width, height):
            img = img.resize((width, height), Image.Resampling.LANCZOS)
        return img


# E-ink "white" is the panel's own light gray, so contrast comes from making
# everything else darker. A gamma curve keeps pure white and pure black, pushes
# mid-grays darker (crisper anti-aliased text, darker light-gray UI), then we
# quantize to the Kindle 4's 16 gray levels so previews show what the panel shows.
# A template can set its own strength: <meta name="kindle-contrast" content="1.4">
DEFAULT_CONTRAST = 1.4
_CONTRAST_META = re.compile(r'<meta\s+name=["\']kindle-contrast["\']\s+content=["\']([\d.]+)["\']', re.I)


# Orientation: "landscape" designs are 800x600 and get rotated 90° to fill the
# Kindle's 600x800 panel (Kindle on its side); "portrait" designs are 600x800 and
# aren't rotated (Kindle upright). Set by <meta name="kindle-orientation" content="portrait">.
_ORIENT_META = re.compile(r'<meta\s+name=["\']kindle-orientation["\']\s+content=["\'](\w+)["\']', re.I)
SIZES = {"landscape": (800, 600), "portrait": (600, 800)}


def orientation_from_html(html):
    m = _ORIENT_META.search(html)
    o = m.group(1).lower() if m else "landscape"
    return o if o in SIZES else "landscape"


def contrast_from_html(html):
    m = _CONTRAST_META.search(html)
    try:
        return min(max(float(m.group(1)), 0.5), 3.0) if m else DEFAULT_CONTRAST
    except ValueError:
        return DEFAULT_CONTRAST


EINK_LEVELS = list(range(0, 256, 17))  # the Kindle 4's 16 grays
_EINK_PALETTE = Image.new("P", (1, 1))
_EINK_PALETTE.putpalette([c for v in EINK_LEVELS for c in (v, v, v)] + [0] * 3 * (256 - len(EINK_LEVELS)))


def eink(img, contrast=DEFAULT_CONTRAST):
    """Grayscale + contrast curve + 16-level quantization.

    Smooth areas (like the sunrise/sunset fade) are dithered so they don't break into
    visible stripes; sharp edges (text, lines, icons) are quantized without dithering
    so they stay crisp instead of speckled."""
    g = img.convert("L").point([round(255 * (i / 255) ** contrast) for i in range(256)])
    plain = g.point([round(v / 17) * 17 for v in range(256)])
    dithered = g.convert("RGB").quantize(palette=_EINK_PALETTE, dither=Image.Dither.FLOYDSTEINBERG).convert("L")
    # Dither only gradients: pixels whose 5x5 neighborhood varies a little. Sharp edges
    # (big variation) and flat fills (no variation) stay solid, without dither dots.
    spread = ImageChops.subtract(g.filter(ImageFilter.MaxFilter(5)), g.filter(ImageFilter.MinFilter(5)))
    keep_plain = spread.point(lambda v: 255 if v == 0 or v > 24 else 0)
    return Image.composite(plain, dithered, keep_plain)


def to_kindle(img, contrast=DEFAULT_CONTRAST):
    return eink(img, contrast).transpose(Image.Transpose.ROTATE_90)


def save_atomic(img, output):
    tmp = output + ".tmp"
    img.save(tmp, format="PNG")
    os.replace(tmp, output)


def render(template_src, data, output, landscape=False):
    """Render to `output`. With landscape=True (previews), the image is left as
    designed instead of rotated for the panel. Also writes `output`.json with the
    design's orientation, so viewers know how to display the PNG."""
    html = render_html(template_src, data, "file://" + ASSETS_DIR)
    orientation = orientation_from_html(html)
    width, height = SIZES[orientation]
    img = screenshot(html, width, height)
    contrast = contrast_from_html(html)
    if orientation == "portrait" or landscape:
        out = eink(img, contrast)          # already panel-shaped, or a preview
    else:
        out = to_kindle(img, contrast)     # landscape design, rotated onto the panel
    save_atomic(out, output)
    tmp = output + ".json.tmp"
    with open(tmp, "w") as f:
        json.dump({"orientation": orientation, "width": width, "height": height}, f)
    os.replace(tmp, output + ".json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", help="template file (default: published, else built-in)")
    ap.add_argument("--data", help="use this cached data JSON instead of fetching live data")
    ap.add_argument("--save-data", help="write the data used to this JSON file")
    ap.add_argument("--output", default="dashboard.png")
    ap.add_argument("--no-fallback", action="store_true", help="fail instead of using the Pillow renderer")
    ap.add_argument("--landscape", action="store_true", help="don't rotate (for previews)")
    args = ap.parse_args()

    template_path = args.template or (PUBLISHED_TEMPLATE if os.path.exists(PUBLISHED_TEMPLATE) else DEFAULT_TEMPLATE)
    with open(template_path) as f:
        template_src = f.read()

    if args.data:
        with open(args.data) as f:
            data = json.load(f)
    else:
        import data as data_mod
        data = data_mod.collect()
    if args.save_data:
        tmp = args.save_data + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2, default=str)
        os.replace(tmp, args.save_data)

    try:
        render(template_src, data, args.output, landscape=args.landscape)
        print(f"rendered {template_path} -> {args.output}")
    except Exception:
        traceback.print_exc()
        if args.no_fallback:
            sys.exit(1)
        print("template render failed; falling back to the Pillow renderer", file=sys.stderr)
        import mta_display as md  # on sys.path via data.py's import, or add it now
        md.create_display_image(output_path=args.output, rotate=not args.landscape, grayscale=True)
        with open(args.output + ".json", "w") as f:  # the Pillow design is landscape
            json.dump({"orientation": "landscape", "width": 800, "height": 600}, f)
        sys.exit(2)


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    sys.path.insert(0, ASSETS_DIR)
    main()
