"""Flask web UI for the Home Depot Penny Item Finder."""

from __future__ import annotations

import threading
from dataclasses import asdict
from typing import Any

from flask import Flask, jsonify, render_template, request, Response

import hd_api
import penny_sources
from penny_finder import PENNY_PRICE, CLEARANCE_THRESHOLD, check_item_at_store

app = Flask(__name__)

# Simple in-memory job store (one job at a time is fine for a personal tool)
_job: dict[str, Any] = {"status": "idle", "results": [], "errors": [], "progress": 0, "total": 0}
_job_lock = threading.Lock()


def _run_scan(item_ids: list[str], store_ids: list[str], include_all: bool) -> None:
    with _job_lock:
        _job.update(status="running", results=[], errors=[], progress=0)

    if item_ids:
        items = penny_sources.get_items_from_ids(item_ids)
    else:
        items = penny_sources.get_all_penny_items(include_seed=True)

    total = len(items) * len(store_ids)
    with _job_lock:
        _job["total"] = total

    collected: list[dict] = []
    done = 0

    for item in items:
        for store_id in store_ids:
            store_info = hd_api.DALY_CITY_STORES.get(store_id)
            if not store_info:
                done += 1
                continue
            try:
                found = check_item_at_store(item, store_id, store_info, include_all)
                collected.extend(asdict(r) for r in found)
            except Exception as exc:
                with _job_lock:
                    _job["errors"].append(f"Item {item.item_id} @ {store_id}: {exc}")
            done += 1
            with _job_lock:
                _job["progress"] = done
                _job["results"] = collected

    with _job_lock:
        _job["status"] = "done"
        _job["results"] = collected
        _job["progress"] = total


@app.route("/")
def index() -> str:
    return render_template("index.html", stores=hd_api.DALY_CITY_STORES)


@app.route("/api/scan", methods=["POST"])
def api_scan() -> Response:
    body = request.get_json(force=True, silent=True) or {}
    store_ids = body.get("stores") or list(hd_api.DALY_CITY_STORES.keys())
    item_ids = [s.strip() for s in (body.get("item_ids") or "").split() if s.strip()]
    include_all = bool(body.get("include_all", False))

    with _job_lock:
        if _job["status"] == "running":
            return jsonify({"error": "Scan already in progress"}), 409

    t = threading.Thread(target=_run_scan, args=(item_ids, store_ids, include_all), daemon=True)
    t.start()
    return jsonify({"status": "started"})


@app.route("/api/status")
def api_status() -> Response:
    with _job_lock:
        return jsonify(dict(_job))


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
