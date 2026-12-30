import csv
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
import requests

EMAIL = os.environ.get("TRAEGER_EMAIL", "")
PASSWORD = os.environ.get("TRAEGER_PASSWORD", "")
LAT = os.environ.get("WEATHER_LAT", "42.4734")   # Default: Southfield, MI
LON = os.environ.get("WEATHER_LON", "-83.2219")

if not EMAIL or not PASSWORD:
    raise SystemExit("Missing TRAEGER_EMAIL or TRAEGER_PASSWORD environment variables.")

os.environ["PYTRAEGER_USERNAME"] = EMAIL
os.environ["PYTRAEGER_PASSWORD"] = PASSWORD

LOGS_DIR = Path("logs")
LOGS_DIR.mkdir(exist_ok=True)
INDEX_FILE = LOGS_DIR / "index.json"


def get_weather():
    """Fetch outdoor temperature (F) and wind speed (mph) from Open-Meteo."""
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={LAT}&longitude={LON}"
            f"&current=temperature_2m,wind_speed_10m"
            f"&temperature_unit=fahrenheit&wind_speed_unit=mph"
        )
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        cur = r.json().get("current", {})
        return cur.get("temperature_2m"), cur.get("wind_speed_10m")
    except Exception:
        return None, None


def capture_snapshot():
    """Connect to Traeger and return one raw status snapshot."""
    from pytraeger.traeger_manager import TraegerManager

    snapshots = []

    def listener(event_grill):
        data = event_grill.data or {}
        status = data.get("status", {})
        snapshots.append({
            "identifier": getattr(event_grill, "identifier", "unknown"),
            "raw_status": status,
        })

    manager = TraegerManager(interval_idle=5, interval_busy=5)
    for grill in getattr(manager.api, "grills", []):
        grill.register_listener(listener)

    deadline = time.time() + 25
    while not snapshots and time.time() < deadline:
        time.sleep(1)

    return snapshots[-1] if snapshots else None


def append_log(snapshot):
    now = datetime.now(timezone.utc)
    date_str = now.astimezone().strftime("%Y-%m-%d")
    csv_path = LOGS_DIR / f"{date_str}.csv"

    raw = snapshot.get("raw_status", {})
    amb_temp, wind_mph = get_weather()

    row = {
        "timestamp_utc": now.isoformat(),
        "grill_id": snapshot.get("identifier", ""),
        "grill_temp": raw.get("grill", ""),
        "set_temp": raw.get("set", ""),
        "probe_temp": raw.get("probe", ""),
        "probe_set_temp": raw.get("probe_set", ""),
        "pellet_level": raw.get("pellet_level", ""),
        "grill_status": raw.get("system_status", ""),
        "super_smoke": raw.get("super_smoke", ""),
        "keep_warm": raw.get("keep_warm", ""),
        "ambient_temp_f": amb_temp if amb_temp is not None else "",
        "wind_mph": wind_mph if wind_mph is not None else "",
        "raw_json": json.dumps(raw, separators=(",", ":")),
    }

    write_header = not csv_path.exists()
    with csv_path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if write_header:
            writer.writeheader()
        writer.writerow(row)

    existing = []
    if INDEX_FILE.exists():
        try:
            existing = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        except Exception:
            existing = []

    if date_str not in existing:
        existing.append(date_str)
        existing.sort(reverse=True)
        INDEX_FILE.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    print(f"Saved row to {csv_path}: grill={row['grill_temp']} set={row['set_temp']} probe={row['probe_temp']}")


if __name__ == "__main__":
    snap = capture_snapshot()
    if snap:
        append_log(snap)
    else:
        print("No snapshot received from Traeger.")
