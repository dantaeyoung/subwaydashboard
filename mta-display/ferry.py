"""
NYC Ferry departures from Greenpoint, split by direction.

The realtime feed only lists ferries that are already underway (usually one per
direction), so we start from today's published schedule (static GTFS) and
replace scheduled times with realtime ones whenever a trip appears in the feed.
Realtime trip_ids match the static trips.txt, which gives each trip its
direction and headsign.
"""

import csv
import io
import os
import time
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import pytz
import requests

# nyct_gtfs bundles its own compiled GTFS-realtime protobuf. Importing
# google.transit.gtfs_realtime_pb2 as well crashes with "duplicate file name
# gtfs-realtime.proto", so reuse nyct_gtfs's copy for the ferry feed.
from nyct_gtfs.compiled_gtfs import gtfs_realtime_pb2

GREENPOINT_STOP_ID = "18"
STATIC_GTFS_URL = "http://nycferry.connexionz.net/rtt/public/resource/gtfs.zip"
REALTIME_URL = "http://nycferry.connexionz.net/rtt/public/utility/gtfsrealtime.aspx/tripupdate"
CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "ferry_gtfs.zip")
CACHE_MAX_AGE_SECS = 24 * 3600
EASTERN = pytz.timezone("America/New_York")

# Short names for the two directions through Greenpoint, keyed by direction_id.
DIRECTION_LABELS = {"1": "East 34th St", "0": "Wall St"}


def _load_static_zip():
    """Return the static GTFS zip bytes, refreshing the on-disk cache daily."""
    fresh = os.path.exists(CACHE_PATH) and time.time() - os.path.getmtime(CACHE_PATH) < CACHE_MAX_AGE_SECS
    if not fresh:
        try:
            r = requests.get(STATIC_GTFS_URL, timeout=20)
            r.raise_for_status()
            zipfile.ZipFile(io.BytesIO(r.content)).testzip()  # reject error pages
            os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
            with open(CACHE_PATH, "wb") as f:
                f.write(r.content)
        except Exception as e:
            print(f"Ferry schedule download failed ({e}); using cached copy if any")
    if os.path.exists(CACHE_PATH):
        with open(CACHE_PATH, "rb") as f:
            return f.read()
    return None


def _read_csv(zf, name):
    with zf.open(name) as f:
        return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")))


def _active_services(zf, day):
    """service_ids running on `day` (a date), per calendar.txt + calendar_dates.txt."""
    ymd = day.strftime("%Y%m%d")
    weekday = day.strftime("%A").lower()
    active = {
        r["service_id"]
        for r in _read_csv(zf, "calendar.txt")
        if r["start_date"] <= ymd <= r["end_date"] and r[weekday] == "1"
    }
    if "calendar_dates.txt" in zf.namelist():
        for r in _read_csv(zf, "calendar_dates.txt"):
            if r["date"] == ymd:
                if r["exception_type"] == "1":
                    active.add(r["service_id"])
                elif r["exception_type"] == "2":
                    active.discard(r["service_id"])
    return active


def _scheduled_departures(zip_bytes, now):
    """{trip_id: (direction_id, departure datetime)} at Greenpoint, for yesterday's
    and today's service days (yesterday's covers trips running past midnight)."""
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    trips = {r["trip_id"]: r for r in _read_csv(zf, "trips.txt")}
    stop_times = [r for r in _read_csv(zf, "stop_times.txt") if r["stop_id"] == GREENPOINT_STOP_ID]

    departures = {}
    today = now.date()
    for day in (today - timedelta(days=1), today):
        services = _active_services(zf, day)
        midnight = EASTERN.localize(datetime(day.year, day.month, day.day))
        for st in stop_times:
            trip = trips.get(st["trip_id"])
            if not trip or trip["service_id"] not in services:
                continue
            h, m, s = (int(x) for x in (st["departure_time"] or st["arrival_time"]).split(":"))
            # GTFS times can exceed 24:00 for trips that run past midnight.
            departures[st["trip_id"]] = (trip["direction_id"], midnight + timedelta(hours=h, minutes=m, seconds=s))
    return departures, trips


def _apply_realtime(departures, trips):
    """Overwrite scheduled times with realtime predictions; drop canceled trips."""
    feed = gtfs_realtime_pb2.FeedMessage()
    r = requests.get(REALTIME_URL, timeout=10)
    r.raise_for_status()
    feed.ParseFromString(r.content)

    canceled = gtfs_realtime_pb2.TripDescriptor.ScheduleRelationship.Value("CANCELED")
    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue
        tu = entity.trip_update
        trip_id = tu.trip.trip_id
        if tu.trip.schedule_relationship == canceled:
            departures.pop(trip_id, None)
            continue
        trip = trips.get(trip_id)
        if not trip:
            continue  # unknown trip: we can't tell which direction it's going
        for stu in tu.stop_time_update:
            if stu.stop_id != GREENPOINT_STOP_ID:
                continue
            event = stu.departure if stu.HasField("departure") else stu.arrival
            if event.time:
                departures[trip_id] = (trip["direction_id"], datetime.fromtimestamp(event.time, EASTERN))


def get_ferry_departures(limit=2):
    """Next departures from Greenpoint by direction.

    Returns {label: [(minutes, datetime), ...]} with one entry per direction, soonest
    first, e.g. {"East 34th St": [(4, ...), (34, ...)], "Wall St": [(19, ...)]}. An empty list means no more
    ferries are scheduled. Returns None if no data could be loaded at all.
    """
    now = datetime.now(EASTERN)
    zip_bytes = _load_static_zip()
    departures, trips = ({}, {})
    if zip_bytes:
        try:
            departures, trips = _scheduled_departures(zip_bytes, now)
        except Exception as e:
            print(f"Error reading ferry schedule: {e}")

    try:
        _apply_realtime(departures, trips)
        realtime_ok = True
    except Exception as e:
        print(f"Error fetching ferry realtime feed: {e}")
        realtime_ok = False

    if not trips and not realtime_ok:
        return None

    by_direction = defaultdict(list)
    for direction_id, when in departures.values():
        minutes = int((when - now).total_seconds() // 60)
        if minutes >= 0:
            by_direction[direction_id].append((minutes, when))

    return {
        label: sorted(by_direction.get(direction_id, []))[:limit]
        for direction_id, label in DIRECTION_LABELS.items()
    }


if __name__ == "__main__":
    print(get_ferry_departures())
