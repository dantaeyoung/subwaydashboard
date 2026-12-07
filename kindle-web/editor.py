#!/usr/bin/env python3
"""
Web editor for the Kindle dashboard template.

Edit the Jinja2/HTML template in the browser with a live preview, then Publish:
the template is test-rendered, saved as a new version, and rendered to the PNG
the Kindle polls. Everything except the login page and static assets needs the
password (KDASH_PASSWORD).

Environment:
  KDASH_PASSWORD   editor password (required)
  KDASH_SECRET     session signing key (required)
  KDASH_STATE      state dir (default ~/kindle-dash/state)
  KDASH_OUTPUT     PNG the Kindle fetches
  KDASH_PREFIX     URL path the app is served under (default /kindledashboard)
"""

import functools
import hmac
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime

from flask import Blueprint, Flask, abort, jsonify, redirect, request, send_file, send_from_directory, session
from jinja2 import TemplateError, TemplateSyntaxError

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import render as renderer  # noqa: E402

STATE = os.environ.get("KDASH_STATE", os.path.expanduser("~/kindle-dash/state"))
OUTPUT = os.environ.get("KDASH_OUTPUT", "/var/www/html/kindledashboard/dashboard.png")
PREFIX = os.environ.get("KDASH_PREFIX", "/kindledashboard").rstrip("/")
DRAFT = os.path.join(STATE, "draft.html")
PUBLISHED = os.path.join(STATE, "published.html")
VERSIONS = os.path.join(STATE, "versions")
DATA = os.path.join(STATE, "data.json")
TEST_PNG = os.path.join(STATE, "test.png")
PREVIEW_PNG = os.path.join(STATE, "preview.png")
_render_lock = threading.Lock()  # one Chromium render at a time
RENDER_PY = os.path.join(HERE, "render.py")

app = Flask(__name__, static_folder=None)
bp = Blueprint("kdash", __name__)  # all routes live under PREFIX
app.secret_key = os.environ["KDASH_SECRET"]
app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=30 * 24 * 3600,
                  # other apps share this host: keep our cookie to our own path
                  SESSION_COOKIE_NAME="kdash_session", SESSION_COOKIE_PATH=PREFIX or "/")
PASSWORD = os.environ["KDASH_PASSWORD"]


# ---------- helpers ----------

def _read(path, default=None):
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return default


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def _ensure_state():
    os.makedirs(VERSIONS, exist_ok=True)
    if not os.path.exists(PUBLISHED):
        _write(PUBLISHED, _read(renderer.DEFAULT_TEMPLATE))
    if not os.path.exists(DRAFT):
        _write(DRAFT, _read(PUBLISHED))


def _data():
    """Latest data written by the every-minute render; fetch live if missing."""
    raw = _read(DATA)
    if raw:
        return json.loads(raw)
    import data as data_mod
    d = json.loads(json.dumps(data_mod.collect(), default=str))
    _write(DATA, json.dumps(d, indent=2))
    return d


def _versions():
    out = []
    for name in sorted(os.listdir(VERSIONS), reverse=True):
        if name.endswith(".html"):
            vid = name[:-5]
            meta = json.loads(_read(os.path.join(VERSIONS, vid + ".json"), "{}"))
            out.append({"id": vid, "published_at": meta.get("published_at", vid), "note": meta.get("note", "")})
    return out


def _run_render(template_path, output, extra=()):
    """Run the real renderer in a subprocess (Chromium per run, isolated)."""
    cmd = [sys.executable, RENDER_PY, "--template", template_path, "--data", DATA, "--output", output, *extra]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=90, cwd=HERE)
    return p.returncode, (p.stdout + p.stderr).strip()


def _test_render(template_src, output=TEST_PNG, landscape=False):
    """Render a template with the real renderer, without fallback. Returns (ok, log)."""
    _data()  # make sure cached data exists
    with tempfile.NamedTemporaryFile("w", suffix=".html", dir=STATE, delete=False) as f:
        f.write(template_src)
        tmp = f.name
    try:
        with _render_lock:
            code, log = _run_render(tmp, output, ["--no-fallback"] + (["--landscape"] if landscape else []))
        return code == 0, log
    finally:
        os.unlink(tmp)


def login_required(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        if not session.get("ok"):
            if request.path.startswith(PREFIX + "/api/"):
                return jsonify(error="not logged in"), 401
            return redirect(PREFIX + "/login")
        # Cheap CSRF guard for state-changing API calls (browsers won't send this
        # header cross-site without a CORS preflight, which we never allow).
        if request.method != "GET" and request.headers.get("X-Requested-With") != "kdash":
            abort(403)
        return fn(*a, **kw)
    return wrapper


# ---------- pages ----------

@bp.get("/")
def index():
    # Public viewer: what the Kindle is showing right now, plus a link to the editor.
    return """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>Kindle dashboard</title>
<style>
  body { margin:0; min-height:100vh; display:flex; flex-direction:column; align-items:center; justify-content:center;
         gap:16px; padding:24px; box-sizing:border-box; background:#f4f4f2; color:#1b1b1b; font:15px/1.4 system-ui, sans-serif; }
  h1 { font-size:18px; margin:0; font-weight:600; }
  /* The PNG is rotated 90° for the Kindle; turn it back so it reads in landscape. */
  .frame { position:relative; width:min(100%, 800px); aspect-ratio:4/3; background:#fff; border-radius:8px;
           overflow:hidden; box-shadow:0 1px 3px #0002, 0 0 0 1px #0001; }
  .frame img { position:absolute; left:50%; top:50%; width:75%; transform:translate(-50%,-50%) rotate(90deg); }
  /* Portrait designs are shown as-is. */
  .frame.portrait { width:min(100%, 600px); aspect-ratio:3/4; }
  .frame.portrait img { width:100%; transform:translate(-50%,-50%); }
  .bar { width:min(100%, 800px); display:flex; justify-content:space-between; align-items:center; color:#6b6b66; font-size:13px; }
  a.btn { background:#0b6e4f; color:#fff; text-decoration:none; padding:8px 14px; border-radius:8px; font-weight:500; }
  a { color:inherit; }
</style></head><body>
<h1>Kindle dashboard</h1>
<div class=frame><img id=img src="dashboard.png" alt="Current Kindle dashboard"></div>
<div class=bar>
  <span>Live image, re-rendered every minute &middot; <span id=upd></span> &middot; <a href="dashboard.png">raw PNG</a></span>
  <a class=btn href="editor">Open editor &rarr;</a>
</div>
<script>
  const img = document.getElementById("img"), upd = document.getElementById("upd");
  const frame = document.querySelector(".frame");
  const refresh = async () => {
    try {
      const info = await (await fetch("dashboard-info", { cache: "no-store" })).json();
      frame.classList.toggle("portrait", info.orientation === "portrait");
    } catch (e) {}
    img.src = "dashboard.png?t=" + Date.now(); upd.textContent = "updated " + new Date().toLocaleTimeString();
  };
  refresh(); setInterval(refresh, 30000);
</script>
</body></html>"""


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    if request.method == "POST":
        if hmac.compare_digest(request.form.get("password", ""), PASSWORD):
            session.permanent = True
            session["ok"] = True
            return redirect(PREFIX + "/editor")
        time.sleep(1.5)  # slow down guessing
        error = "Wrong password."
    return f"""<!doctype html><meta name=viewport content="width=device-width">
<title>Kindle dashboard editor</title>
<style>body{{font:16px system-ui;display:grid;place-items:center;height:90vh;background:#f4f4f2}}
form{{background:#fff;padding:28px;border-radius:12px;box-shadow:0 1px 4px #0002;display:grid;gap:12px;width:260px}}
input,button{{font:inherit;padding:9px 11px;border-radius:8px;border:1px solid #ccc}}
button{{background:#111;color:#fff;border:0;cursor:pointer}}.e{{color:#b00}}</style>
<form method=post><b>Kindle dashboard editor</b>
<input type=password name=password placeholder=Password autofocus>
<button>Log in</button><div class=e>{error}</div></form>"""


@bp.post("/logout")
@login_required
def logout():
    session.clear()
    return jsonify(ok=True)


@bp.get("/editor")
@login_required
def editor():
    return send_from_directory(os.path.join(HERE, "static"), "editor.html")


@bp.get("/assets/<path:p>")
def assets(p):
    # fonts/ and icons/ for previews (not sensitive, so no login needed)
    if not (p.startswith("fonts/") or p.startswith("icons/")):
        abort(404)
    return send_from_directory(renderer.ASSETS_DIR, p)


# ---------- API ----------

@bp.get("/api/state")
@login_required
def state():
    _ensure_state()
    draft, published = _read(DRAFT), _read(PUBLISHED)
    d = _data()
    return jsonify(draft=draft, published=published, dirty=draft != published,
                   versions=_versions(), data=d,
                   data_age_secs=int(time.time() - os.path.getmtime(DATA)) if os.path.exists(DATA) else None,
                   kindle_png_url=PREFIX + "/dashboard.png")


@bp.put("/api/draft")
@login_required
def save_draft():
    _write(DRAFT, request.get_json()["template"])
    return jsonify(ok=True, dirty=_read(DRAFT) != _read(PUBLISHED))


@bp.post("/api/preview")
@login_required
def preview():
    src = request.get_json()["template"]
    try:
        html = renderer.render_html(src, _data(), PREFIX + "/assets")
        return jsonify(html=html, orientation=renderer.orientation_from_html(html))
    except TemplateSyntaxError as e:
        return jsonify(error=f"Line {e.lineno}: {e.message}", line=e.lineno)
    except TemplateError as e:
        return jsonify(error=f"Template error: {e}")
    except Exception as e:  # e.g. bad arithmetic on data
        return jsonify(error=f"{type(e).__name__}: {e}")


@bp.post("/api/render")
@login_required
def render_test():
    ok, log = _test_render(request.get_json()["template"])
    if not ok:
        return jsonify(ok=False, error=log[-2000:])
    return jsonify(ok=True, png_url=f"api/test.png?t={int(time.time() * 1000)}")


@bp.post("/api/render-preview")
@login_required
def render_preview():
    """The draft rendered exactly as the Kindle PNG is (same Chromium, fonts and
    grayscale), but left in landscape for viewing."""
    ok, log = _test_render(request.get_json()["template"], PREVIEW_PNG, landscape=True)
    if not ok:
        return jsonify(ok=False, error=log[-2000:])
    return jsonify(ok=True, png_url=f"api/preview.png?t={int(time.time() * 1000)}")


@bp.get("/api/preview.png")
@login_required
def preview_png():
    return send_file(PREVIEW_PNG, mimetype="image/png", max_age=0)


@bp.get("/api/test.png")
@login_required
def test_png():
    return send_file(TEST_PNG, mimetype="image/png", max_age=0)


@bp.post("/api/publish")
@login_required
def publish():
    body = request.get_json()
    src = body["template"]
    _write(DRAFT, src)
    ok, log = _test_render(src)
    if not ok:
        return jsonify(ok=False, error="Not published: the template failed to render.\n\n" + log[-2000:])
    vid = datetime.now().strftime("%Y%m%d-%H%M%S")
    _write(os.path.join(VERSIONS, vid + ".html"), src)
    _write(os.path.join(VERSIONS, vid + ".json"),
           json.dumps({"published_at": datetime.now().strftime("%b %-d, %Y %-I:%M:%S %p"),
                       "note": body.get("note", "")}))
    _write(PUBLISHED, src)
    # Update the Kindle's PNG right away instead of waiting for the next minute.
    code, log = _run_render(PUBLISHED, OUTPUT)
    return jsonify(ok=True, version=vid, render_log=log[-500:], versions=_versions())


@bp.get("/api/versions/<vid>")
@login_required
def get_version(vid):
    if not vid.replace("-", "").isdigit():
        abort(404)
    src = _read(os.path.join(VERSIONS, vid + ".html"))
    if src is None:
        abort(404)
    return jsonify(template=src)


@bp.get("/api/default")
@login_required
def default_template():
    name = request.args.get("name", "default")
    if name not in ("default", "portrait"):
        abort(404)
    return jsonify(template=_read(os.path.join(HERE, "templates", name + ".html")))


@bp.get("/dashboard-info")
def dashboard_info():
    """Orientation of the PNG currently served to the Kindle (public, for the viewer)."""
    info = _read(OUTPUT + ".json")
    return jsonify(json.loads(info) if info else {"orientation": "landscape"})


app.register_blueprint(bp, url_prefix=PREFIX)


if __name__ == "__main__":
    _ensure_state()
    from waitress import serve
    serve(app, host="127.0.0.1", port=int(os.environ.get("KDASH_PORT", "8100")), threads=4)
