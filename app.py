"""Chicago Restaurant Inspections -- Flask app.

Serves the search UI and a small JSON API over the City of Chicago
Food Inspections dataset (Socrata 4ijn-s7e5), limited to inspections
from July 1, 2018 onward.
"""

import logging
import os

from flask import Flask, jsonify, render_template, request

import chicago_api as api

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger(__name__)

app = Flask(__name__)

UNAVAILABLE = "Chicago Data Portal is temporarily unavailable. Please try again."


class BadRequest(Exception):
    """Invalid user input."""


@app.after_request
def security_headers(response):
    # No inline script/style and no cross-origin fetches, so a strict CSP is free.
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'",
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


@app.errorhandler(api.ChicagoAPIError)
def handle_upstream_error(exc):
    # chicago_api already logged the detail; don't leak it here.
    return jsonify({"error": UNAVAILABLE}), 502


@app.errorhandler(BadRequest)
def handle_bad_request(exc):
    return jsonify({"error": str(exc)}), 400


def _int_param(name, default, minimum, maximum):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise BadRequest(f"{name} must be an integer")
    if value < minimum:
        raise BadRequest(f"{name} must be at least {minimum}")
    return min(value, maximum)


def _zip_param():
    value = (request.args.get("zip") or "").strip()
    if not value:
        return None
    if not (value.isdigit() and len(value) == 5):
        raise BadRequest("zip must be a 5-digit ZIP code")
    return value


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/health")
def health():
    # Independent of the Chicago API -- a portal outage shouldn't pull us out of rotation.
    return jsonify({"status": "ok"})


@app.route("/api/inspections")
def inspections():
    page = _int_param("page", 1, 1, 10_000)
    limit = _int_param("limit", api.DEFAULT_LIMIT, 1, api.MAX_LIMIT)

    rows, has_next = api.search_inspections(
        page=page,
        limit=limit,
        search=request.args.get("search"),
        zip_code=_zip_param(),
        risk=request.args.get("risk"),
        # `result` may repeat: ?result=Fail&result=Pass w/ Conditions
        results=request.args.getlist("result"),
        inspection_type=request.args.get("inspection_type"),
    )
    return jsonify(
        {
            "page": page,
            "limit": limit,
            "count": len(rows),
            "has_next": has_next,
            "inspections": rows,
        }
    )


@app.route("/api/restaurant")
def restaurant():
    name = (request.args.get("name") or "").strip()
    if not name:
        raise BadRequest("name is required")
    rows = api.restaurant_history(name)
    return jsonify({"name": name, "count": len(rows), "inspections": rows})


@app.route("/api/stats")
def stats():
    return jsonify(api.summary_stats())


@app.route("/api/filters")
def filters():
    """Dropdown values, pulled live so new ones show up automatically."""
    return jsonify(api.filter_values())


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")), debug=True)
