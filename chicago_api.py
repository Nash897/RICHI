"""Socrata query builder and HTTP client for the Chicago Food Inspections API.

Every query ANDs in the 2018-07-01 cutoff -- no path returns a pre-cutoff row.
"""

import logging
import os
import threading
import time

import requests

log = logging.getLogger(__name__)

DATASET_ID = "4ijn-s7e5"
BASE_URL = f"https://data.cityofchicago.org/resource/{DATASET_ID}.json"

# Chicago redefined violation rules on 2018-07-01; pre/post records aren't comparable.
CUTOFF = "2018-07-01T00:00:00"
CUTOFF_CLAUSE = f"inspection_date >= '{CUTOFF}'"

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
HISTORY_LIMIT = 100

# Cap on user input pasted into a SoQL literal.
MAX_TERM_LENGTH = 100

REQUEST_TIMEOUT = float(os.environ.get("CHICAGO_API_TIMEOUT", "15"))
# Dataset republishes ~daily -- a long TTL costs nothing and saves calls
# on the rare warm container.
CACHE_TTL_SECONDS = int(os.environ.get("CACHE_TTL_SECONDS", "3600"))

# Optional: raises the per-IP rate limit shared with other Socrata callers.
# Only send when set -- an invalid token gets a 403, no token doesn't.
APP_TOKEN = os.environ.get("SOCRATA_APP_TOKEN", "").strip()
_HEADERS = {"X-App-Token": APP_TOKEN} if APP_TOKEN else {}

FIELDS = [
    "inspection_id",
    "dba_name",
    "aka_name",
    "facility_type",
    "risk",
    "address",
    "city",
    "state",
    "zip",
    "inspection_date",
    "inspection_type",
    "results",
    "violations",
    "latitude",
    "longitude",
]


class ChicagoAPIError(Exception):
    """Raised when the Chicago Data Portal cannot be reached or fails."""


class TTLCache:
    """TTL cache for the handful of values reused across requests.

    Two things beyond a plain dict:
    - single-flight per key, so an expiry doesn't fan out into duplicate
      upstream calls;
    - stale-if-error: within the grace window, a failed refresh serves the
      last good value instead of raising.
    """

    def __init__(self, ttl, stale_grace=None):
        self._ttl = ttl
        self._stale_grace = ttl if stale_grace is None else stale_grace
        self._entries = {}
        self._locks = {}
        self._guard = threading.Lock()

    def _lock_for(self, key):
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def get_or_set(self, key, fetch):
        now = time.monotonic()
        entry = self._entries.get(key)
        if entry and now < entry[1]:
            return entry[0]

        stale_ok = entry is not None and now < entry[1] + self._stale_grace
        lock = self._lock_for(key)
        # Prefer stale over waiting on the in-flight refresh.
        if not lock.acquire(blocking=not stale_ok):
            return entry[0]
        try:
            entry = self._entries.get(key)
            if entry and time.monotonic() < entry[1]:
                return entry[0]  # refreshed while we waited for the lock
            try:
                value = fetch()
            except ChicagoAPIError:
                if stale_ok and entry:
                    log.warning("Refresh of %r failed; serving stale value", key)
                    return entry[0]
                raise
            self._entries[key] = (value, time.monotonic() + self._ttl)
            return value
        finally:
            lock.release()


_cache = TTLCache(CACHE_TTL_SECONDS)


def escape(value):
    """Escape user input for a single-quoted SoQL literal."""
    return str(value).strip()[:MAX_TERM_LENGTH].replace("'", "''")


def _get(params):
    try:
        response = requests.get(
            BASE_URL, params=params, headers=_HEADERS, timeout=REQUEST_TIMEOUT
        )
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        # Detail logged here; callers only get a generic message.
        log.error("Chicago API request failed (params=%s): %s", params, exc)
        raise ChicagoAPIError(str(exc)) from exc


def build_where(search=None, zip_code=None, risk=None, results=None, inspection_type=None):
    """Build the SoQL where clause; cutoff is always first.

    `results` is a list -- empty means no filter.
    """
    clauses = [CUTOFF_CLAUSE]

    if search:
        term = escape(search)
        if term:
            pattern = f"'%{term}%'"
            clauses.append(
                "(upper(dba_name) like upper({p})"
                " OR upper(aka_name) like upper({p})"
                " OR upper(address) like upper({p}))".format(p=pattern)
            )
    if zip_code:
        clauses.append(f"zip = '{escape(zip_code)}'")
    if risk:
        clauses.append(f"risk = '{escape(risk)}'")
    if results:
        values = ", ".join(f"'{escape(v)}'" for v in results if str(v).strip())
        if values:
            clauses.append(f"results IN ({values})")
    if inspection_type:
        clauses.append(f"inspection_type = '{escape(inspection_type)}'")

    return " AND ".join(clauses)


def search_inspections(page=1, limit=DEFAULT_LIMIT, **filters):
    """One page of inspections plus a has-next flag.

    Fetches limit+1 rows to avoid a separate count query.
    """
    where = build_where(**filters)
    offset = (page - 1) * limit
    rows = _get(
        {
            "$select": ",".join(FIELDS),
            "$where": where,
            "$order": "inspection_date DESC",
            "$limit": limit + 1,
            "$offset": offset,
        }
    )
    has_next = len(rows) > limit
    return rows[:limit], has_next


def restaurant_history(name, limit=HISTORY_LIMIT):
    """Inspection history for one restaurant, newest first."""
    term = escape(name)
    where = (
        f"{CUTOFF_CLAUSE} AND (upper(dba_name) like upper('%{term}%')"
        f" OR upper(aka_name) like upper('%{term}%'))"
    )
    return _get(
        {
            "$select": ",".join(FIELDS),
            "$where": where,
            "$order": "inspection_date DESC",
            "$limit": limit,
        }
    )


def _fetch_totals():
    rows = _get(
        {
            "$select": "count(1) as inspections, max(inspection_date) as latest",
            "$where": CUTOFF_CLAUSE,
        }
    )
    return {
        "inspections": int(rows[0]["inspections"]),
        # Freshness signal, not a rating.
        "latest_inspection": rows[0].get("latest"),
    }


def _fetch_restaurant_count():
    rows = _get(
        {"$select": "count(distinct dba_name) as restaurants", "$where": CUTOFF_CLAUSE}
    )
    return int(rows[0]["restaurants"])


def _fetch_failure_count():
    rows = _get(
        {"$select": "count(1) as failures", "$where": f"{CUTOFF_CLAUSE} AND results = 'Fail'"}
    )
    return int(rows[0]["failures"])


def _optional(key, fetch):
    """Cache wrapper that swallows ChicagoAPIError into None."""
    try:
        return _cache.get_or_set(key, fetch)
    except ChicagoAPIError:
        return None


def summary_stats():
    """Dataset-wide aggregates since the cutoff.

    Each of the three queries caches and fails independently --
    count(distinct dba_name) is the expensive one and times out under
    throttling, and shouldn't take the whole summary down with it. Only a
    total failure raises.
    """
    totals = _optional("summary:totals", _fetch_totals)
    restaurants = _optional("summary:restaurants", _fetch_restaurant_count)
    failures = _optional("summary:failures", _fetch_failure_count)

    if totals is None and restaurants is None and failures is None:
        raise ChicagoAPIError("summary statistics unavailable")

    return {
        "inspections": (totals or {}).get("inspections"),
        "latest_inspection": (totals or {}).get("latest_inspection"),
        "restaurants": restaurants,
        "failures": failures,
    }


def _fetch_zips():
    rows = _get(
        {
            "$select": "zip",
            "$where": f"{CUTOFF_CLAUSE} AND zip IS NOT NULL",
            "$group": "zip",
            "$order": "zip",
            "$limit": 500,
        }
    )
    # Illinois ZIPs start with 6; the rest (NY, LA, IN, WI, ...) are data-entry errors.
    return [r["zip"] for r in rows if (r.get("zip") or "").startswith("6")]


def filter_values():
    """Dropdown values; ZIP and type lists cache and fail independently.

    These group-bys are the slowest queries we issue and the first to time
    out under throttling.
    """
    zips = _optional("zips", _fetch_zips)
    types = _optional("inspection_types", lambda: _fetch_filter_values("inspection_type"))

    if zips is None and types is None:
        raise ChicagoAPIError("filter values unavailable")

    return {"zips": zips or [], "inspection_types": types or []}


def _fetch_filter_values(field):
    rows = _get(
        {
            "$select": field,
            "$where": f"{CUTOFF_CLAUSE} AND {field} IS NOT NULL",
            "$group": field,
            "$order": field,
            "$limit": 200,
        }
    )
    return [r[field] for r in rows if r.get(field)]


