#!/usr/bin/env python3
"""
Santa Tracker for FPP - engine for the fpp-santa-tracker plugin.

Draws a world map with Santa's live position (from the plugin's own route,
route.json, built from Natural Earth by tools/make_route.py) plus an info panel, or scrolls a text message, on a Pixel Overlay
Model. All settings come from the plugin's settings page
(<media>/config/plugin.fpp-santa-tracker); nothing needs editing here.

Standard Python 3 only - no extra packages.

Command line (normally run for you by the plugin's FPP Commands):
  santa_tracker.py --loop                 keep the display running and updating
  santa_tracker.py --once [--seconds N]   show once for N seconds, then exit
  santa_tracker.py --stop                 stop any running display and clear it
  santa_tracker.py --status               print whether the display is running
  santa_tracker.py --at d7 --once         show a preview moment on the matrix
  santa_tracker.py --preview-json         render the map, print it as JSON
  santa_tracker.py --moments-json         list the preview moments as JSON

  --at accepts a moment key (now, d30, d14, d7, d3, d1, eve_takeoff, eve_noon,
  eve_6pm, eve_9pm, home_soon, home_here, landed) or an ISO time such as
  2026-12-24T22:00 (read in the plugin's time zone).
"""

import argparse
import base64
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except Exception:                       # Python < 3.9
    ZoneInfo = None

REPO = "fpp-santa-tracker"
MEDIA_DIR = os.environ.get("MEDIADIR") or "/home/fpp/media"
CONFIG_FILE = os.path.join(MEDIA_DIR, "config", "plugin." + REPO)
DATA_DIR = os.path.join(MEDIA_DIR, "plugindata", REPO)
LOG_DIR = os.environ.get("LOGDIR") or os.path.join(MEDIA_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, f"plugin-{REPO}.log")
IMAGES_DIR = os.path.join(MEDIA_DIR, "images")
FPP_HOST = "127.0.0.1"
SCRIPT_PATH = os.path.abspath(__file__)
PYTHON = sys.executable or "/usr/bin/python3"

# Santa's route ships with the plugin (built by tools/make_route.py from
# Natural Earth's public-domain list of cities); nothing is downloaded for it.
LIVE_FILE = os.path.join(DATA_DIR, "live_frame.json")   # what the matrix shows, for the page
ROUTE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "route.json")
# Public-domain Natural Earth map data (1:50m), tried in this order.
NE_SOURCES = [
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/",
    "https://cdn.jsdelivr.net/gh/nvkelso/natural-earth-vector@master/geojson/",
    "https://d2ad6b4ur7yvpq.cloudfront.net/naturalearth-3.3.0/",
]
NE_LAND = "ne_50m_land.geojson"
NE_LAKES = "ne_50m_lakes.geojson"
NE_COUNTRY_LINES = "ne_50m_admin_0_boundary_lines_land.geojson"
NE_STATE_LINES = "ne_50m_admin_1_states_provinces_lines.geojson"
# route.json is stamped for Christmas Eve 2019; times are moved to this year
# by shifting Dec 24 2019 10:00 UTC to Dec 24 10:00 UTC of this season.
ROUTE_BASE_TAKEOFF_MS = 1577181600000

# ============================ SETTINGS ===================================
# Defaults for every setting on the plugin page (all stored as text, the way
# FPP stores plugin settings).
DEFAULTS = {
    # display
    "ModelName": "",                    # blank = first Pixel Overlay Model
    "DisplayMode": "map",               # map | text | both
    "MapSeconds": "20",                 # Show Once / Both: seconds for the map
    "RefreshSeconds": "30",             # running display: how often to update
    "AutoStart": "0",                   # start the display when FPP starts
    # location
    "FollowFppLocation": "auto",        # 1 = always FPP's location and time zone, 0 = these
    "Latitude": "",                     # blank = FPP's own location setting
    "Longitude": "",
    "TimeZone": "",                     # blank = FPP's time zone
    "CityName": "",
    "State": "",
    "AddHomeStop": "1",                 # make your town one of Santa's stops
    "HomeApproachMin": "3",
    "HomeStayMin": "2",
    # map colors
    "LandColor": "#00DC46",
    "OceanColor": "#000000",
    "HomeColor": "#FFFFFF",
    "SantaColor": "#FF0000",            # Santa's sleigh / dot
    "SantaMarker": "sleigh",            # sleigh | dot
    "TrailColor": "#FFB400",
    "ShowTrail": "1",
    "MapView": "auto",                  # auto | globe
    "LocalZoom": "medium",              # wide | medium | close
    "WorldShape": "fill",               # fill | true (world map)
    "ZoomedText": "small",              # small | normal (panel text, zoomed map)
    "GlobeOceanColor": "#002D78",       # globe: ocean (space around it is black)
    "GlobeNight": "50",                 # globe: night-side brightness, percent
    "ShowBorders": "1",                 # state/country lines on the zoomed map
    "BorderColor": "#006428",
    # right-hand panel colors
    "PanelColorMode": "lines",          # lines | single | letter | word | line
    "PanelPalette": "Christmas",
    "PanelCustomColors": "#FF0000,#00C83C,#FFFFFF",
    "PanelSingleColor": "#FFFFFF",
    "HeadingColor": "#FFAA00",          # NOW IN: / FLYING TO: / HOME!
    "CityColor": "#FFFFFF",
    "RegionColor": "#787878",           # state / country
    "EtaColor": "#FFFFFF",              # ETA 3 MIN
    "DistanceColor": "#FF0000",         # 4,123 MI / CLOSE BY! / JUST LEFT
    "GiftsColor": "#00C83C",            # 6.8B GIFTS DELIVERED
    "CountdownTextColor": "#FFFFFF",    # SANTA BEGINS HIS JOURNEY IN ... DAYS
    "CountdownNumberColor": "#FF0000",  # 73
    "Greeting1Color": "#FF0000",        # HE'S HERE! / MERRY
    "Greeting2Color": "#00C83C",        # HO HO HO! / CHRISTMAS!
    # wording
    "CountdownPhrase": "begins his journey",
    "EtaMode": "home",                  # home (until he reaches my town) | next (next stop)
    "ShowDistance": "1",
    "ShowGifts": "1",
    "AfterMyTown": "route",             # route (follow his real route) | home (fly home)
    "FlyHomeWait": "30",                # minutes after he leaves your town
    # scrolling text mode
    "TextFont": "FreeSansBold",
    "TextFontSize": "24",
    "TextScrollSpeed": "40",
    "TextColor": "#FF0000",
    "TextColorMode": "Single",
    "TextPalette": "Christmas",
    # advanced
    "MapWidth": "0",                    # 0 = automatic
    "PanelRightMargin": "2",
}

PALETTES = {
    "Christmas": ["#FF0000", "#00C83C", "#FFFFFF"],
    "Red & Green": ["#FF0000", "#00C83C"],
    "Candy Cane": ["#FF0000", "#FFFFFF"],
    "Rainbow": ["#FF0000", "#FF8000", "#FFFF00", "#00FF00", "#0080FF", "#A000FF"],
    "Winter": ["#0080FF", "#FFFFFF", "#80D0FF"],
    "Gold & Silver": ["#FFAA00", "#C8C8C8"],
}

CFG = dict(DEFAULTS)
# SANTA_QUIET=1: messages go only to the plugin log (stderr is already the log)
QUIET = os.environ.get("SANTA_QUIET") == "1"


def log(msg):
    try:
        stamp = datetime.now(tz()).strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    line = f"{stamp} [santa pid {os.getpid()}] {msg}"
    if not QUIET:
        print(line, file=sys.stderr, flush=True)
    try:
        if os.path.isdir(LOG_DIR):
            new = not os.path.exists(LOG_FILE)
            with open(LOG_FILE, "a") as f:
                f.write(line + "\n")
            if new:
                own(LOG_FILE)
    except Exception:
        pass


def own(path):
    """Files made while running as root (FPP Commands) are handed to the
    media folder's owner so the settings page can still update them."""
    try:
        if os.geteuid() == 0:
            st = os.stat(MEDIA_DIR)
            os.chown(path, st.st_uid, st.st_gid)
    except Exception:
        pass


def ensure_data_dir():
    try:
        if not os.path.isdir(DATA_DIR):
            os.makedirs(DATA_DIR, exist_ok=True)
            own(DATA_DIR)
    except Exception:
        pass
    return DATA_DIR if os.path.isdir(DATA_DIR) else os.path.dirname(SCRIPT_PATH)


# ------------------------------------------------------------- settings
def upgrade_settings(cfg):
    """Settings from older versions: the 'Always the whole world' and
    'Always zoomed in' map views were removed; they zoom in when Santa is
    near now, like the default."""
    if str(cfg.get("MapView", "")).lower() in ("world", "local"):
        cfg["MapView"] = "auto"
    return cfg


def read_plugin_settings(path=CONFIG_FILE):
    """FPP plugin settings file: one `Name = "value"` per line."""
    out = {}
    try:
        with open(path) as f:
            for raw in f:
                if "=" not in raw:
                    continue
                k, v = raw.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] == '"':
                    v = v[1:-1]
                out[k.strip()] = v
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"Couldn't read settings: {e}")
    return out


def fpp_setting(name):
    """Read one of FPP's own settings (location, time zone) through its API."""
    try:
        with urllib.request.urlopen(
                f"http://{FPP_HOST}/api/settings/{urllib.parse.quote(name)}", timeout=5) as r:
            body = r.read().decode(errors="replace").strip()
        try:
            j = json.loads(body)
        except ValueError:
            return body.strip('"')
        if isinstance(j, dict):
            for key in ("value", "Value", name):
                if key in j and not isinstance(j[key], (dict, list)):
                    return str(j[key])
            return ""
        return "" if isinstance(j, list) else str(j)
    except Exception:
        return ""


FPP_LOCATION_KEYS = ("Latitude", "Longitude", "TimeZone")
FPP_LOCATION_CHECK_S = 300      # running display: how often to look for a change in FPP's location


def write_plugin_settings(values, path=CONFIG_FILE):
    """Change some keys in FPP's plugin settings file and keep the rest. Only
    an existing file is changed (in place, so it keeps its owner)."""
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return False
    left = {k: re.sub(r'["\\$`]', "", str(v)) for k, v in values.items()}
    out = []
    for ln in lines:
        k = ln.split("=", 1)[0].strip() if "=" in ln else None
        out.append(f'{k} = "{left.pop(k)}"' if k in left else ln)
    out += [f'{k} = "{v}"' for k, v in left.items()]
    with open(path, "w") as f:
        f.write("\n".join(out) + "\n")
    return True


def fpp_location():
    return {k: fpp_setting(k).strip() for k in FPP_LOCATION_KEYS}


def same_location(a, b):
    try:
        if any(abs(float(a[k]) - float(b[k])) > 1e-6 for k in ("Latitude", "Longitude")):
            return False
    except (KeyError, ValueError):
        return False
    return a.get("TimeZone", "").strip() == b.get("TimeZone", "").strip()


def follows_fpp(cfg, fpp):
    """'Follow FPP's location & time zone'. Settings saved before that box
    existed ('auto') follow FPP while they are blank or still match FPP's."""
    flag = str(cfg.get("FollowFppLocation", "auto"))
    if flag in ("0", "1"):
        return flag == "1"
    saved = {k: str(cfg.get(k, "")).strip() for k in FPP_LOCATION_KEYS}
    return not any(saved.values()) or same_location(saved, fpp)


def sync_fpp_location():
    """When following FPP, pick up a change made in FPP's settings, use it
    from the next picture and save it in the plugin's settings. Settings from
    before the follow box existed ('auto') are settled to on or off here,
    while FPP's location still matches what was saved (run on install and
    update, when the display starts, and every few minutes while it runs).
    Returns True when the location in use changed."""
    saved = read_plugin_settings()
    cfg = dict(DEFAULTS)
    cfg.update(saved)
    fpp = fpp_location()
    if not (fpp["Latitude"] and fpp["Longitude"]):
        return False
    follow = follows_fpp(cfg, fpp)
    to_save = {}
    if saved.get("FollowFppLocation") not in ("0", "1"):
        to_save["FollowFppLocation"] = "1" if follow else "0"
    changed = {}
    if follow:
        new = {k: v for k, v in fpp.items() if v}
        changed = {k: v for k, v in new.items() if CFG.get(k, "") != v}
        CFG.update(new)
        to_save.update({k: v for k, v in new.items() if saved.get(k, "") != v})
    if to_save:
        try:
            write_plugin_settings(to_save)
        except Exception as e:
            log(f"Couldn't save FPP's location in the plugin settings: {e}")
    if changed:
        log("Following FPP's location: now " + ", ".join(f"{k} {v}" for k, v in changed.items()))
    return bool(changed)


def load_settings(override_path=None):
    CFG.clear()
    CFG.update(DEFAULTS)
    CFG.update(read_plugin_settings())
    if override_path:
        try:
            with open(override_path) as f:
                extra = json.load(f)
            CFG.update({k: str(v) for k, v in extra.items() if k in DEFAULTS})
        except Exception as e:
            log(f"Couldn't read preview settings: {e}")
    upgrade_settings(CFG)
    fpp = fpp_location()
    if follows_fpp(CFG, fpp):
        CFG.update({k: v for k, v in fpp.items() if v})
    for key in FPP_LOCATION_KEYS:
        if not CFG.get(key, "").strip():
            CFG[key] = fpp[key]


def cfg_str(k):
    return str(CFG.get(k, DEFAULTS.get(k, ""))).strip()


def cfg_bool(k):
    return cfg_str(k).lower() in ("1", "true", "yes", "on")


def cfg_num(k, lo=None, hi=None):
    try:
        v = float(cfg_str(k))
    except ValueError:
        v = float(DEFAULTS.get(k) or 0)
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def hex_rgb(s, fallback=(255, 255, 255)):
    s = (s or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    try:
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return fallback


def cfg_color(k):
    return hex_rgb(cfg_str(k), hex_rgb(DEFAULTS.get(k, "#FFFFFF")))


def home_latlng():
    try:
        return float(cfg_str("Latitude")), float(cfg_str("Longitude"))
    except ValueError:
        return 0.0, 0.0


def home_name():
    return cfg_str("CityName") or "Your Town"


def tz():
    name = cfg_str("TimeZone")
    if name and ZoneInfo:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo


# ------------------------------------------------------------- route data
_route_cache = {}


def load_route():
    """Santa's stops from route.json (read once per run)."""
    if "dests" not in _route_cache:
        try:
            with open(ROUTE_FILE, encoding="utf-8") as f:
                _route_cache["dests"] = json.load(f)["destinations"]
        except Exception as e:
            raise RuntimeError(f"Can't read Santa's route ({ROUTE_FILE}): {e}")
    return _route_cache["dests"]


def season_year(now_ms):
    now = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc)
    return now.year + 1 if (now.month, now.day) > (12, 26) else now.year


def year_offset_ms(dests, now_ms):
    """Shift the route so takeoff is Dec 24 10:00 UTC of this season."""
    takeoff = dests[0]["departure"]
    base = takeoff if takeoff > 1700000000000 else ROUTE_BASE_TAKEOFF_MS
    target = datetime(season_year(now_ms), 12, 24, 10, 0, tzinfo=timezone.utc).timestamp() * 1000
    return int(target - base)


# ------------------------------------------------------------- helpers
def miles_between(lat1, lng1, lat2, lng2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))


def place(d):
    city, region = d.get("city", ""), d.get("region", "")
    return f"{city}, {region}" if region and region != city else city


def interpolate(a, b, frac):
    """The point frac of the way from a to b along the shortest path over the
    globe (a great circle). Straight lines in latitude/longitude went badly
    wrong to and from the North Pole: on the last leg, Chatham Islands to the
    Pole, Santa was drawn passing Florida."""
    p1, l1 = math.radians(a["lat"]), math.radians(a["lng"])
    p2, l2 = math.radians(b["lat"]), math.radians(b["lng"])
    v1 = (math.cos(p1) * math.cos(l1), math.cos(p1) * math.sin(l1), math.sin(p1))
    v2 = (math.cos(p2) * math.cos(l2), math.cos(p2) * math.sin(l2), math.sin(p2))
    dot = max(-1.0, min(1.0, sum(x * y for x, y in zip(v1, v2))))
    ang = math.acos(dot)
    if ang < 1e-9:
        return a["lat"], a["lng"]
    k1, k2 = math.sin((1 - frac) * ang) / math.sin(ang), math.sin(frac * ang) / math.sin(ang)
    x, y, z = (k1 * u + k2 * w for u, w in zip(v1, v2))
    lat = math.degrees(math.atan2(z, math.hypot(x, y)))
    if abs(lat) > 89.999:                    # at a pole the longitude is meaningless
        return lat, a["lng"] if frac < 0.5 else b["lng"]
    return lat, math.degrees(math.atan2(y, x))


def mins_text(ms):
    m = max(1, round(ms / 60000))
    return "1 min" if m == 1 else f"{m} min"


def hours_text(ms):
    """'6 hours 48 min' / '1 hour' / '48 min' for the scrolling text."""
    h, m = divmod(max(1, round(ms / 60000)), 60)
    if not h:
        return f"{m} min"
    out = f"{h} hour{'s' if h > 1 else ''}"
    return f"{out} {m} min" if m else out


def hours_short(ms):
    """'6H 48M' / '6H' / '48 MIN' for the panel."""
    h, m = divmod(max(1, round(ms / 60000)), 60)
    if not h:
        return f"{m} MIN"
    return f"{h}H {m}M" if m else f"{h}H"


# ------------------------------------------------------------- your town
def add_home_stop(dests):
    """Insert your town as a stop right after the nearest real stop. Later
    stops are pushed back by the extra minutes so the night still flows."""
    if not cfg_bool("AddHomeStop") or len(dests) < 4:
        return dests
    if any(d.get("id") == "home_stop" for d in dests):
        return dests
    hlat, hlng = home_latlng()
    i = min(range(1, len(dests) - 1), key=lambda k: miles_between(
        hlat, hlng, dests[k]["location"]["lat"], dests[k]["location"]["lng"]))
    prev, nxt = dests[i], dests[i + 1]
    gap = max(60000, nxt["arrival"] - prev["departure"])
    approach = int(cfg_num("HomeApproachMin", 1, 30) * 60000)
    stay = int(cfg_num("HomeStayMin", 1, 30) * 60000)
    arrival = prev["departure"] + approach
    home = {
        "id": "home_stop", "city": home_name(), "region": cfg_str("State"),
        "arrival": arrival, "departure": arrival + stay,
        "presentsDelivered": (prev.get("presentsDelivered", 0) +
                              nxt.get("presentsDelivered", 0)) // 2,
        "location": {"lat": hlat, "lng": hlng},
    }
    shift = approach + stay + gap - (nxt["arrival"] - prev["departure"])
    later = [dict(d, arrival=d["arrival"] + shift, departure=d["departure"] + shift)
             for d in dests[i + 1:]]
    return dests[:i + 1] + [home] + later


def nearest_stop(dests):
    """Closest real stop on Santa's route to your coordinates (a quick
    check that the location is right)."""
    hlat, hlng = home_latlng()
    best = None
    for d in dests[1:-1]:
        if d.get("id") == "home_stop":
            continue
        mi = miles_between(hlat, hlng, d["location"]["lat"], d["location"]["lng"])
        if best is None or mi < best[0]:
            best = (mi, place(d))
    if not best:
        return None
    return {"name": best[1], "miles": round(best[0]), "lat": hlat, "lng": hlng}


def season_stops(dests, now_ms):
    dests = add_home_stop(dests)
    off = year_offset_ms(dests, now_ms)
    return [dict(d, arrival=d["arrival"] + off, departure=d["departure"] + off)
            for d in dests]


# ------------------------------------------------------------- where is he?
def my_town_stop(stops):
    """Your town's stop, or without it the real stop nearest to you."""
    home = next((d for d in stops if d.get("id") == "home_stop"), None)
    if home or len(stops) <= 2:
        return home
    hlat, hlng = home_latlng()
    return min(stops[1:-1], key=lambda d: miles_between(
        hlat, hlng, d["location"]["lat"], d["location"]["lng"]))


def fly_home_start(stops):
    """With 'After he visits my town: Fly home', when Santa leaves his route
    and heads for the North Pole (ms), else None."""
    if cfg_str("AfterMyTown").lower() != "home":
        return None
    near = my_town_stop(stops)
    if not near:
        return None
    t0 = near["departure"] + cfg_num("FlyHomeWait", 0, 600) * 60000
    return t0 if t0 < stops[-1]["arrival"] - 60000 else None


def santa_status(dests, now_ms):
    stops = season_stops(dests, now_ms)
    landing = stops[-1]
    t0 = fly_home_start(stops)
    if t0 is not None and t0 <= now_ms < landing["arrival"]:
        # flying home: from wherever he was at t0, straight to the North Pole,
        # landing at the real landing time
        st = route_status(stops, t0)
        frac = (now_ms - t0) / (landing["arrival"] - t0)
        lat, lng = interpolate(st["loc"], landing["location"], frac)
        st.update(state="flying", loc={"lat": lat, "lng": lng}, dest=landing,
                  left_ms=int(landing["arrival"] - now_ms), returning=True)
        st.pop("home_left_ms", None)
    else:
        st = route_status(stops, now_ms)
    st["now_ms"] = now_ms
    hlat, hlng = home_latlng()
    st["miles"] = miles_between(hlat, hlng, st["loc"]["lat"], st["loc"]["lng"])
    return st


def route_status(stops, now_ms):
    """Where Santa is on his real route at now_ms."""
    takeoff, landing = stops[0], stops[-1]
    st = {"state": "unknown", "loc": takeoff["location"], "dest": None,
          "left_ms": 0, "gifts": 0, "visited": []}
    if now_ms < takeoff["departure"]:
        st.update(state="countdown", left_ms=int(takeoff["departure"] - now_ms), now_ms=now_ms)
    elif now_ms >= landing["arrival"]:
        st.update(state="home", loc=landing["location"],
                  gifts=landing.get("presentsDelivered", 0),
                  visited=[s["location"] for s in stops[1:-1]])
    else:
        for i in range(1, len(stops)):
            prev, cur = stops[i - 1], stops[i]
            if cur["arrival"] <= now_ms <= cur["departure"]:
                st.update(state="stop", loc=cur["location"], dest=cur,
                          gifts=cur.get("presentsDelivered", 0),
                          visited=[s["location"] for s in stops[1:i + 1]])
                break
            if prev["departure"] < now_ms < cur["arrival"]:
                frac = (now_ms - prev["departure"]) / (cur["arrival"] - prev["departure"])
                lat, lng = interpolate(prev["location"], cur["location"], frac)
                st.update(state="flying", loc={"lat": lat, "lng": lng}, dest=cur,
                          left_ms=int(cur["arrival"] - now_ms),
                          gifts=prev.get("presentsDelivered", 0),
                          visited=[s["location"] for s in stops[1:i]])
                break
    home = next((d for d in stops if d.get("id") == "home_stop"), None)
    if home and st["state"] in ("stop", "flying") and now_ms < home["arrival"]:
        st["home_left_ms"] = int(home["arrival"] - now_ms)
    # has he been to your town yet? (without the home stop: the real stop
    # nearest to you)
    near = my_town_stop(stops)
    st["passed_home"] = bool(near) and now_ms >= near["departure"]
    return st


def home_countdown(st):
    """Show the time until Santa reaches your town (instead of the time to
    his next stop)? Only while he hasn't reached it yet."""
    return cfg_str("EtaMode").lower() != "next" and st.get("home_left_ms") is not None


def panel_bottom(st):
    """[(text, color role)] for the bottom of the NOW IN / FLYING TO panel,
    most important first. A newline in the text forces a line break."""
    d, state = st["dest"], st["state"]
    at_home = state == "stop" and d.get("id") == "home_stop"
    out = []
    if st.get("returning"):
        out.append((f"HOME IN\n{hours_short(st['left_ms'])}", "eta"))
    elif home_countdown(st):
        out.append((f"LOCAL IN\n{hours_short(st['home_left_ms'])}", "eta"))
    elif state == "flying":
        out.append((f"ETA {max(1, round(st['left_ms'] / 60000))} MIN", "eta"))
    if at_home:
        out.append(("HE'S HERE!", "greet1"))
    elif cfg_bool("ShowDistance"):
        close = "JUST LEFT" if st.get("passed_home") else "CLOSE BY!"
        out.append((close if st["miles"] < 50 else f"{st['miles']:,.0f} MI", "distance"))
    if state == "stop" and st["gifts"] and cfg_bool("ShowGifts"):
        out.append((short_number(st["gifts"]) + " GIFTS DELIVERED", "gifts"))
    return out


# Santa always faces west, his direction over the night. The route zigzags
# between towns (nearly half its legs edge a little east), so facing each
# leg's own direction made the sleigh flip back and forth.
SANTA_FACING = -1


def panel_heading(st):
    if st.get("returning"):
        return "FLYING HOME:"
    return "NOW IN:" if st["state"] == "stop" else "FLYING TO:"


def countdown_parts(left_ms, now_ms=None):
    """Days are counted on the calendar in your time zone (on Dec 17 it's
    7 days until Christmas Eve, whatever the hour); on Christmas Eve itself
    it switches to hours, then minutes, until takeoff."""
    hours = left_ms // 3600000
    if now_ms is None:
        days = left_ms // 86400000
    else:
        zone = tz()
        today = datetime.fromtimestamp(now_ms / 1000, tz=zone).date()
        takeoff_day = datetime.fromtimestamp((now_ms + left_ms) / 1000, tz=zone).date()
        days = (takeoff_day - today).days
    if days >= 1:
        return days, "DAY" if days == 1 else "DAYS"
    if hours >= 1:
        return hours, "HOUR" if hours == 1 else "HOURS"
    return max(1, round(left_ms / 60000)), "MIN"


def santa_message(st):
    """One-line message for the scrolling-text mode."""
    s = st["state"]
    if s == "countdown":
        num, unit = countdown_parts(st["left_ms"], st.get("now_ms"))
        unit = {"DAY": "day", "DAYS": "days", "HOUR": "hour", "HOURS": "hours",
                "MIN": "min"}[unit]
        return f"Santa {cfg_str('CountdownPhrase')} in {num} {unit}!"
    if s == "home":
        return "Santa is back at the North Pole. Merry Christmas!"
    if st.get("returning"):
        parts = [f"Santa is flying home to the North Pole - back in {hours_text(st['left_ms'])}"]
        if cfg_bool("ShowDistance"):
            parts.append(f"{st['miles']:,.0f} mi from {home_name()}")
        if cfg_bool("ShowGifts") and st["gifts"]:
            parts.append(f"{st['gifts']:,} gifts delivered")
        return " - ".join(parts)
    if s == "stop" and st["dest"].get("id") == "home_stop":
        parts = [f"Santa is HERE in {place(st['dest'])}!"]
        if cfg_bool("ShowGifts") and st["gifts"]:
            parts.append(f"{st['gifts']:,} gifts delivered")
        return " - ".join(parts)
    if s == "stop":
        parts = [f"Santa is in {place(st['dest'])}"]
    elif s == "flying":
        parts = [f"Santa is flying to {place(st['dest'])}"]
        if not home_countdown(st) or st["dest"].get("id") == "home_stop":
            parts.append(f"arriving in {mins_text(st['left_ms'])}")
    else:
        return "Santa is on his way!"
    if home_countdown(st) and st["dest"].get("id") != "home_stop":
        parts.append(f"he reaches {home_name()} in {hours_text(st['home_left_ms'])}")
    if cfg_bool("ShowDistance"):
        mi = st["miles"]
        close = f"he just left {home_name()}" if st.get("passed_home") else "he's almost here!"
        parts.append(close if mi < 50 else f"{mi:,.0f} mi from {home_name()}")
    if cfg_bool("ShowGifts") and st["gifts"]:
        parts.append(f"{st['gifts']:,} gifts delivered")
    return " - ".join(parts)


# ------------------------------------------------------------- preview moments
def moments(dests, now_ms):
    """Times worth previewing, for the settings page's dropdown."""
    zone = tz()
    stops = season_stops(dests, now_ms)
    takeoff, landing = stops[0], stops[-1]
    year = season_year(now_ms)
    out = [{"key": "now", "label": "Right now", "ms": now_ms}]

    def at_local(day, hour):
        return datetime(year, 12, day, hour, 0, tzinfo=zone).timestamp() * 1000

    eve = datetime(year, 12, 24, 19, 0, tzinfo=zone)
    for n in (30, 14, 7, 3, 1):
        ms = (eve - timedelta(days=n)).timestamp() * 1000
        out.append({"key": f"d{n}", "ms": ms,
                    "label": f"{n} day{'s' if n > 1 else ''} before Christmas Eve"})
    out.append({"key": "eve_takeoff", "ms": takeoff["departure"] + 20 * 60000,
                "label": "Christmas Eve - Santa just took off"})
    for key, hour, name in (("eve_noon", 12, "noon"), ("eve_6pm", 18, "6 PM"),
                            ("eve_9pm", 21, "9 PM")):
        out.append({"key": key, "ms": at_local(24, hour), "label": f"Christmas Eve - {name}"})
    home = next((d for d in stops if d.get("id") == "home_stop"), None)
    if home:
        out.append({"key": "home_soon", "ms": home["arrival"] - 60000,
                    "label": f"1 minute before Santa reaches {home_name()}"})
        out.append({"key": "home_here", "ms": home["arrival"] + 30000,
                    "label": f"Santa is in {home_name()}"})
    t0 = fly_home_start(stops)
    if t0 is not None:
        out.append({"key": "fly_home", "ms": t0 + (landing["arrival"] - t0) / 3,
                    "label": "Christmas morning - Santa flying home"})
    out.append({"key": "landed", "ms": landing["arrival"] + 3600000,
                "label": "Christmas morning - Santa is home"})
    for m in out:
        when = datetime.fromtimestamp(m["ms"] / 1000, tz=zone)
        m["when"] = when.strftime("%a %b %d, %I:%M %p").replace(" 0", " ")
        m["ms"] = int(m["ms"])
    out.sort(key=lambda m: (m["key"] != "now", m["ms"]))
    return out


# names shown in the "Santa Tracker - Preview" FPP Command dropdown
COMMAND_MOMENTS = {
    "Right now": "now", "30 days before": "d30", "14 days before": "d14",
    "7 days before": "d7", "3 days before": "d3", "1 day before": "d1",
    "Christmas Eve - takeoff": "eve_takeoff", "Christmas Eve - noon": "eve_noon",
    "Christmas Eve - 6 PM": "eve_6pm", "Christmas Eve - 9 PM": "eve_9pm",
    "Approaching my town": "home_soon", "Santa in my town": "home_here",
    "Flying home": "fly_home", "Christmas morning": "landed",
}


def resolve_at(at, dests):
    """--at value -> epoch ms (moment key or name, or an ISO time)."""
    if not at:
        return None
    key = at.strip()
    key = COMMAND_MOMENTS.get(key, key).lower()
    key = {"home": "home_soon", "home-here": "home_here"}.get(key, key)
    for m in moments(dests, time.time() * 1000):
        if m["key"] == key:
            return m["ms"]
    if key == "fly_home":
        # Fly home is off: the same time on his real route (an hour after
        # he leaves your town)
        stops = season_stops(dests, time.time() * 1000)
        near = my_town_stop(stops)
        if near:
            return near["departure"] + 3600000
    try:
        dt = datetime.fromisoformat(at)
    except ValueError:
        raise ValueError(f"Unknown moment '{at}'. Use a moment name such as "
                         f"'7 days before' or a date-time like 2026-12-24T22:00")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz())
    return dt.timestamp() * 1000


# ------------------------------------------------------------- the map
# A fine land mask (4096 x 2048 cells, about 6 miles each, Great Lakes and
# other lakes cut out) is built once from Natural Earth data and saved. Each
# frame samples it through a Mercator projection, so shapes look like the maps
# people know: a world view, or a zoomed view centred on your town.
MASK_W, MASK_H = 4096, 2048
MASK_FILE = "landmask_v2_4096.bin.z"
BORDER_FILE = "borders_v2.json"
LOCAL_SPANS = {"wide": 90.0, "medium": 50.0, "close": 25.0}   # degrees across
WORLD_TOP_LAT = 72.0
WORLD_BOTTOM_LAT = -60.0     # Santa's route stays north of this


NE_TIMEOUT = 60              # seconds per map download (the preview uses less)
MAP_RETRY_S = 600            # after a failed map download, wait this long before trying again
MAP_RETRY_FILE = "map_retry_after.json"


def map_retry_wait(what):
    """Seconds left before a failed map download (`what`: land/borders) may be
    tried again. Kept in a file, because each preview is its own process."""
    try:
        with open(os.path.join(DATA_DIR, MAP_RETRY_FILE)) as f:
            return max(0.0, float(json.load(f).get(what, 0)) - time.time())
    except Exception:
        return 0.0


def map_retry_note(what, failed):
    """Remember a failed map download for MAP_RETRY_S, or forget it."""
    path = os.path.join(ensure_data_dir(), MAP_RETRY_FILE)
    try:
        with open(path) as f:
            notes = json.load(f)
    except Exception:
        notes = {}
    if failed:
        notes[what] = time.time() + MAP_RETRY_S
    elif what not in notes:
        return
    else:
        notes.pop(what)
    try:
        if notes:
            with open(path, "w") as f:
                json.dump(notes, f)
            own(path)
        else:
            os.remove(path)
    except Exception:
        pass


def _download_ne(name):
    last = None
    for base in NE_SOURCES:
        try:
            req = urllib.request.Request(base + name, headers={"User-Agent": "fpp-santa-tracker"})
            with urllib.request.urlopen(req, timeout=NE_TIMEOUT) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last = e
    raise RuntimeError(f"couldn't download {name}: {last}")


def _rings(gj):
    out = []
    for feat in gj.get("features", []):
        g = feat.get("geometry") or {}
        polys = ([g["coordinates"]] if g.get("type") == "Polygon"
                 else g.get("coordinates", []) if g.get("type") == "MultiPolygon" else [])
        for poly in polys:
            out.extend(poly)            # outer ring + holes (even-odd fill)
    return out


def _lines(gj):
    out = []
    for feat in gj.get("features", []):
        g = feat.get("geometry") or {}
        if g.get("type") == "LineString":
            out.append(g["coordinates"])
        elif g.get("type") == "MultiLineString":
            out.extend(g["coordinates"])
    return out


def _fill_mask(mask, rings, value):
    """Scanline-fill polygons into the equirectangular mask (even-odd)."""
    W, H = MASK_W, MASK_H
    step = 180.0 / H
    buckets = [[] for _ in range(H)]
    for ring in rings:
        n = len(ring)
        for i in range(n):
            x1, y1 = ring[i][0], ring[i][1]
            x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
            if y1 == y2:
                continue
            lo, hi = (y1, y2) if y1 < y2 else (y2, y1)
            r0 = max(0, math.ceil((90 - hi) / step - 0.5))
            r1 = min(H - 1, math.floor((90 - lo) / step - 0.5))
            k = (x2 - x1) / (y2 - y1)
            for r in range(r0, r1 + 1):
                lat = 90 - (r + 0.5) * step
                if lo <= lat < hi:
                    buckets[r].append(x1 + (lat - y1) * k)
    cw = 360.0 / W
    for r in range(H):
        xs = buckets[r]
        if not xs:
            continue
        xs.sort()
        base = r * W
        for a, b in zip(xs[0::2], xs[1::2]):
            c0 = max(0, math.ceil((a + 180) / cw - 0.5))
            c1 = min(W - 1, math.floor((b + 180) / cw - 0.5))
            if c1 >= c0:
                mask[base + c0: base + c1 + 1] = value * (c1 - c0 + 1)


_mask_cache = {}


def land_mask():
    """The land mask (bytes, 1 = land), downloaded and built once, then saved."""
    if "mask" in _mask_cache:
        return _mask_cache["mask"]
    import zlib
    path = os.path.join(ensure_data_dir(), MASK_FILE)
    mask = None
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                mask = zlib.decompress(f.read())
            if len(mask) != MASK_W * MASK_H:
                mask = None
        except Exception:
            mask = None
    if mask is None and map_retry_wait("land"):
        return bytes(MASK_W * MASK_H)          # failed a moment ago: no land until it's retried
    if mask is None:
        try:
            m = bytearray(MASK_W * MASK_H)
            _fill_mask(m, _rings(_download_ne(NE_LAND)), b"\x01")
            try:
                _fill_mask(m, _rings(_download_ne(NE_LAKES)), b"\x00")
            except Exception as e:
                log(f"Map lakes unavailable for now: {e}")
            mask = bytes(m)
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(zlib.compress(mask, 6))
            os.replace(tmp, path)
            own(path)
            log("World map downloaded and saved")
            map_retry_note("land", False)
        except Exception as e:
            log(f"Map will show without land for now (trying again in {MAP_RETRY_S // 60} min): {e}")
            map_retry_note("land", True)
            return bytes(MASK_W * MASK_H)
    _mask_cache["mask"] = mask
    return mask


def border_lines():
    """State/province and country border lines, rounded and saved once."""
    if "borders" in _mask_cache:
        return _mask_cache["borders"]
    path = os.path.join(ensure_data_dir(), BORDER_FILE)
    lines = None
    if os.path.exists(path):
        try:
            with open(path) as f:
                lines = json.load(f)
        except Exception:
            lines = None
    if lines is None and map_retry_wait("borders"):
        return []
    if lines is None:
        try:
            raw = _lines(_download_ne(NE_COUNTRY_LINES)) + _lines(_download_ne(NE_STATE_LINES))
            lines = [[[round(p[0], 3), round(p[1], 3)] for p in ln] for ln in raw]
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(lines, f, separators=(",", ":"))
            os.replace(tmp, path)
            own(path)
            map_retry_note("borders", False)
        except Exception as e:
            log(f"Map borders unavailable for now (trying again in {MAP_RETRY_S // 60} min): {e}")
            map_retry_note("borders", True)
            return []
    _mask_cache["borders"] = lines
    return lines


def _merc(lat):
    lat = max(-85.0, min(85.0, lat))
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


class MapView:
    """Mercator view of `span` degrees of longitude across `w` pixels."""

    def __init__(self, name, w, h, lon_center, span, lat_center=None, top_lat=None,
                 bottom_lat=None):
        self.name, self.w, self.h = name, w, h
        self.lonc, self.span = lon_center, span
        self.k = w / math.radians(span)              # pixels per radian (vertical)
        if top_lat is not None:
            self.ytop = _merc(top_lat)
            if bottom_lat is not None:
                # stretch (or squeeze) vertically so top..bottom fills the height
                self.k = h / (self.ytop - _merc(bottom_lat))
        else:
            self.ytop = _merc(lat_center) + (h / self.k) / 2

    def xy(self, lat, lng):
        dl = (lng - self.lonc + 540) % 360 - 180
        return (dl / self.span + 0.5) * self.w, (self.ytop - _merc(lat)) * self.k

    def contains(self, lat, lng):
        x, y = self.xy(lat, lng)
        return 0 <= x < self.w and 0 <= y < self.h

    def pixel(self, lat, lng):
        """Integer pixel, clamped to the edge if outside the view."""
        x, y = self.xy(lat, lng)
        return min(max(int(x), 0), self.w - 1), min(max(int(y), 0), self.h - 1)

    def key(self):
        return (self.name, self.w, self.h, round(self.lonc, 4), round(self.span, 4),
                round(self.ytop, 6), round(self.k, 6))


def world_view(w, h):
    """The whole world. 'fill' fits 72N..60S to the map's height, leaving out
    the far south (Antarctica, the empty Southern Ocean) so the land Santa
    visits gets the whole panel; shapes are stretched or squeezed vertically
    to fit. 'true' keeps Mercator's proportions from 72N down."""
    if cfg_str("WorldShape").lower() == "true":
        return MapView("world", w, h, 0.0, 360.0, top_lat=WORLD_TOP_LAT)
    return MapView("world", w, h, 0.0, 360.0, top_lat=WORLD_TOP_LAT,
                   bottom_lat=WORLD_BOTTOM_LAT)


def local_view(w, h):
    hlat, hlng = home_latlng()
    span = LOCAL_SPANS.get(cfg_str("LocalZoom").lower(), LOCAL_SPANS["medium"])
    return MapView("local", w, h, hlng, span, lat_center=hlat)


def pick_view(st, w, h):
    """Map view for this frame: the zoomed-in map around your town while
    Santa is inside it, otherwise the world map ('auto') or the globe."""
    mode = cfg_str("MapView").lower()
    local = local_view(w, h)
    if st["state"] in ("stop", "flying") and local.contains(st["loc"]["lat"], st["loc"]["lng"]):
        return local
    if mode == "globe":
        return globe_view(st, w, h)
    return world_view(w, h)


# ------------------------------------------------------------- the globe
# 'Globe' map view: an orthographic globe tilted to show the northern
# hemisphere, turned to follow Santa on Christmas Eve and slowly spinning
# the rest of the time, with the night side shaded from the sun's position.
GLOBE_TILT = 25.0            # latitude at the centre of the globe
GLOBE_SPIN = 20.0            # degrees per minute while Santa is at the North Pole
GLOBE_SS = 2                 # samples per pixel across (edge and coast smoothing)
GLOBE_TWILIGHT = 0.06        # soft day/night edge (sine of the sun's elevation)
GLOBE_LAT_RANGE = (-55.0, 60.0)   # how far the globe tilts to follow Santa north/south
GLOBE_RECENTER = 30.0        # turn the globe when Santa is this many degrees from its centre
GLOBE_LEAD = 20.0            # ...putting him this far behind the centre, so he flies across it


class GlobeView:
    """Orthographic globe centred on (lat_center, lon_center), as large as
    the map's height allows, centred in the map area."""

    def __init__(self, w, h, lon_center, lat_center=GLOBE_TILT):
        self.name, self.w, self.h = "globe", w, h
        # whole degrees, so the land lookup can be reused while Santa is near
        self.lonc = (round(lon_center) + 180) % 360 - 180
        self.latc = round(lat_center)
        self.r = min(w, h) / 2 - 1
        self.cx, self.cy = w / 2, h / 2
        self.p0, self.l0 = math.radians(self.latc), math.radians(self.lonc)

    def xy(self, lat, lng):
        """(x, y, on the visible side)"""
        p, dl = math.radians(lat), math.radians(lng) - self.l0
        cosc = math.sin(self.p0) * math.sin(p) + math.cos(self.p0) * math.cos(p) * math.cos(dl)
        x = math.cos(p) * math.sin(dl)
        y = math.cos(self.p0) * math.sin(p) - math.sin(self.p0) * math.cos(p) * math.cos(dl)
        return self.cx + x * self.r, self.cy - y * self.r, cosc >= 0

    def contains(self, lat, lng):
        x, y, front = self.xy(lat, lng)
        return front and 0 <= x < self.w and 0 <= y < self.h

    def pixel(self, lat, lng):
        x, y, _ = self.xy(lat, lng)
        return min(max(int(x), 0), self.w - 1), min(max(int(y), 0), self.h - 1)

    def key(self):
        return ("globe", self.w, self.h, self.lonc, self.latc)


_globe_centre = {}


def globe_view(st, w, h):
    """While Santa travels the globe holds still and he flies across its face;
    once he is GLOBE_RECENTER degrees from the centre it turns (and tilts
    north or south) to bring him back, with the centre a little ahead of him.
    At the North Pole (countdown, Christmas morning) it slowly spins."""
    if st["state"] not in ("stop", "flying"):
        _globe_centre.clear()
        lon = (st.get("now_ms", time.time() * 1000) / 60000 * GLOBE_SPIN) % 360 - 180
        return GlobeView(w, h, lon)
    lat, lng = st["loc"]["lat"], st["loc"]["lng"]
    c = _globe_centre.get("c")
    if c is None or miles_between(c[0], c[1], lat, lng) / 69.1 > GLOBE_RECENTER:
        lo, hi = GLOBE_LAT_RANGE
        c = (min(max(lat, lo), hi), lng + SANTA_FACING * GLOBE_LEAD)
        _globe_centre["c"] = c
    return GlobeView(w, h, c[1], c[0])


def globe_samples(view):
    """Per sample: (pixel index, sin lat, cos lat, longitude in radians, land)
    for every sample on the globe; cached per view (the land lookup is the
    slow part, the night shading is redone every frame)."""
    key = ("globe-samples",) + view.key()
    if key in _coverage_cache:
        return _coverage_cache[key]
    for k in [k for k in _coverage_cache if k[0] == "globe-samples"]:
        del _coverage_cache[k]                    # keep one globe in memory
    from array import array
    mask, MW, MH = land_mask(), MASK_W, MASK_H
    ss = GLOBE_SS
    idx, sinp, cosp, lam, land = array("i"), array("f"), array("f"), array("f"), bytearray()
    sp0, cp0 = math.sin(view.p0), math.cos(view.p0)
    for py in range(view.h):
        for px in range(view.w):
            for j in range(ss):
                y = (view.cy - (py + (j + 0.5) / ss)) / view.r
                for i in range(ss):
                    x = (px + (i + 0.5) / ss - view.cx) / view.r
                    r2 = x * x + y * y
                    if r2 > 1:
                        continue
                    z = math.sqrt(1 - r2)
                    sl = z * sp0 + y * cp0
                    lat = math.asin(max(-1.0, min(1.0, sl)))
                    lng = view.l0 + math.atan2(x, z * cp0 - y * sp0)
                    lat_d = math.degrees(lat)
                    lng_d = (math.degrees(lng) + 540) % 360 - 180
                    r = min(MH - 1, int((90 - lat_d) / 180 * MH))
                    c = int((lng_d + 180) / 360 * MW) % MW
                    idx.append(py * view.w + px)
                    sinp.append(sl)
                    cosp.append(math.cos(lat))
                    lam.append(lng)
                    land.append(mask[r * MW + c])
    out = (idx, sinp, cosp, lam, bytes(land))
    _coverage_cache[key] = out
    return out


def sun_position(now_ms):
    """(declination, longitude) of the point where the sun is overhead, in
    radians. Accurate to well under a degree, plenty for shading."""
    t = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc)
    n = t.timetuple().tm_yday
    dec = -23.44 * math.cos(2 * math.pi / 365 * (n + 10))
    hours = t.hour + t.minute / 60 + t.second / 3600
    return math.radians(dec), math.radians(-15 * (hours - 12))


def draw_globe(cv, view, now_ms):
    """Globe with day and night shading into the map area of the canvas."""
    idx, sinp, cosp, lam, land = globe_samples(view)
    dec, slon = sun_position(now_ms)
    sd, cd = math.sin(dec), math.cos(dec)
    landc = cfg_color("LandColor")
    ocean = cfg_color("GlobeOceanColor")
    night = cfg_num("GlobeNight", 0, 100) / 100
    n2 = GLOBE_SS * GLOBE_SS
    sums = {}
    cos, tw = math.cos, GLOBE_TWILIGHT
    for k in range(len(idx)):
        e = sinp[k] * sd + cosp[k] * cd * cos(lam[k] - slon)
        day = 1.0 if e >= tw else 0.0 if e <= -tw else (e + tw) / (2 * tw)
        bright = night + (1 - night) * day
        base = landc if land[k] else ocean
        acc = sums.get(idx[k])
        if acc is None:
            acc = sums[idx[k]] = [0.0, 0.0, 0.0]
        acc[0] += base[0] * bright
        acc[1] += base[1] * bright
        acc[2] += base[2] * bright
    w = view.w
    for i, (r, g, b) in sums.items():
        cv.set(i % w, i // w, (int(r / n2), int(g / n2), int(b / n2)))   # edge fades to space


_coverage_cache = {}


def land_coverage(view, ss=3):
    """Land coverage 0..ss*ss for every pixel of the view (cached per view)."""
    key = view.key()
    if key in _coverage_cache:
        return _coverage_cache[key]
    mask = land_mask()
    MW, MH = MASK_W, MASK_H
    out = []
    for y in range(view.h):
        rows = []
        for j in range(ss):
            ym = view.ytop - (y + (j + 0.5) / ss) / view.k
            lat = math.degrees(math.atan(math.sinh(ym)))
            r = int((90 - lat) / 180 * MH)
            rows.append(min(max(r, 0), MH - 1) * MW)
        row = []
        for x in range(view.w):
            n = 0
            for i in range(ss):
                lng = ((x + (i + 0.5) / ss) / view.w - 0.5) * view.span + view.lonc
                c = int(((lng + 180) % 360) / 360 * MW) % MW
                for base in rows:
                    n += mask[base + c]
            row.append(n)
        out.append(row)
    _coverage_cache[key] = out
    return out


def border_pixels(view):
    """Pixels on a state/country border line inside the view."""
    key = ("borders",) + view.key()
    if key in _coverage_cache:
        return _coverage_cache[key]
    px = set()
    w, h = view.w, view.h
    for ln in border_lines():
        prev = None
        for lng, lat in ln:
            x, y = view.xy(lat, lng)
            if prev is not None:
                x0, y0 = prev
                if abs(x - x0) < w / 2 and not ((x < 0 and x0 < 0) or (x >= w and x0 >= w)
                                                or (y < 0 and y0 < 0) or (y >= h and y0 >= h)):
                    steps = int(max(abs(x - x0), abs(y - y0)) * 2) + 1
                    for t in range(steps + 1):
                        xi = int(x0 + (x - x0) * t / steps)
                        yi = int(y0 + (y - y0) * t / steps)
                        if 0 <= xi < w and 0 <= yi < h:
                            px.add((xi, yi))
            prev = (x, y)
    _coverage_cache[key] = px
    return px


# ------------------------------------------------------------- panel size
_model_cache = {}


MIN_AUTO_W, MIN_AUTO_H = 16, 8     # smallest model the automatic choice will draw on


def pick_model(models):
    """Overlay model left blank: the biggest matrix-shaped model (at least
    16x8 pixels), not simply the first one, which may be a 1-pixel-tall arch
    or string. None when there is no such model."""
    best, best_px = None, 0
    for m in models or []:
        try:
            w, h = int(m.get("width") or 0), int(m.get("height") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        if m.get("Name") and w >= MIN_AUTO_W and h >= MIN_AUTO_H and w * h > best_px:
            best, best_px = m["Name"], w * h
    return best


def model_info():
    """(name, width, height) of the overlay model, asked from FPP. The name is
    blank when the setting is blank and FPP has no matrix-shaped model."""
    if "info" in _model_cache:
        return _model_cache["info"]
    name = cfg_str("ModelName")
    w, h = 192, 64
    try:
        if not name:
            with urllib.request.urlopen(f"http://{FPP_HOST}/api/overlays/models", timeout=5) as r:
                models = json.loads(r.read().decode())
            for m in models or []:
                if isinstance(m, dict) and m.get("Name") and "width" not in m:
                    try:                       # an FPP whose list leaves out the sizes
                        with urllib.request.urlopen(
                                f"http://{FPP_HOST}/api/overlays/model/{urllib.parse.quote(m['Name'])}",
                                timeout=5) as r:
                            d = json.loads(r.read().decode())
                        m["width"], m["height"] = d.get("width"), d.get("height")
                    except Exception:
                        pass
            name = pick_model(models)
            if not name:
                log("No matrix-shaped Pixel Overlay Model (at least "
                    f"{MIN_AUTO_W}x{MIN_AUTO_H} pixels) found: choose one under Display > Overlay model")
                _model_cache["info"] = ("", w, h)
                return _model_cache["info"]
        if name:
            with urllib.request.urlopen(
                    f"http://{FPP_HOST}/api/overlays/model/{urllib.parse.quote(name)}",
                    timeout=5) as r:
                m = json.loads(r.read().decode())
            w = int(m.get("width") or w)
            h = int(m.get("height") or h)
    except Exception as e:
        log(f"Couldn't read the overlay model from FPP ({e}); assuming {w}x{h}")
    _model_cache["info"] = (name or "LED Panels", w, h)
    return _model_cache["info"]


def map_width(W, H):
    mw = int(cfg_num("MapWidth", 0, 4096))
    if mw <= 0:
        mw = min(2 * H, W - 48) if W - 48 >= 32 else W
    return max(8, min(mw, W))


# ------------------------------------------------------------- pixel font
FONT5x7 = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    "0": [".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": ["#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."],
    "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": ["..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
    " ": ["....."] * 7,
    ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
    ",": [".....", ".....", ".....", ".....", ".##..", "..#..", ".#..."],
    ":": [".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."],
    "!": ["..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."],
    "?": [".###.", "#...#", "....#", "...#.", "..#..", ".....", "..#.."],
    "'": ["..#..", "..#..", ".#...", ".....", ".....", ".....", "....."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    "/": [".....", "....#", "...#.", "..#..", ".#...", "#....", "....."],
    "(": ["...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."],
    ")": [".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."],
    "&": [".##..", "#..#.", "#.#..", ".#...", "#.#.#", "#..#.", ".##.#"],
    "#": [".#.#.", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", ".#.#."],
}

# Tiny 3x5 font for the narrow panel beside the zoomed-in map (same characters
# as FONT5x7).
FONT3x5 = {
    "A": [".#.", "#.#", "###", "#.#", "#.#"], "B": ["##.", "#.#", "##.", "#.#", "##."],
    "C": [".##", "#..", "#..", "#..", ".##"], "D": ["##.", "#.#", "#.#", "#.#", "##."],
    "E": ["###", "#..", "##.", "#..", "###"], "F": ["###", "#..", "##.", "#..", "#.."],
    "G": [".##", "#..", "#.#", "#.#", ".##"], "H": ["#.#", "#.#", "###", "#.#", "#.#"],
    "I": ["###", ".#.", ".#.", ".#.", "###"], "J": ["..#", "..#", "..#", "#.#", ".#."],
    "K": ["#.#", "#.#", "##.", "#.#", "#.#"], "L": ["#..", "#..", "#..", "#..", "###"],
    "M": ["#.#", "###", "#.#", "#.#", "#.#"], "N": ["##.", "#.#", "#.#", "#.#", "#.#"],
    "O": [".#.", "#.#", "#.#", "#.#", ".#."], "P": ["##.", "#.#", "##.", "#..", "#.."],
    "Q": [".#.", "#.#", "#.#", "##.", ".##"], "R": ["##.", "#.#", "##.", "#.#", "#.#"],
    "S": [".##", "#..", ".#.", "..#", "##."], "T": ["###", ".#.", ".#.", ".#.", ".#."],
    "U": ["#.#", "#.#", "#.#", "#.#", "###"], "V": ["#.#", "#.#", "#.#", "#.#", ".#."],
    "W": ["#.#", "#.#", "#.#", "###", "#.#"], "X": ["#.#", "#.#", ".#.", "#.#", "#.#"],
    "Y": ["#.#", "#.#", ".#.", ".#.", ".#."], "Z": ["###", "..#", ".#.", "#..", "###"],
    "0": ["###", "#.#", "#.#", "#.#", "###"], "1": [".#.", "##.", ".#.", ".#.", "###"],
    "2": ["##.", "..#", ".#.", "#..", "###"], "3": ["##.", "..#", ".#.", "..#", "##."],
    "4": ["#.#", "#.#", "###", "..#", "..#"], "5": ["###", "#..", "##.", "..#", "##."],
    "6": [".##", "#..", "###", "#.#", "###"], "7": ["###", "..#", ".#.", ".#.", ".#."],
    "8": ["###", "#.#", "###", "#.#", "###"], "9": ["###", "#.#", "###", "..#", "##."],
    " ": ["..."] * 5,
    ".": ["...", "...", "...", "...", ".#."], ",": ["...", "...", "...", ".#.", "#.."],
    ":": ["...", ".#.", "...", ".#.", "..."], "!": [".#.", ".#.", ".#.", "...", ".#."],
    "?": ["##.", "..#", ".#.", "...", ".#."], "'": [".#.", ".#.", "...", "...", "..."],
    "-": ["...", "...", "###", "...", "..."], "/": ["..#", "..#", ".#.", "#..", "#.."],
    "(": ["..#", ".#.", ".#.", ".#.", "..#"], ")": ["#..", ".#.", ".#.", ".#.", "#.."],
    "&": [".#.", "#.#", ".#.", "#.#", ".##"], "#": ["#.#", "###", "#.#", "###", "#.#"],
}
SMALL_COLS = 9                       # characters per line in the small panel
SMALL_PANEL_W = SMALL_COLS * 4 - 1   # 3-pixel letters, 1-pixel gaps


def font_text(s):
    """Upper-case, strip accents (Sao Paulo), drop characters we can't draw."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().upper()
    return "".join(c if c in FONT5x7 else " " for c in s)


def wrap(s, width, hard=None):
    """Word-wrap to `width` characters; a single long word may use up to
    `hard` characters (drawn with tighter spacing) before it is split."""
    hard = max(hard or width, width)
    lines, cur = [], ""
    for word in font_text(s).split():
        if len(word) > width and word[-1] in ",;" and len(word) - 1 <= hard:
            # a word this long gets a line to itself, so its comma would end
            # the line: drop it rather than split it off ("WISCONSIN" / ", USA")
            word = word[:-1]
        while len(word) > hard:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word[:hard])
            word = word[hard:]
        if len(word) > width:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word)
            continue
        if not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= width:
            cur += " " + word
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


class Ink:
    """Colors for the right-hand panel. In 'lines' mode each kind of line
    has its own color; the other modes color every letter / word / line
    from a palette, flowing across the whole panel."""

    def __init__(self):
        self.mode = cfg_str("PanelColorMode").lower() or "lines"
        name = cfg_str("PanelPalette")
        pal = PALETTES.get(name)
        if not pal:
            pal = [c for c in cfg_str("PanelCustomColors").split(",") if c.strip()]
        self.palette = [hex_rgb(c) for c in pal] or [(255, 255, 255)]
        self.letter = self.word = self.line = 0

    def __call__(self, role):
        n = len(self.palette)
        if self.mode == "single":
            return cfg_color("PanelSingleColor")
        if self.mode == "line":
            c = self.palette[self.line % n]
            self.line += 1
            return c
        if self.mode == "letter":
            def per_letter(ch):
                if ch == " ":
                    return None
                c = self.palette[self.letter % n]
                self.letter += 1
                return c
            return per_letter
        if self.mode == "word":
            state = {"gap": True}

            def per_word(ch):
                if ch == " ":
                    state["gap"] = True
                    return None
                if state["gap"]:
                    self.word += 1
                    state["gap"] = False
                return self.palette[(self.word - 1) % n]
            return per_word
        return cfg_color({
            "heading": "HeadingColor", "city": "CityColor", "region": "RegionColor",
            "eta": "EtaColor", "distance": "DistanceColor", "gifts": "GiftsColor",
            "cd_text": "CountdownTextColor", "cd_number": "CountdownNumberColor",
            "greet1": "Greeting1Color", "greet2": "Greeting2Color",
        }.get(role, "CityColor"))


class Canvas:
    def __init__(self, w, h, bg=(0, 0, 0)):
        self.w, self.h = w, h
        self.px = [[bg] * w for _ in range(h)]

    def set(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            self.px[y][x] = c

    def text(self, x, y, s, c, scale=1, step=6, font=None):
        font = font or FONT5x7
        for ch in font_text(s):
            col = c(ch) if callable(c) else c
            if col is not None:
                for gy, row in enumerate(font[ch]):
                    for gx, bit in enumerate(row):
                        if bit == "#":
                            for dy in range(scale):
                                for dx in range(scale):
                                    self.set(x + gx * scale + dx, y + gy * scale + dy, col)
            x += step * scale

    def fit_text(self, x, y, s, c, width):
        n = len(font_text(s))
        self.text(x, y, s, c, step=6 if n * 6 - 1 <= width else 5)

    def text_center(self, x0, width, y, s, c, scale=1):
        n = len(font_text(s))
        step = 6 if n * 6 * scale - scale <= width or scale > 1 else 5
        tw = n * step * scale - scale
        self.text(x0 + max(0, (width - tw) // 2), y, s, c, scale, step)

    def png(self):
        import struct
        import zlib
        raw = b"".join(b"\x00" + bytes(v for p in row for v in p) for row in self.px)

        def chunk(t, d):
            return (struct.pack(">I", len(d)) + t + d +
                    struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))
        return (b"\x89PNG\r\n\x1a\n" +
                chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0)) +
                chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def short_number(n):
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            v = n / div
            return f"{v:.1f}{suf}" if v < 100 else f"{v:.0f}{suf}"
    return str(int(n))


# Santa's sleigh and a reindeer, facing left (west, the way Santa travels).
# S/R use the Santa color setting; the rest are fixed colors.
SLEIGH = [
    "a.a..............",
    ".aa.........RRw..",
    "nbb........RR....",
    ".bbbbbb...WWS....",
    ".b.b.b.b-SSSSSSg.",
    "b.....b..gSSSSSg.",
    ".........gggggggg",
]
SLEIGH_ANCHOR = (12, 4)          # the sleigh sits on Santa's position
SLEIGH_COLORS = {"a": (210, 170, 100), "b": (185, 110, 50), "n": (255, 30, 30),
                 "w": (255, 255, 255), "W": (255, 220, 190), "g": (255, 190, 0),
                 "-": (255, 190, 0)}


def draw_sleigh(cv, sx, sy, facing, mw, H):
    santa = cfg_color("SantaColor")
    hat = tuple(min(255, int(v * 1.1)) for v in santa)
    rows = SLEIGH if facing < 0 else [r[::-1] for r in SLEIGH]
    w, h = len(rows[0]), len(rows)
    ax = SLEIGH_ANCHOR[0] if facing < 0 else w - 1 - SLEIGH_ANCHOR[0]
    x0, y0 = sx - ax, sy - SLEIGH_ANCHOR[1]
    x0 = min(max(x0, 0), max(0, mw - w))         # keep the whole sleigh on the map
    y0 = min(max(y0, 0), max(0, H - h))
    on = set()
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch != ".":
                on.add((x0 + i, y0 + j))
    # thin dark outline so it stands out over land
    for (x, y) in on:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                p = (x + dx, y + dy)
                if p not in on and 0 <= p[0] < mw:
                    cv.set(p[0], p[1], (0, 0, 0))
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch == ".":
                continue
            col = santa if ch == "S" else hat if ch == "R" else SLEIGH_COLORS.get(ch, santa)
            if 0 <= x0 + i < mw:
                cv.set(x0 + i, y0 + j, col)


def draw_frame(st, W, H):
    """Map on the left, info panel on the right."""
    mw = map_width(W, H)
    cv = Canvas(W, H)
    view = pick_view(st, mw, H)
    small = False
    if (view.name == "local" and st["state"] in ("stop", "flying")
            and cfg_str("ZoomedText").lower() != "normal" and cfg_num("MapWidth", 0, 4096) <= 0):
        # zoomed in: tiny text in a narrower panel, so the map gets wider
        smw = W - 2 - SMALL_PANEL_W - int(cfg_num("PanelRightMargin", 0, 40))
        if smw > mw:
            mw, small = smw, True
            view = local_view(mw, H)
    ocean = cfg_color("OceanColor")
    landc = cfg_color("LandColor")
    ss2 = 9
    if view.name == "globe":
        draw_globe(cv, view, st.get("now_ms", time.time() * 1000))
    else:
        cov = land_coverage(view)
        for y in range(H):
            row = cov[y]
            for x in range(mw):
                c = row[x]
                if c:
                    k = 0.55 + 0.45 * c / ss2          # coastline pixels a bit dimmer
                    cv.set(x, y, tuple(int(o + (l - o) * k) for o, l in zip(ocean, landc)))
                elif ocean != (0, 0, 0):
                    cv.set(x, y, ocean)
    if view.name == "local" and cfg_bool("ShowBorders"):
        border = cfg_color("BorderColor")
        for x, y in border_pixels(view):
            if cov[y][x]:                            # only where there's land
                cv.set(x, y, border)
    if cfg_bool("ShowTrail"):
        trail = cfg_color("TrailColor")
        for loc in st["visited"]:
            if view.contains(loc["lat"], loc["lng"]):
                cv.set(*view.pixel(loc["lat"], loc["lng"]), trail)
    hlat, hlng = home_latlng()
    if view.contains(hlat, hlng):
        hx, hy = view.pixel(hlat, hlng)
        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            cv.set(hx + dx, hy + dy, cfg_color("HomeColor"))
    santa = cfg_color("SantaColor")
    sx, sy = view.pixel(st["loc"]["lat"], st["loc"]["lng"])
    if view.name == "globe" and not view.contains(st["loc"]["lat"], st["loc"]["lng"]):
        pass                                     # on the far side of the globe
    elif cfg_str("SantaMarker").lower() == "dot" or mw < 40 or H < 16:
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-2, 0), (2, 0), (0, -2), (0, 2)):
            if 0 <= sx + dx < mw:
                cv.set(sx + dx, sy + dy, santa)
        cv.set(sx, sy, tuple(min(255, v + 120) for v in santa))   # bright center
    else:
        draw_sleigh(cv, sx, sy, SANTA_FACING, mw, H)

    px0 = mw + 2
    pw = W - px0 - int(cfg_num("PanelRightMargin", 0, 40))
    if pw < (SMALL_PANEL_W if small else 30):
        return cv
    ink = Ink()
    cols = max(1, (pw + 1) // 6)
    hard = max(cols, (pw + 1) // 5)

    state = st["state"]
    if state == "countdown":
        num, unit = countdown_parts(st["left_ms"], st.get("now_ms"))
        phrase = f"Santa {cfg_str('CountdownPhrase')} in"
        layouts = [(cols, 9, 3, False), (cols, 9, 2, False),
                   (hard, 8, 3, False), (hard, 8, 2, False),
                   (hard, 8, 2, True), (hard, 8, 1, True)]
        for width, step, scale, inline in layouts:
            head = wrap(phrase, width, hard)
            if inline:
                body_h = 7 * scale
                body_w = len(f"{num} {unit}") * 6 * scale - scale
            else:
                body_h = 7 * scale + 2 + 7
                body_w = len(str(num)) * 6 * scale - scale
            top = 1 if step == 9 else 0
            if top + len(head) * step + 1 + body_h <= H and body_w <= pw:
                break
        y = top
        for ln in head:
            cv.text_center(px0, pw, y, ln, ink("cd_text"))
            y += step
        y += 1
        if inline:
            cv.text_center(px0, pw, y, f"{num} {unit}", ink("cd_number"), scale)
            y += 7 * scale + 2
        else:
            cv.text_center(px0, pw, y, str(num), ink("cd_number"), scale)
            y += 7 * scale + 2
            cv.text_center(px0, pw, y, unit, ink("cd_text"))
            y += 9
        if y + 7 <= H:
            cv.text_center(px0, pw, y, "HO HO HO!", ink("greet2"))
    elif state == "home":
        cv.text_center(px0, pw, 2, "SANTA IS", ink("cd_text"))
        cv.text_center(px0, pw, 11, "HOME!", ink("heading"))
        cv.text_center(px0, pw, 24, "MERRY", ink("greet1"))
        cv.text_center(px0, pw, 33, "CHRISTMAS!", ink("greet2"))
        if st["gifts"] and cfg_bool("ShowGifts") and H >= 63:
            cv.text_center(px0, pw, 47, short_number(st["gifts"]) + " GIFTS", ink("gifts"))
            cv.text_center(px0, pw, 56, "DELIVERED", ink("gifts"))
    elif state in ("stop", "flying") and small:
        draw_small_panel(cv, st, px0, pw, H, ink)
    elif state in ("stop", "flying"):
        d = st["dest"]
        y = 1
        cv.fit_text(px0, y, panel_heading(st), ink("heading"), pw)
        y += 10
        city = wrap(d.get("city", ""), cols, hard)
        region = (wrap(d.get("region", ""), cols, hard)
                  if d.get("region") and d.get("region") != d.get("city") else [])
        for ln in city[:2]:
            cv.fit_text(px0, y, ln, ink("city"), pw)
            y += 9
        room = max(0, 3 - min(len(city), 2))
        if len(region) > room and "," in d.get("region", ""):
            region = wrap(d["region"].rsplit(",", 1)[1], cols, hard)   # "..., Japan"
        for ln in region[:room]:
            cv.fit_text(px0, y, ln, ink("region"), pw)
            y += 9
        rows = []
        for txt, role in panel_bottom(st):   # whole items only, while they fit
            lines = [(ln, role) for part in txt.split("\n") for ln in wrap(part, hard)]
            if y + 2 + 9 * (len(rows) + len(lines)) - 2 > H:
                break
            rows += lines
        yb = H - 9 * len(rows)
        for txt, role in rows:
            cv.fit_text(px0, yb, txt, ink(role), pw)
            yb += 9
    else:
        cv.text_center(px0, pw, H // 2 - 4, "SANTA", ink("city"))
    return cv


def draw_small_panel(cv, st, x, pw, H, ink):
    """'NOW IN' / 'FLYING TO' panel in the tiny 3x5 font (beside the zoomed-in
    map). Same lines as the normal panel, wrapped to SMALL_COLS characters."""
    cols = max(1, (pw + 1) // 4)

    def line(y, s, role):
        cv.text(x, y, s, ink(role), step=4, font=FONT3x5)

    d = st["dest"]
    state = st["state"]
    y = 1
    for ln in wrap(panel_heading(st), cols):
        line(y, ln, "heading")
        y += 7
    y += 3
    city = wrap(d.get("city", ""), cols)[:3]
    for ln in city:
        line(y, ln, "city")
        y += 7
    region = d.get("region", "")
    if region and region != d.get("city"):
        lines = wrap(region, cols)
        if len(lines) > 2 and "," in region:
            lines = wrap(region.rsplit(",", 1)[1], cols)   # "..., Japan"
        for ln in lines[:2]:
            line(y, ln, "region")
            y += 7
    rows = []
    for txt, role in panel_bottom(st):                 # whole items only, while they fit
        lines = [(ln, role) for part in txt.split("\n") for ln in wrap(part, cols)]
        if y + 3 + 7 * (len(rows) + len(lines)) - 2 > H:
            break
        rows += lines
    yb = H - 7 * len(rows)
    for ln, role in rows:
        line(yb, ln, role)
        yb += 7


def render(st):
    _name, W, H = model_info()
    return draw_frame(st, W, H)


# ------------------------------------------------------------- FPP output
def fpp_command(command, args):
    body = json.dumps({"command": command, "multisyncCommand": False,
                       "multisyncHosts": "", "args": args}).encode()
    req = urllib.request.Request(f"http://{FPP_HOST}/api/command", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace").strip()[:300]
        raise RuntimeError(f"{e} - FPP said: {detail or '(no details)'}")


# The plugin switches its overlay model on to draw. The state the model was in
# before (often off, so sequences show through) is saved the first time and put
# back when the display stops, so the plugin leaves FPP as it found it.
MODEL_STATE_FILE = "model_state.json"
_model_saved = False


def _model_state_path():
    return os.path.join(ensure_data_dir(), MODEL_STATE_FILE)


def remember_model_state(name):
    global _model_saved
    if _model_saved:
        return
    path = _model_state_path()
    if os.path.exists(path):            # an earlier run saved it; keep that
        _model_saved = True
        return
    try:
        with urllib.request.urlopen(
                f"http://{FPP_HOST}/api/overlays/model/{urllib.parse.quote(name)}",
                timeout=5) as r:
            state = int(json.loads(r.read().decode()).get("isActive", 0))
        with open(path, "w") as f:
            json.dump({"model": name, "state": state}, f)
        own(path)
        _model_saved = True
    except Exception as e:
        log(f"Couldn't read the state of model '{name}': {e}")


def restore_model_state():
    """Put the model back the way it was before the plugin first drew on it."""
    path = os.path.join(DATA_DIR, MODEL_STATE_FILE)
    try:
        with open(path) as f:
            saved = json.load(f)
    except Exception:
        return
    name, state = saved.get("model"), int(saved.get("state", 0))
    try:
        url = f"http://{FPP_HOST}/api/overlays/model/{urllib.parse.quote(name)}/state"
        req = urllib.request.Request(url, data=json.dumps({"State": state}).encode(),
                                     headers={"Content-Type": "application/json"}, method="PUT")
        urllib.request.urlopen(req, timeout=10).read()
        os.remove(path)
    except Exception as e:
        log(f"Couldn't put model '{name}' back to state {state}: {e}")


def enable_model():
    name = model_info()[0]
    if not name:
        return
    remember_model_state(name)
    try:
        url = f"http://{FPP_HOST}/api/overlays/model/{urllib.parse.quote(name)}/state"
        req = urllib.request.Request(url, data=json.dumps({"State": 1}).encode(),
                                     headers={"Content-Type": "application/json"}, method="PUT")
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:
        log(f"Couldn't switch on model '{name}': {e}")


def clear_matrix():
    if not model_info()[0]:
        return
    try:
        fpp_command("Overlay Model Clear", [model_info()[0]])
    except Exception:
        pass


_frame_gen = 0
_shown_image = None         # file name of the picture last sent to the matrix


def write_live(st, image):
    """Note what the matrix is showing (the picture's file name, or None for
    scrolling text), so an open settings page can follow it live."""
    try:
        ensure_data_dir()
        when = datetime.fromtimestamp(st["now_ms"] / 1000, tz=tz())
        name, W, H = model_info()
        tmp = LIVE_FILE + f".{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "image": image, "text": santa_message(st),
                       "when": when.strftime("%a %b %d %Y, %I:%M %p").replace(" 0", " "),
                       "model": name, "width": W, "height": H}, f)
        os.chmod(tmp, 0o644)
        own(tmp)
        os.replace(tmp, LIVE_FILE)
    except Exception:
        pass


def remove_live():
    """Forget the live note if this copy wrote it."""
    try:
        with open(LIVE_FILE, encoding="utf-8") as f:
            if json.load(f).get("pid") == os.getpid():
                os.remove(LIVE_FILE)
    except Exception:
        pass


def show_image(cv, duration, st=None):
    """Put a frame on the model. duration 0 = leave it up until replaced."""
    global _frame_gen, _shown_image
    _frame_gen += 1
    name = f"santa_map_{os.getpid()}_{_frame_gen}.png"
    path = os.path.join(IMAGES_DIR, name)
    with open(path, "wb") as f:
        f.write(cv.png())
    own(path)
    enable_model()
    fpp_command("Overlay Model Effect", [
        model_info()[0], "Enabled", "Image", "None", "Center", "0",
        str(int(duration)), name])
    _shown_image = name
    if st is not None:
        write_live(st, name)
    try:
        for fn in os.listdir(IMAGES_DIR):
            if fn.startswith("santa_map_") and fn.endswith(".png") and fn != name:
                full = os.path.join(IMAGES_DIR, fn)
                if time.time() - os.path.getmtime(full) > 5:
                    os.remove(full)
    except Exception:
        pass


_font_cache = {}


def pick_font():
    want = cfg_str("TextFont")
    if want in _font_cache:
        return _font_cache[want]
    fonts = []
    try:
        with urllib.request.urlopen(f"http://{FPP_HOST}/api/overlays/fonts", timeout=10) as r:
            fonts = json.loads(r.read().decode())
    except Exception as e:
        log(f"Couldn't list fonts ({e})")
    fonts = [str(f) for f in (fonts.keys() if isinstance(fonts, dict) else fonts)]
    if want and (not fonts or want in fonts):
        pick = want
    elif fonts:
        pick = ([f for f in fonts if "sans" in f.lower()] or fonts)[0]
        log(f"Font '{want}' not found on FPP; using '{pick}'")
    else:
        pick = want or "FreeSans"
    _font_cache[want] = pick
    return pick


def scroll_seconds(text):
    _n, W, _h = model_info()
    char_px = cfg_num("TextFontSize", 4, 100) * 0.65
    return math.ceil((len(text) * char_px + W) / max(cfg_num("TextScrollSpeed", 1, 200), 1)) + 1


_effects_cache = {}


def text_color_effects():
    """True when FPP's Text overlay effect takes a color effect and palette
    (FPP 10.2 and newer). Older versions ignore them and use Text color."""
    if "text" not in _effects_cache:
        try:
            with urllib.request.urlopen(f"http://{FPP_HOST}/api/overlays/effects/Text",
                                        timeout=5) as r:
                _effects_cache["text"] = '"ColorMode"' in r.read().decode(errors="replace")
        except Exception:
            return True                    # can't tell: send them, FPP ignores what it doesn't know
        if not _effects_cache["text"] and (cfg_str("TextColorMode") or "Single") != "Single":
            log("This FPP's Text effect has no color effects (FPP 10.2 or newer needed): "
                "the scrolling text uses Text color")
    return _effects_cache["text"]


def show_text(text, duration):
    args = [model_info()[0], "Enabled", "Text",
            cfg_str("TextColor") or "#FF0000", pick_font(),
            str(int(cfg_num("TextFontSize", 4, 100))), "true",
            "Right to Left", str(int(cfg_num("TextScrollSpeed", 1, 200))),
            str(int(duration)), text]
    mode = cfg_str("TextColorMode") or "Single"
    if mode != "Single" and text_color_effects():
        args += [mode, cfg_str("TextPalette") or "Christmas", "2", "#0000FF",
                 "#00FF00", "#FFFF00", "#FF00FF", "0"]
    enable_model()
    fpp_command("Overlay Model Effect", args)


def wait_for_fpp(limit=90):
    """Wait until fppd answers (it may still be starting). Checks every
    3 seconds for at most `limit` seconds."""
    end = time.time() + limit
    while True:
        try:
            with urllib.request.urlopen(f"http://{FPP_HOST}/api/overlays/models", timeout=5) as r:
                r.read()
            return True
        except Exception:
            if time.time() >= end:
                log("FPP isn't answering yet; carrying on anyway")
                return False
            time.sleep(3)


# ------------------------------------------------------------- single copy
def proc_argv(pid):
    """A process's command line from /proc, or None when it can't be read."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [x.decode(errors="replace") for x in f.read().split(b"\0") if x]
    except Exception:
        return None


def is_this_script(pid, argv):
    """True when argv (process pid's command line) runs this very file, not
    just a file with the same name."""
    if not argv or len(argv) < 2 or not os.path.basename(argv[0]).startswith("python"):
        return False
    path = argv[1]
    if not os.path.isabs(path):
        try:
            path = os.path.join(os.readlink(f"/proc/{pid}/cwd"), path)
        except OSError:
            return False
    return os.path.realpath(path) == os.path.realpath(SCRIPT_PATH)


def running_copies():
    """[(pid, argv)] of other copies of this script that drive the matrix."""
    me = os.getpid()
    found = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == me:
            continue
        argv = proc_argv(pid)
        if is_this_script(pid, argv) and any(a in argv for a in ("--loop", "--once")):
            found.append((int(pid), argv))
    seen = {p for p, _ in found}
    for n in run_notes():           # copies this process can't see in /proc
        if n["pid"] in seen or not n.get("argv"):
            continue
        if proc_argv(n["pid"]) is not None:
            continue                # visible, and not this script: a stale note, the pid reused
        found.append((n["pid"], n["argv"]))
    return found


RESUME_AT = re.compile(r"[A-Za-z0-9 _:.+\-]{1,40}$")


def resume_argv(argv):
    """The command that puts the running display back after a Show Once,
    rebuilt from the replaced copy's allowed options (--mode, --at), never run
    as found."""
    out = [PYTHON, SCRIPT_PATH, "--loop"]
    opts = list(argv or [])
    for opt, ok in (("--mode", lambda v: v in ("map", "text", "both")),
                    ("--at", lambda v: bool(RESUME_AT.match(v)))):
        if opt in opts[:-1]:
            v = opts[opts.index(opt) + 1]
            if ok(v):
                out += [opt, v]
    return out


def _running(pid):
    """True while pid is a live process (a finished one waiting to be reaped,
    a zombie, doesn't count)."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except Exception:
        return False


def wait_gone(pids, timeout=5):
    end = time.time() + timeout
    while time.time() < end and any(_running(p) for p in pids):
        time.sleep(0.1)
    for p in pids:
        if _running(p):
            try:
                os.kill(p, signal.SIGKILL)
            except Exception:
                pass


def stop_all(clear=True):
    copies = running_copies()
    for pid, _argv in copies:
        try:
            os.kill(pid, signal.SIGUSR1)       # quiet exit
        except Exception as e:
            log(f"Couldn't stop PID {pid}: {e}")
    wait_gone([p for p, _ in copies])
    if clear:
        clear_matrix()
        restore_model_state()
    return len(copies)


# Each copy driving the matrix leaves a small note (run_<pid>.json) and
# touches it every few seconds while it runs. The settings page reads these
# for its status: it runs under the web server, which on some systems can't
# see fppd's processes at all (not in /proc, not even with kill), so a note
# that is still being touched is the only sign it can trust.
HEARTBEAT = 10           # seconds between touches
HEARTBEAT_STALE = 35     # older than this: that copy has gone
_note_done = None        # set when this copy removes its note on the way out


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True                 # exists, owned by another user
    except Exception:
        return False


def run_notes(tidy=False):
    """[{pid, mode, resuming, ...}] for copies whose note is still fresh.
    tidy=True (only from a copy that drives the matrix) also deletes notes of
    copies that are gone."""
    out = []
    try:
        names = os.listdir(DATA_DIR)
    except Exception:
        return out
    now = time.time()
    for fn in names:
        if not (fn.startswith("run_") and fn.endswith(".json")):
            continue
        pid = fn[4:-5]
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        path = os.path.join(DATA_DIR, fn)
        try:
            fresh = now - os.path.getmtime(path) < HEARTBEAT_STALE
        except Exception:
            continue
        if not fresh:
            if tidy and not _alive(int(pid)):
                try:
                    os.remove(path)
                except Exception:
                    pass
            continue
        try:
            with open(path) as f:
                n = json.load(f)
            n["pid"] = int(pid)
            out.append(n)
        except Exception:
            continue
    return out


def write_run_note(mode, resuming):
    path = os.path.join(ensure_data_dir(), f"run_{os.getpid()}.json")
    try:
        run_notes(tidy=True)        # tidies notes left by killed copies
        with open(path, "w") as f:
            json.dump({"mode": mode, "resuming": resuming, "started": int(time.time()),
                       "argv": [PYTHON, SCRIPT_PATH] + sys.argv[1:]}, f)
        os.chmod(path, 0o644)
    except Exception as e:
        log(f"Couldn't write the status note: {e}")
        return None

    global _note_done
    import threading
    _note_done = threading.Event()

    def beat():
        while not _note_done.wait(HEARTBEAT):
            try:
                os.utime(path)
            except FileNotFoundError:
                if _note_done.is_set():
                    break
                try:                # put it back if something removed it
                    with open(path, "w") as f:
                        json.dump({"mode": mode, "resuming": resuming,
                                   "argv": [PYTHON, SCRIPT_PATH] + sys.argv[1:]}, f)
                except Exception:
                    pass
            except Exception:
                pass
    threading.Thread(target=beat, daemon=True).start()
    return path


def relaunch(argv):
    try:
        env = dict(os.environ, SANTA_QUIET="1")
        with open(LOG_FILE, "a") as logf:
            child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=logf, env=env, start_new_session=True, close_fds=True)
        # Leave the status note the new copy will take over, so the settings
        # page keeps showing Running while it starts up instead of Stopped
        try:
            path = os.path.join(ensure_data_dir(), f"run_{child.pid}.json")
            with open(path, "w") as f:
                json.dump({"mode": "loop", "resuming": False, "started": int(time.time()),
                           "argv": argv}, f)
            os.chmod(path, 0o644)
        except Exception:
            pass
        log("Resumed the running display")
    except Exception as e:
        log(f"Couldn't resume the running display: {e}")


# ------------------------------------------------------------- main
def main():
    global QUIET
    ap = argparse.ArgumentParser(description="Santa Tracker for FPP")
    ap.add_argument("--loop", action="store_true", help="keep the display running")
    ap.add_argument("--once", action="store_true", help="show once, then exit")
    ap.add_argument("--stop", action="store_true", help="stop the display and clear it")
    ap.add_argument("--status", action="store_true", help="print JSON status")
    ap.add_argument("--mode", choices=["map", "text", "both"], help="override DisplayMode")
    ap.add_argument("--seconds", type=float, help="how long --once shows the map")
    ap.add_argument("--at", help="moment key or ISO time to simulate")
    ap.add_argument("--settings", help="JSON file of settings to use (preview)")
    ap.add_argument("--preview", metavar="FILE.png", help="save a picture and exit")
    ap.add_argument("--preview-json", action="store_true", help="print a picture as JSON")
    ap.add_argument("--moments-json", action="store_true", help="print preview moments")
    ap.add_argument("--dry-run", action="store_true", help="print the text message only")
    ap.add_argument("--settings-json", action="store_true",
                    help="print the saved settings (with defaults) as JSON")
    ap.add_argument("--sync-location", action="store_true",
                    help="when following FPP's location, save a change made in FPP (install/update)")
    a = ap.parse_args()

    if a.preview_json or a.moments_json or a.status or a.settings_json or a.sync_location:
        QUIET = True
    if a.sync_location:
        load_settings()
        changed = sync_fpp_location()
        print(json.dumps({"ok": True, "changed": changed}))
        return 0
    if a.loop or a.once:
        os.closerange(3, 256)      # don't hold on to fppd's sockets
    if a.status:
        notes = run_notes()
        loop = [n for n in notes if n.get("mode") == "loop"]
        once = [n for n in notes if n.get("mode") == "once"]
        # a Show Once / Preview that interrupted the running display hands the
        # matrix back to it afterwards, so the display still counts as running
        resuming = any(n.get("resuming") for n in once)
        sim = ""
        for n in loop:
            argv = n.get("argv") or []
            if "--at" in argv[:-1]:
                sim = argv[argv.index("--at") + 1]       # a test run of the live display
        print(json.dumps({"ok": True, "running": bool(loop) or resuming,
                          "showing": bool(once), "simulated": sim,
                          "pids": [n["pid"] for n in notes]}))
        return 0
    load_settings(a.settings)

    if a.settings_json:
        saved = upgrade_settings(read_plugin_settings())
        print(json.dumps({"ok": True, "defaults": DEFAULTS,
                          "settings": {k: saved.get(k, v) for k, v in DEFAULTS.items()},
                          "palettes": PALETTES,
                          "commandMoments": COMMAND_MOMENTS}))
        return 0
    if a.stop:
        n = stop_all()
        log(f"Stopped ({n} running)" if n else "Stopped (nothing was running)")
        return 0

    try:
        dests = load_route()
    except Exception as e:
        if a.preview_json or a.moments_json:
            print(json.dumps({"ok": False, "error": str(e)}))
            return 1
        log(str(e))
        return 1

    if a.moments_json:
        print(json.dumps({"ok": True, "moments": moments(dests, time.time() * 1000)}))
        return 0

    try:
        fake_start = resolve_at(a.at, dests)
    except ValueError as e:
        if a.preview_json:
            print(json.dumps({"ok": False, "error": str(e)}))
        else:
            log(str(e))
        return 2
    real_start = time.time() * 1000

    def now_ms():
        return time.time() * 1000 if fake_start is None else \
            fake_start + (time.time() * 1000 - real_start)

    if a.preview_json or a.preview or a.dry_run:
        global NE_TIMEOUT
        NE_TIMEOUT = 10                       # don't keep the settings page waiting
        st = santa_status(dests, now_ms())
        text = santa_message(st)
        if a.dry_run:
            print(text)
            return 0
        cv = render(st)
        if a.preview:
            with open(a.preview, "wb") as f:
                f.write(cv.png())
            log(f"Picture saved to {a.preview}")
            return 0
        name, W, H = model_info()
        print(json.dumps({
            "ok": True, "png": base64.b64encode(cv.png()).decode(), "width": W,
            "height": H, "model": name, "text": text, "state": st["state"],
            "when": datetime.fromtimestamp(now_ms() / 1000, tz=tz())
                    .strftime("%a %b %d %Y, %I:%M %p").replace(" 0", " "),
            "moments": moments(dests, time.time() * 1000),
            "nearest": nearest_stop(dests)}))
        return 0

    if not (a.loop or a.once):
        ap.print_help()
        return 0

    # ---- drive the matrix ----
    wait_for_fpp()
    if not model_info()[0]:
        # checked before replacing a running copy or leaving a status note
        log("Not starting: no overlay model to draw on")
        return 1
    resume = None
    copies = running_copies()
    if a.once and any("--once" in argv for _p, argv in copies) and \
            not any("--loop" in argv for _p, argv in copies):
        log("Another Show Once is still on the matrix; letting it finish")
        return 0
    for pid, argv in copies:
        if a.once and "--loop" in argv:
            resume = argv                         # put the running display back after
        try:
            os.kill(pid, signal.SIGUSR1)
        except Exception as e:
            log(f"Couldn't replace PID {pid}: {e}")
    wait_gone([p for p, _ in copies])
    note = write_run_note("loop" if a.loop else "once", bool(resume))

    replaced = False

    def on_term(*_):
        nonlocal resume
        resume = None                             # a Stop means stop everything
        log("Stopping - clearing the matrix")
        clear_matrix()
        restore_model_state()
        sys.exit(0)

    def on_replaced(*_):
        nonlocal resume, replaced
        resume = None
        replaced = True                           # whoever replaced us has the model
        sys.exit(0)
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    signal.signal(signal.SIGUSR1, on_replaced)

    mode = a.mode or cfg_str("DisplayMode").lower() or "map"
    if mode not in ("map", "text", "both"):
        mode = "map"
    map_secs = a.seconds if a.seconds else cfg_num("MapSeconds", 3, 3600)
    refresh = cfg_num("RefreshSeconds", 5, 3600)
    name, W, H = model_info()
    log(f"Started ({'running display' if a.loop else 'show once'}, {mode}, "
        f"model '{name}' {W}x{H}"
        + (f", simulating {a.at}" if a.at else "") + ")")

    last_png, last_sent = None, 0.0
    location_checked = 0.0          # check at once, then every FPP_LOCATION_CHECK_S
    try:
        while True:
            if a.loop and time.time() - location_checked >= FPP_LOCATION_CHECK_S:
                location_checked = time.time()
                try:
                    sync_fpp_location()
                except Exception as e:
                    log(f"Couldn't check FPP's location: {e}")
            try:
                dests = load_route()
                st = santa_status(dests, now_ms())
            except Exception as e:
                log(f"Error: {e}")
                time.sleep(30)
                continue

            if mode in ("map", "both"):
                try:
                    cv = render(st)
                    png = cv.png()
                    if a.once or mode == "both":
                        # map for map_secs, redrawn every `refresh` seconds so
                        # Santa and the countdown keep moving (Show Once,
                        # Preview, and the map part of "map then text")
                        end = time.time() + map_secs
                        shown = None
                        while True:
                            if png != shown:
                                # handing back to the running display: keep the
                                # last picture up until it draws its own, not dark
                                show_image(cv, 0 if resume else max(0.0, end - time.time()) + 3, st)
                                shown = png
                            left = end - time.time()
                            if left <= 0.5:
                                break
                            time.sleep(min(refresh, left))
                            if end - time.time() <= 0.5:
                                break
                            st = santa_status(load_route(), now_ms())
                            cv = render(st)
                            png = cv.png()
                    else:
                        # only reload the picture when it changes (reloading
                        # makes FPP blank the panel for a moment)
                        if png != last_png or time.time() - last_sent > 600:
                            show_image(cv, 0, st)
                            last_png, last_sent = png, time.time()
                        else:
                            write_live(st, _shown_image)    # keep the time current
                        time.sleep(refresh)
                except Exception as e:
                    log(f"Map error: {e}")
                    time.sleep(10)
                if mode == "map":
                    if a.once:
                        break
                    continue

            text = santa_message(st)
            wait = scroll_seconds(text)
            try:
                show_text(text, wait)
                write_live(st, None)
            except Exception as e:
                log(f"FPP error: {e}")
                wait = 30
            time.sleep(wait)
            if a.once:
                break
    finally:
        remove_live()
        if note:
            _note_done.set()
            try:
                os.remove(note)
            except Exception:
                pass
        if resume:
            relaunch(resume_argv(resume))
        elif a.once and not replaced and not running_copies():
            # a Show Once / Preview finished on its own with nothing to hand
            # the matrix back to
            clear_matrix()
            restore_model_state()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
