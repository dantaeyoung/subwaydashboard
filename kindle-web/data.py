"""
Collect everything the dashboard template needs, as plain JSON-able data.

Reuses the fetching code in ../mta-display (G train, ferry, weather) and
precomputes the fiddly bits (display strings, temperature graph positions,
the sunrise/sunset background gradient) so templates stay simple.
"""

import json
import os
import sys
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mta-display"))

import mta_display as md  # noqa: E402

WIDTH, HEIGHT = md.WIDTH, md.HEIGHT  # 800x600 landscape; rotated for the Kindle


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


def _row(row):
    minutes, times = row["minutes"], row["times"]
    if minutes is None:
        big, unit, subline = "?", "", "no data"
    elif not minutes:
        big, unit = "–", ""
        subline = "none scheduled" if row["badge"] == "ER" else "no trains"
    else:
        big, unit = md.big_departure(minutes[0], times[0])
        rest = [md.format_departure(m, t) for m, t in zip(minutes[1:], times[1:])]
        subline = ("next: " + ", ".join(rest)) if rest else ""
    return {
        "badge": row["badge"],
        "color": _hex(row["color"]),
        "destination": row["destination"],
        "minutes": minutes,
        # each departure: minutes away, clock time, and the short label used in "next:"
        "departures": [
            {"minutes": m, "clock": t.strftime("%-I:%M%p").lower(), "label": md.format_departure(m, t),
             "big": md.big_departure(m, t)[0], "unit": md.big_departure(m, t)[1]}
            for m, t in zip(minutes or [], times or [])
        ],
        "big": big,
        "unit": unit,
        "subline": subline,
        "is_ferry": row["badge"] == "ER",
    }


def _sky_gradient(hourly, sunrise, sunset, width=WIDTH, left_margin=20, right_margin=WIDTH - 20):
    """CSS linear-gradient for the weather footer: night/day shading with soft
    bands at sunrise/sunset, on the same time scale as the hour columns."""
    if not hourly or not sunrise or not sunset:
        return _hex(md.SUNRISE_GRADIENT_NIGHT_COLOR)
    spacing = (right_margin - left_margin) / len(hourly)
    first_label_x = left_margin + spacing / 2
    first_t = hourly[0]["hour_time"].timestamp()
    day = timedelta(days=1)
    sunrises = [(sunrise + k * day).timestamp() for k in (-1, 0, 1)]
    sunsets = [(sunset + k * day).timestamp() for k in (-1, 0, 1)]
    stops = []
    for x in range(0, width + 1, 4):
        t = first_t + (x - first_label_x) / spacing * 3600
        stops.append(f"{_hex(md.sky_color(t, sunrises, sunsets))} {x}px")
    return "linear-gradient(to right, " + ", ".join(stops) + ")"


def _sky_stops(hourly, sunrise, sunset, step=0.1, pad=1.5):
    """Night/day shading as layout-independent color stops: [{"h": hours, "color"}],
    where h is the time in hours relative to the first hour column's center
    (h=0 is the first column, h=1 the second, ...). Templates map h to x for
    their own column widths, e.g. x = left + (h + 0.5) * column_width."""
    if not hourly or not sunrise or not sunset:
        return []
    first_t = hourly[0]["hour_time"].timestamp()
    day = timedelta(days=1)
    sunrises = [(sunrise + k * day).timestamp() for k in (-1, 0, 1)]
    sunsets = [(sunset + k * day).timestamp() for k in (-1, 0, 1)]
    stops, h = [], -pad
    while h <= len(hourly) - 1 + pad + 1e-9:
        stops.append({"h": round(h, 2), "color": _hex(md.sky_color(first_t + h * 3600, sunrises, sunsets))})
        h += step
    return stops


def _clock(t):
    return t.strftime("%I:%M %p").lstrip("0") if t else ""


def _sun_times(sunrise, sunset):
    """Today's sunrise and sunset as "7:05 AM" ("" if unknown)."""
    return {"sunrise_time": _clock(sunrise), "sunset_time": _clock(sunset)}


def _weather():
    text, main_icon, sun_icon, sun_time, hourly, sunrise, sunset = md.get_weather()
    if not hourly:
        return {"available": False, "hours": [], "sun_icon": sun_icon, "sun_time": sun_time,
                **_sun_times(sunrise, sunset),
                "background": _hex(md.SUNRISE_GRADIENT_NIGHT_COLOR), "sky": [], "max_rain": 0,
                "summary": text}

    day = timedelta(days=1)
    sunrises = [(sunrise + k * day).timestamp() for k in (-1, 0, 1)] if sunrise else []
    sunsets = [(sunset + k * day).timestamp() for k in (-1, 0, 1)] if sunset else []
    temps = [h["temp"] for h in hourly]
    lo, hi = min(temps), max(temps)
    hours = []
    for h in hourly:
        icon = md.get_weather_icon(h["condition"])
        is_night = bool(sunrises and sunsets and not md.is_daytime(h["hour_time"].timestamp(), sunrises, sunsets))
        if is_night and icon in ("sunny",):
            icon = "clear-night"
        hours.append({
            "label": h["time"],
            "temp": h["temp"],
            "condition": h["condition"],
            "icon": icon,
            "is_night": is_night,
            # chance of rain/snow, 0-100 (not "pop": h.pop is dict.pop in templates)
            "rain": h.get("pop", 0),
            # 0 = coldest hour in the window, 1 = warmest (for the bar graph)
            "level": (h["temp"] - lo) / (hi - lo) if hi > lo else 0.5,
        })
    return {
        "available": True,
        "summary": text,
        "main_icon": main_icon,
        "sun_icon": sun_icon,
        "sun_time": sun_time,
        **_sun_times(sunrise, sunset),
        "hours": hours,
        "min_temp": lo,
        "max_temp": hi,
        "max_rain": max(h.get("pop", 0) for h in hourly),
        "background": _sky_gradient(hourly, sunrise, sunset),  # CSS, for the 800px landscape layout
        "sky": _sky_stops(hourly, sunrise, sunset),             # any layout: see _sky_stops
    }


FAKE_WEATHER = os.path.join(os.environ.get("KDASH_STATE", os.path.expanduser("~/kindle-dash/state")),
                            "fake_weather.json")


def _apply_fake_weather(weather):
    """Demo override: if state/fake_weather.json exists and hasn't expired, replace
    each hour's rain chance (and optionally its icon) with the values in it, e.g.
      {"expires": 1796660000, "rain": [0, 0, 5, 60, 90, ...], "icons": [null, null, "rain", ...]}
    Used to preview how the dashboard looks in weather we don't have right now."""
    try:
        with open(FAKE_WEATHER) as f:
            fake = json.load(f)
    except (FileNotFoundError, ValueError):
        return weather
    if fake.get("expires", 0) < time.time():
        return weather
    for i, h in enumerate(weather["hours"]):
        if i < len(fake.get("rain", [])):
            h["rain"] = fake["rain"][i]
        icons = fake.get("icons", [])
        if i < len(icons) and icons[i]:
            h["icon"] = icons[i]
    if weather["hours"]:
        weather["max_rain"] = max(h["rain"] for h in weather["hours"])
    weather["fake"] = True
    return weather


RAIN_LIKELY = 50  # percent


def _mark_rain_labels(weather):
    """Pick which hours get a rain-chance label, so the graph isn't cluttered.

    For each stretch of hours above RAIN_LIKELY: its first hour, its peak and its
    last hour (e.g. 60%, 95%, 80%). If rain never gets that likely, only the single
    highest hour, and only if it's at least 10%. Sets hours[i]["rain_label"]."""
    hours = weather["hours"]
    rain = [h["rain"] for h in hours]
    picked = set()
    i = 0
    while i < len(rain):
        if rain[i] > RAIN_LIKELY:
            j = i
            while j + 1 < len(rain) and rain[j + 1] > RAIN_LIKELY:
                j += 1
            peak = max(range(i, j + 1), key=lambda k: rain[k])
            picked |= {i, peak, j}
            i = j + 1
        else:
            i += 1
    if not picked and rain and max(rain) >= 10:
        picked.add(rain.index(max(rain)))
    for k, h in enumerate(hours):
        h["rain_label"] = k in picked
    return weather


def collect():
    now = datetime.now()
    return {
        "width": WIDTH,
        "height": HEIGHT,
        "rows": [_row(r) for r in md.get_rows()],
        "weather": _mark_rain_labels(_apply_fake_weather(_weather())),
        "now": now.strftime("%I:%M %p"),
        "date": now.strftime("%a %b %-d"),
        "generated_at": now.isoformat(timespec="seconds"),
    }


if __name__ == "__main__":
    import json
    print(json.dumps(collect(), indent=2, default=str))
