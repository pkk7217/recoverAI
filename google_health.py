"""Google Health API -> SQLite sync (replaces the old Fitbit Web API).

Setup (one time, ~15 min):
  1. Google Cloud console: create a project, enable "Google Health API".
  2. OAuth consent screen: External, status "Testing", add YOUR Google account as a test user.
  3. Create an OAuth client ID (type: Web application) with redirect URI https://www.google.com
  4. Download the JSON, rename it client_secret.json, put it next to this file.
  5. pip install requests

Usage:
  python google_health.py auth                  # prints a URL; open it, approve access
  python google_health.py code "<redirect URL>" # paste the full URL you land on (or just the code)
  python google_health.py sync --days 45        # pulls data into recovery.db
  python google_health.py sync --days 45 --dump # also saves raw API responses in ./raw/

NOTE: while the app is in "Testing" mode the refresh token expires after about 7 days,
so you will need to re-run `auth` + `code` weekly.
"""
import argparse
import json
import sys
import time
import urllib.parse
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

BASE = "https://health.googleapis.com/v4"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REDIRECT_URI = "https://www.google.com"
SCOPE_PREFIX = "https://www.googleapis.com/auth/googlehealth."
SCOPES = [
    "sleep.readonly",
    "health_metrics_and_measurements.readonly",   # daily HRV, daily resting heart rate
    "activity_and_fitness.readonly",              # exercise sessions
]

HERE = Path(__file__).parent
CLIENT_FILE = HERE / "client_secret.json"
TOKEN_FILE = HERE / "tokens.json"
RAW_DIR = HERE / "raw"


# ---------------------------------------------------------------- OAuth
def _client_creds():
    data = json.loads(CLIENT_FILE.read_text())
    c = data.get("web") or data.get("installed") or data
    return c["client_id"], c["client_secret"]


def build_auth_url():
    client_id, _ = _client_creds()
    params = {
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "access_type": "offline",     # needed to receive a refresh token
        "prompt": "consent",
        "scope": " ".join(SCOPE_PREFIX + s for s in SCOPES),
    }
    return AUTH_URL + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def _save_tokens(tok, old=None):
    old = old or {}
    data = {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token", old.get("refresh_token")),
        "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60,
        "scope": tok.get("scope", old.get("scope")),
    }
    TOKEN_FILE.write_text(json.dumps(data, indent=2))
    return data


def exchange_code(code_or_url):
    """Accepts the raw code or the full redirect URL (https://www.google.com/?code=...)."""
    code = code_or_url.strip()
    if "code=" in code:
        code = urllib.parse.parse_qs(urllib.parse.urlparse(code).query)["code"][0]
    client_id, secret = _client_creds()
    r = requests.post(TOKEN_URL, data={
        "code": code, "client_id": client_id, "client_secret": secret,
        "redirect_uri": REDIRECT_URI, "grant_type": "authorization_code"}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Token exchange failed: {r.status_code} {r.text[:300]}")
    return _save_tokens(r.json())


def get_access_token():
    if not TOKEN_FILE.exists():
        raise RuntimeError("Not authorised yet. Run: python google_health.py auth")
    tok = json.loads(TOKEN_FILE.read_text())
    if time.time() < tok["expires_at"]:
        return tok["access_token"]
    if not tok.get("refresh_token"):
        raise RuntimeError("No refresh token. Re-run: python google_health.py auth")
    client_id, secret = _client_creds()
    r = requests.post(TOKEN_URL, data={
        "client_id": client_id, "client_secret": secret,
        "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Token refresh failed ({r.status_code}). Re-run `auth` + `code`. {r.text[:200]}")
    return _save_tokens(r.json(), old=tok)["access_token"]


# ---------------------------------------------------------------- HTTP client
class HealthClient:
    def __init__(self, token_provider=get_access_token, http=requests.get, dump=False):
        self.token_provider, self.http, self.dump, self._n = token_provider, http, dump, 0

    def get(self, path, params=None):
        r = self.http(BASE + path, params=params, timeout=30, headers={
            "Authorization": f"Bearer {self.token_provider()}", "Accept": "application/json"})
        if r.status_code != 200:
            raise RuntimeError(f"GET {path} -> {r.status_code}: {r.text[:300]}")
        data = r.json()
        if self.dump:
            RAW_DIR.mkdir(exist_ok=True)
            self._n += 1
            name = path.strip("/").replace("/", "_").replace(":", "_")
            (RAW_DIR / f"{self._n:02d}_{name}.json").write_text(json.dumps(data, indent=2))
        return data

    def pages(self, path, params=None, max_pages=20):
        params = dict(params or {})
        for _ in range(max_pages):
            data = self.get(path, params)
            yield from data.get("dataPoints", [])
            token = data.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token


# ---------------------------------------------------------------- parsing helpers
def _local_date(ts, offset):
    """UTC timestamp + utc offset like '-18000s' -> local YYYY-MM-DD."""
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    secs = int(str(offset).rstrip("s")) if offset else 0
    return (dt + timedelta(seconds=secs)).date().isoformat()


def _find_number(obj, hints):
    """Depth-first search for the first scalar whose key contains one of `hints`."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (int, float, str)) and any(h in k.lower() for h in hints):
                try:
                    return float(v)
                except ValueError:
                    pass
        for v in obj.values():
            r = _find_number(v, hints)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_number(v, hints)
            if r is not None:
                return r
    return None


def _find_day(obj):
    """Find a YYYY-MM-DD in a daily data point ('date' object/string, or any *time field)."""
    if isinstance(obj, dict):
        d = obj.get("date")
        if isinstance(d, dict) and {"year", "month", "day"} <= d.keys():
            return f"{int(d['year']):04d}-{int(d['month']):02d}-{int(d['day']):02d}"
        if isinstance(d, str) and len(d) >= 10:
            return d[:10]
        for k, v in obj.items():
            if isinstance(v, str) and k.lower().endswith("time") and len(v) >= 10 and v[:4].isdigit():
                return v[:10]
        for v in obj.values():
            r = _find_day(v)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_day(v)
            if r:
                return r
    return None


# ---------------------------------------------------------------- fetchers
def fetch_sleep_hours(client, start, end):
    """Main sleep session per day, via the reconcile endpoint (avoids double counting).
    Sleep can only be filtered by END time, with >= and < joined by AND."""
    flt = (f'sleep.interval.civil_end_time >= "{start}" '
           f'AND sleep.interval.civil_end_time < "{end}"')
    out = {}
    for dp in client.pages("/users/me/dataTypes/sleep/dataPoints:reconcile",
                           {"filter": flt, "pageSize": 25}):
        s = dp.get("sleep", {})
        if not s.get("metadata", {}).get("mainSleep", True):
            continue
        minutes = s.get("summary", {}).get("minutesAsleep")
        iv = s.get("interval", {})
        if minutes is None or "endTime" not in iv:
            continue
        day = _local_date(iv["endTime"], iv.get("endUtcOffset"))
        out[day] = max(out.get(day, 0.0), int(minutes) / 60)
    return out


def fetch_daily(client, data_type, hints, start):
    """Daily summary types (daily-heart-rate-variability, daily-resting-heart-rate).
    The exact field names are matched loosely via `hints`; check ./raw with --dump."""
    out = {}
    for dp in client.pages(f"/users/me/dataTypes/{data_type}/dataPoints", max_pages=5):
        body = {k: v for k, v in dp.items() if k not in ("name", "dataSource")}
        day, val = _find_day(body), _find_number(body, hints)
        if day and val is not None and day >= start:
            out[day] = val
    return out


def fetch_exercise(client, start):
    """Exercise sessions -> per-day (load, active minutes).
    load = exercise minutes + Active Zone Minutes (a simple intensity-weighted proxy)."""
    flt = f'exercise.interval.civil_start_time >= "{start}T00:00:00"'
    load, minutes = {}, {}
    for dp in client.pages("/users/me/dataTypes/exercise/dataPoints", {"filter": flt}):
        ex = dp.get("exercise", {})
        iv = ex.get("interval", {})
        if "startTime" not in iv:
            continue
        day = _local_date(iv["startTime"], iv.get("startUtcOffset"))
        mins = float(str(ex.get("activeDuration", "0s")).rstrip("s")) / 60
        azm = float(ex.get("metricsSummary", {}).get("activeZoneMinutes", 0) or 0)
        minutes[day] = minutes.get(day, 0.0) + mins
        load[day] = load.get(day, 0.0) + mins + azm
    return load, minutes


def _safe(label, fn, default):
    """One failing data type (e.g. a scope the user declined) must not kill the whole sync."""
    try:
        return fn()
    except Exception as e:   # noqa: BLE001
        print(f"  ! {label} skipped: {e}")
        return default


# ---------------------------------------------------------------- sync
def sync(conn, user_id, days=45, client=None, dump=False):
    from db import upsert_metrics
    client = client or HealthClient(dump=dump)
    today = date.today()
    start = (today - timedelta(days=days)).isoformat()
    end = (today + timedelta(days=1)).isoformat()

    sleep = _safe("sleep", lambda: fetch_sleep_hours(client, start, end), {})
    hrv = _safe("daily HRV", lambda: fetch_daily(
        client, "daily-heart-rate-variability", ["rmssd", "milliseconds"], start), {})
    rhr = _safe("daily resting HR", lambda: fetch_daily(
        client, "daily-resting-heart-rate", ["beatsperminute"], start), {})
    ex_ok = True
    try:
        load, minutes = fetch_exercise(client, start)
    except Exception as e:   # noqa: BLE001
        print(f"  ! exercise skipped: {e}")
        load, minutes, ex_ok = {}, {}, False

    all_days = sorted(set(sleep) | set(hrv) | set(rhr) | set(load))
    for d in all_days:
        upsert_metrics(
            conn, user_id, d,
            sleep_hours=round(sleep[d], 2) if d in sleep else None,
            hrv_ms=hrv.get(d), resting_hr=rhr.get(d),
            active_minutes=int(minutes[d]) if d in minutes else None,
            # no logged exercise on a day with other data = a rest day (load 0)
            workout_load=round(load.get(d, 0.0), 1) if ex_ok else None,
        )
    conn.commit()
    print(f"  synced {len(all_days)} days "
          f"(sleep {len(sleep)}, HRV {len(hrv)}, resting HR {len(rhr)}, exercise days {len(load)})")
    return len(all_days)


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth")
    c = sub.add_parser("code")
    c.add_argument("value")
    s = sub.add_parser("sync")
    s.add_argument("--days", type=int, default=45)
    s.add_argument("--dump", action="store_true", help="save raw API responses to ./raw/")
    s.add_argument("--name", default="me")
    args = ap.parse_args()

    if args.cmd == "auth":
        print("Open this URL, sign in with a test-user account, approve, then copy the URL you land on:\n")
        print(build_auth_url())
    elif args.cmd == "code":
        exchange_code(args.value)
        print("Authorised. Tokens saved to tokens.json (keep this file private; do not commit it).")
    else:
        import db
        conn = db.get_conn()
        db.init_db(conn)
        row = conn.execute("SELECT id FROM users WHERE name = ?", (args.name,)).fetchone()
        user_id = row["id"] if row else db.add_user(conn, args.name, goal="maintain")
        sync(conn, user_id, days=args.days, dump=args.dump)


if __name__ == "__main__":
    sys.exit(main())
