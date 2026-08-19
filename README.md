# Chicago Restaurant Inspections

A small public web application for searching and filtering Chicago restaurant and
food-establishment inspections, served directly from the City of Chicago's open
data API. No database, no cache server, no background jobs — a single Flask
container that queries Socrata on demand.

Conceptually similar to the
[NYC Restaurant Inspections](https://github.com/singh3ss/NYC_Restraunt_Inspections)
project, rebuilt for Chicago's dataset.

**Interface**

- Search by restaurant name, alias, or address, with ZIP, result, and
  inspection-type filters — all applied server-side, so they search the whole
  dataset rather than a downloaded slice.
- Result is multi-select and **defaults to Fail + Pass w/ Conditions**, so the
  landing view shows inspections that found problems. Untick to widen; clearing
  every box shows all results. The record count says "· filtered" whenever the
  table is a subset, since the summary cards always describe the whole dataset.
- Results table with a risk meter, colour-coded result badges, and a preview of
  the recorded violations.
- Click any row for a detail view: full violation text plus that location's
  inspection history, loaded from `/api/restaurant`. Because that endpoint
  matches on name, a chain returns every branch; the modal shows the history for
  the selected address and reports how many matches sit at other addresses.
- Summary cards for inspections, restaurants, failures, and dataset freshness.

## Screenshot

![Chicago Restaurant Inspections](docs/screenshot.png)

<!-- Replace docs/screenshot.png with a current capture of the running app. -->

## Architecture

```
GitHub
  ↓  (push triggers deploy)
Render
  ↓
Docker container
  ↓
Flask / Gunicorn
  ↓
Chicago Socrata API
```

The application is stateless. Every search is a live query against Socrata; the
only server-side state is a small in-process TTL cache (see below).

| File | Responsibility |
| --- | --- |
| `app.py` | Routes, request parsing/validation, HTTP error mapping |
| `chicago_api.py` | SoQL query construction, HTTP client, TTL cache |
| `templates/index.html` | Single-page search UI |
| `static/app.js` | Fetches the API, renders the table and pagination |
| `static/styles.css` | Responsive layout |

Keeping the Socrata logic in `chicago_api.py` means a future version can put a
database behind the same function signatures without touching the routes.

## Data source

Official City of Chicago **Food Inspections** dataset:

- Portal page: <https://data.cityofchicago.org/Health-Human-Services/Food-Inspections/4ijn-s7e5>
- API endpoint: <https://data.cityofchicago.org/resource/4ijn-s7e5.json>
- Dataset ID: `4ijn-s7e5`

The dataset is public, so no API token or credentials are required.

## The July 1, 2018 cutoff

**This application only shows inspections from July 1, 2018 onward.**

Chicago changed the definition and procedure for food-inspection violations on
July 1, 2018, and publishes a separate official view for the period from that
date forward. Records on either side of the boundary were produced under
different rules, so combining them would compare things that are not comparable.

The cutoff is enforced in one place — `CUTOFF_CLAUSE` in `chicago_api.py` — and
is prepended to the `$where` of every query the application builds, including
the restaurant-history and summary-statistics queries. There is no request
parameter that can widen the date range.

Verified: paging to the end of the unfiltered result set returns records ending
at 2018-07-03 with no further pages.

## Local development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Development server (auto-reload)
python app.py

# Or exactly as production runs it
gunicorn --bind 0.0.0.0:10000 --workers 2 --threads 4 --timeout 60 app:app
```

Then open <http://localhost:10000>.

## Docker

```bash
docker build -t chicago-food-inspections .
docker run --rm -p 10000:10000 chicago-food-inspections
```

The container listens on `0.0.0.0:10000`.

## Render deployment

1. Push this repository to GitHub.
2. In Render, create a **Web Service** from the repository and choose the
   **Docker** runtime (`render.yaml` supplies the settings automatically).
3. No database or Redis instance is needed.

`render.yaml` sets the health check to `/health` and enables auto-deploy, so a
push to the default branch ships a new build. The region is Ohio, the closest
Render region to Socrata's `us-east-1` hosting.

### Running on the free plan

The free plan **spins a service down after about 15 minutes without traffic**.
At the traffic this app is built for — a couple of visitors a day — essentially
every visit begins with a cold start, so it is worth being precise about what
that costs.

Measured on the built image (a free instance is slower, and adds roughly 30–60s
to wake the container before any of this runs):

| | Cold | Warm |
| --- | --- | --- |
| `/health` | container boot + 0.3s | instant |
| `/api/inspections` | 0.4s | 0.4s (never cached — always live) |
| `/api/stats` | 4.1s | 0.005s |
| `/api/filters` | 1.7s | 0.004s |

Memory sits at about **45 MB against the 512 MB limit**, so the constraint is
CPU and wake time, not RAM.

Two consequences worth understanding:

- **The cache rarely spans visitors.** With a spin-down between them, each
  visitor generally pays the cold figures above. That is acceptable here, and
  it is why the summary and filter endpoints degrade per-value instead of
  failing wholesale: the first page paint never depends on the slow queries.
  The results table renders from `/api/inspections`, which is the fast one.
- **Do not add a keep-alive pinger.** The free plan allows 750 instance-hours a
  month and a month is ~744 hours, so pinging to stay awake would consume
  essentially the entire allowance with no margin, and it works against what
  the plan is for. Cold starts are the correct trade at this traffic.

If cold starts ever become the complaint, the fix is the paid instance type
(no spin-down), not more caching — there is nothing left to cache.

### Optional: Socrata app token

Not required, and the app never sends the header unless the variable is set.
Unauthenticated callers share a per-IP rate limit, and on shared hosting that
pool is shared with other tenants, so a token is worth having if you see
intermittent timeouts. Register one at
<https://data.cityofchicago.org/profile/edit/developer_settings> and set
`SOCRATA_APP_TOKEN` in the Render dashboard.

Verified behaviour: no token returns 200; an **invalid** token returns 403 on
every request. Set it correctly or leave it blank.

## Environment variables

All optional — the defaults are production-ready.

| Variable | Default | Purpose |
| --- | --- | --- |
| `CACHE_TTL_SECONDS` | `3600` | Lifetime of cached ZIP/type lists and summary stats. The data is republished roughly daily, so an hour costs nothing in freshness |
| `CHICAGO_API_TIMEOUT` | `15` | Per-request timeout (seconds) against Socrata |
| `LOG_LEVEL` | `INFO` | Python logging level |
| `PORT` | `10000` | Injected by Render; the container binds `${PORT:-10000}` |
| `SOCRATA_APP_TOKEN` | *(unset)* | Optional. Raises the Socrata rate limit. **Leave unset unless you have a real token** — an invalid value makes Socrata reject every request with 403, while no token is served normally |

## API

### `GET /api/inspections`

Paginated, filtered inspections, newest first.

| Parameter | Type | Notes |
| --- | --- | --- |
| `search` | string | Matches `dba_name`, `aka_name`, or `address` (case-insensitive substring) |
| `zip` | string | Must be exactly 5 digits |
| `risk` | string | e.g. `Risk 1 (High)`. API only — there is no risk control in the UI, since `risk` classifies the *type* of facility rather than how the inspection went |
| `result` | string, repeatable | e.g. `?result=Fail&result=Pass w/ Conditions`. Omit for all results |
| `inspection_type` | string | e.g. `Canvass`, `Complaint`, `License` |
| `page` | integer | 1-based, default `1` |
| `limit` | integer | Default `50`, clamped to a maximum of `100` |

```bash
curl "http://localhost:10000/api/inspections?search=Portillo&zip=60614&result=Fail&page=1&limit=50"
```

```json
{
  "page": 1,
  "limit": 50,
  "count": 50,
  "has_next": true,
  "inspections": [ { "dba_name": "...", "inspection_date": "...", "results": "Pass" } ]
}
```

`has_next` is computed by fetching one extra row rather than issuing a separate
`count(*)` query, which keeps each page to a single upstream call.

### `GET /api/restaurant?name=...`

Inspection history for one restaurant, newest first, capped at 100 records.
`name` is required. This endpoint exists so a restaurant detail page can be
added later without backend changes.

### `GET /api/stats`

Application-generated totals since the cutoff, plus dataset freshness.

```json
{
  "inspections": 141366,
  "restaurants": 20743,
  "failures": 26979,
  "latest_inspection": "2026-08-14T00:00:00.000"
}
```

The three underlying aggregates are cached and **fail independently**.
`count(distinct dba_name)` is far more expensive than the others — about 4s
healthy, and it times out when Socrata throttles — so a failure of one returns
`null` for that field with HTTP 200 rather than blanking the summary. The UI
leaves the affected card as an em-dash. Only if all three fail does the endpoint
return 502.

`latest_inspection` is a freshness indicator, not a rating.

### `GET /api/filters`

Dropdown values (`zips`, `inspection_types`) read from the live dataset rather
than hardcoded, so values Chicago adds appear on their own. Cached.

### `GET /health`

```json
{ "status": "ok" }
```

Intentionally does **not** call the Chicago API, so a portal outage cannot cause
Render to cycle the container.

### Error responses

| Status | When |
| --- | --- |
| `400` | Invalid input (non-integer `page`/`limit`, `page` < 1, malformed `zip`, missing `name`) |
| `502` | Chicago Data Portal unreachable or returned an error |

A 502 body is always `{"error": "Chicago Data Portal is temporarily unavailable. Please try again."}`.
The underlying exception is logged server-side and never returned to the client.

## Caching

A ~30-line `TTLCache` in `chicago_api.py` holds the ZIP list, risk list,
inspection-type list, and the three summary aggregates (each under its own key).
It is deliberately small, but does three things a bare dictionary does not:

- **Collapses concurrent misses.** With `--threads 4`, an expiry would otherwise
  let several requests issue the same upstream query at once. Only one thread
  fetches a given key.
- **Serves stale rather than blocking.** If a value is expired but still within a
  grace window, other threads get the previous value immediately instead of
  queueing behind the refresh.
- **Serves stale rather than failing.** If a refresh throws, the last good value
  is returned within the grace window, so a brief Socrata blip does not empty the
  dropdowns or blank the stat cards.

Beyond the grace window a failure propagates normally and becomes a 502. Default
TTL is 300s (`CACHE_TTL_SECONDS`), with a grace window of the same length.

Cold `GET /api/stats` costs about 3.4s (three sequential Socrata aggregates);
warm reads are instant.

## Security

Socrata query values come from user input, so `chicago_api.escape()` trims each
value, caps it at 100 characters, and doubles single quotes before it is placed
in a SoQL string literal. Pagination parameters are parsed as integers,
rejected if below the minimum, and clamped to the maximum page size. ZIP must
match exactly five digits.

Injection attempts are treated as literal search text — for example
`search=x' OR inspection_date < '2010-01-01` returns zero results rather than
widening the date range.

No credentials are used or required.

## Data limitations

- **There is no score or grade.** Chicago does not publish a numeric score or a
  letter grade for food establishments. The dataset's columns are
  `inspection_id, dba_name, aka_name, license_, facility_type, risk, address,
  city, state, zip, inspection_date, inspection_type, results, violations,
  latitude, longitude, location` — no equivalent of NYC's `score`/`grade`. The
  only outcome fields are `results` (Pass / Pass w/ Conditions / Fail / Out of
  Business / No Entry / Not Ready / Business Not Located) and `risk`, which is a
  facility-category assignment (how risky the *type* of business is), **not** a
  hygiene rating. A restaurant is not "Risk 1" because it scored badly.
- The dataset covers all food establishments, not only restaurants — grocery
  stores, day cares, schools, and bakeries appear too. Filter on `facility_type`
  if you need restaurants alone.
- Inspection results describe conditions observed **at the time of inspection**
  and are not a statement about current conditions.
- Records before July 1, 2018 are intentionally excluded.
- Summary statistics are generated by this application, not official City
  ratings, and the application deliberately does not compute a "safety score."
- Address and name values are used as published, so the dataset contains
  spelling variants for the same business.
- The ZIP dropdown lists only ZIPs beginning with `6` (Illinois): 98 of the 112
  distinct values. The 14 excluded ones — New York, Washington DC, Indiana,
  Wisconsin, Colorado and Los Angeles ZIPs — are data-entry errors. The `zip`
  API parameter still accepts any 5-digit value.
- Search is a substring match, so one restaurant chain may appear under several
  spellings.

## Future enhancements

Deliberately out of scope for V1:

- **Community Areas** — cheaper than expected. The dataset already carries a
  computed column, `:@computed_region_vrxf_vc4k`, holding the community-area
  number, populated on 140,771 of 141,366 rows (99.6%). Neighborhood filtering
  therefore needs only a 77-row number→name lookup from `igwz-8jzy`, **not**
  point-in-polygon, GeoPandas, Shapely, or PostGIS as V1 planning assumed.
- **Map view** — plot inspections using the dataset's latitude/longitude.
- **Restaurant profile page** — the `/api/restaurant` endpoint already returns
  the data a detail page needs.
- **Analytics** — pass/failure rates, inspection trends, most common violations.
- **PostgreSQL** — only if the app comes to need faster search, historical
  snapshots, deduplication, or reduced dependence on live Socrata queries.

## Attribution

Data from the [City of Chicago Data Portal](https://data.cityofchicago.org/).
Inspection results reflect conditions observed at the time of inspection and are
not a guarantee of current conditions.
