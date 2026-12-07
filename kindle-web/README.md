# Kindle web dashboard

The Kindle dashboard as a web page: an HTML/CSS (Jinja2) template filled with live
data, screenshotted by headless Chromium every minute and turned into the Kindle's
600×800 grayscale PNG. A password-protected web editor lets you change the design
in the browser and publish it to the Kindle.

Live at https://public-tools.exe.xyz/kindledashboard/ (viewer),
`/kindledashboard/editor` (editor) and `/kindledashboard/dashboard.png` (what the
Kindle fetches).

## Pieces

| File | What it does |
|---|---|
| `data.py` | Collects G train, NYC Ferry and weather data (via `../mta-display`) into plain JSON for templates, incl. display strings, the sunrise/sunset gradient and which rain-chance values to label |
| `render.py` | data → template → Chromium screenshot (2× supersampled) → e-ink processing (contrast curve, 16 gray levels, dithering on gradients only) → rotated PNG. Falls back to the old Pillow renderer if the template fails |
| `editor.py` | Flask app: login, drafts, live preview (the real server render), test render, publish with version history |
| `templates/default.html` | The built-in landscape design (800×600, rotated onto the panel) |
| `templates/portrait.html` | The built-in portrait design (600×800, Kindle upright) |
| `static/editor.html` | The editor page |
| `deploy/` | systemd units and nginx site config as installed on the server |

## Template notes

- Variables: `rows[]`, `weather` (incl. `hours[]` with `temp`, `level`, `rain`, `rain_label`, `icon`), `now`, `date`, `assets`. The editor's **Data** tab shows live values.
- `smooth_path([[x, y], ...])` returns SVG path data for a smooth curve (monotone spline: no overshoot).
- `<meta name="kindle-contrast" content="1.4">` sets the e-ink contrast boost (1 = none).
- `<meta name="kindle-orientation" content="portrait">` makes a 600×800 design shown upright; without it designs are 800×600 and rotated. `weather.sky` gives the night/day shading as color stops on the hour scale, for any layout.
- Fonts: use the bundled `DashSans` files, not `Helvetica.ttf`. Chrome on macOS adds 15% to the ascent of fonts *named* Helvetica, Linux Chrome doesn't, so text would sit ~3px differently in the PNG than in a Mac preview.
- Templates run in Jinja's sandbox. Avoid field names that clash with dict methods (`h.pop` is `dict.pop`), hence `rain` rather than `pop`.

## Demo weather

Write `~/kindle-dash/state/fake_weather.json` on the server to override rain chances and icons until `expires` (unix time):

```json
{"expires": 1796660000, "rain": [0, 0, 0, 0, 0, 10, 30, 60, 85, 95, 80, 50],
 "icons": [null, null, null, null, null, "cloudy", "drizzle", "rain", "heavy-rain", "thunderstorm", "heavy-rain", "rain"]}
```

## Server setup (public-tools.exe.xyz)

- Code in `~/kindle-dash/app` (this repo's `pyproject.toml`, `uv.lock`, `mta-display/`, `kindle-web/`), venv via `uv sync --frozen`, Chromium via `.venv/bin/playwright install chromium` (+ `sudo .venv/bin/playwright install-deps chromium`).
- State in `~/kindle-dash/state` (draft, published template, versions, latest data).
- Editor password and session key in `~/kindle-dash/editor.env` (`KDASH_PASSWORD=`, `KDASH_SECRET=`), mode 600. Not in this repo.
- Install `deploy/*.service`, `deploy/*.timer` into `/etc/systemd/system/`, `deploy/nginx-site.conf` as `/etc/nginx/sites-available/default`; enable `kindle-dash.timer` and `kindle-dash-web.service`.

To deploy code changes: copy the changed files into `~/kindle-dash/app/` and `sudo systemctl restart kindle-dash-web`. The timer picks up renderer/data changes on its next run. Template changes go through the editor (Publish), since the live design is the published copy in `state/`.
