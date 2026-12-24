from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from astropy.io import fits
import pyarrow.parquet as pq
from pydantic import BaseModel, Field

from .discovery import QueryError, parse_discovery
from .names import alert_name_condition, alert_targets, clean_name, names_at, nearest_by_name, resolve_outside
from .status import build_status

ADSS_BASE_URL = os.getenv("ADSS_BASE_URL", "https://ai-scope.cbpf.br").rstrip("/")
ADSS_SERVICE_TOKEN = os.getenv("ADSS_SERVICE_TOKEN")
ADSS_SERVICE_USERNAME = os.getenv("ADSS_SERVICE_USERNAME")
ADSS_SERVICE_PASSWORD = os.getenv("ADSS_SERVICE_PASSWORD")
ORIGINS = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if x.strip()]
DOCS_DIR = Path(os.getenv("DOCS_DIR", "docs")).resolve()
CALENDAR_CACHE_LOOKBACK_DAYS = int(os.getenv("CALENDAR_CACHE_LOOKBACK_DAYS", "370"))
# Local development reads the monitor directly from the host. Docker Compose
# overrides this with its read-only /monitor-data bind mount.
MONITOR_HISTORY_PATH = Path(os.getenv("MONITOR_HISTORY_PATH", "/home/schwarz/arandu/data/monitor-history.jsonl"))
MONITOR_HISTORY_MAX_SAMPLES = max(1, int(os.getenv("MONITOR_HISTORY_MAX_SAMPLES", "1440")))
CUTOUTS_DIR = Path(os.getenv("CUTOUTS_DIR", "/mnt/data/ncutouts")).resolve()
FAST_ENRICHER_CONFIG = os.getenv("ENRICHER_PLUGINS", "arandu.enrichers.detection_quality")
SLOW_ENRICHER_CONFIG = os.getenv(
    "SLOW_ENRICHMENT_TARGETS",
    '{"classifier":"arandu.enrichers.simple_classifier","lightcurve":"arandu.enrichers.lightcurve_summary"}',
)

# Calendar totals belong to the server, not an individual browser session.
# Deploy Redis or another shared cache when using more than one API process.
calendar_cache: dict[str, dict[str, Any]] = {}
calendar_jobs: set[tuple[str, str]] = set()
calendar_runner_task: asyncio.Task[None] | None = None
MJD_EPOCH = date(1858, 11, 17)
NAME_RADIUS_ARCSEC = 10
logger = logging.getLogger(__name__)
adss_token = ADSS_SERVICE_TOKEN
adss_login_rejected = False
status_probe_lock = asyncio.Lock()
status_probe_result: dict[str, Any] | None = None
status_probe_at = 0.0
status_totals: dict[str, int] = {}
status_totals_at = float("-inf")
status_totals_task: asyncio.Task[None] | None = None


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    global calendar_runner_task
    calendar_runner_task = asyncio.create_task(run_calendar_refresh_loop())
    yield
    if calendar_runner_task:
        calendar_runner_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await calendar_runner_task


app = FastAPI(title="Arandu Portal", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class ConeSearch(BaseModel):
    ra: float = Field(ge=0, lt=360)
    dec: float = Field(ge=-90, le=90)
    radius_arcsec: float = Field(gt=0, le=7200)
    limit: int = Field(default=100, ge=1, le=500)
    min_points: int | None = Field(default=None, ge=0, le=1_000_000)


class DiscoverySearch(BaseModel):
    query: str = Field(min_length=1, max_length=256)
    limit: int = Field(default=100, ge=1, le=500)


async def adss_bearer_token(client: httpx.AsyncClient, *, force_refresh: bool = False) -> str | None:
    """Return an ADSS token, or None to use ADSS's public, anonymous access."""
    global adss_token, adss_login_rejected
    if adss_token and not force_refresh:
        return adss_token
    adss_token = None
    if adss_login_rejected or not ADSS_SERVICE_USERNAME or not ADSS_SERVICE_PASSWORD:
        return None
    response = await client.post(
        f"{ADSS_BASE_URL}/adss/v1/auth/login",
        data={"username": ADSS_SERVICE_USERNAME, "password": ADSS_SERVICE_PASSWORD},
    )
    if response.status_code in {401, 403}:
        # Portal queries are public, so bad credentials must not take it down.
        # Remember the rejection to avoid a failed login on every query.
        adss_login_rejected = True
        logger.warning("ADSS rejected the service credentials; continuing without a token")
        return None
    if response.status_code >= 400:
        logger.error("ADSS login failed with status %s", response.status_code)
        raise HTTPException(status_code=502, detail="ADSS authentication failed.")
    adss_token = response.json().get("access_token")
    if not adss_token:
        logger.error("ADSS login response did not contain an access token")
        raise HTTPException(status_code=502, detail="ADSS authentication failed.")
    return adss_token


async def adss_rows(query: str) -> list[dict[str, Any]]:
    """Run an allow-listed public portal query through ADSS."""
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            token = await adss_bearer_token(client)
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            result = await client.post(f"{ADSS_BASE_URL}/adss/sync", headers=headers, data={"query": query, "mode": "astroql"})
            if result.status_code == 401 and token:
                token = await adss_bearer_token(client, force_refresh=True)
                result = await client.post(
                    f"{ADSS_BASE_URL}/adss/sync",
                    headers={"Authorization": f"Bearer {token}"} if token else {},
                    data={"query": query, "mode": "astroql"},
                )
        if result.status_code == 400 and "query_timeout" in result.text:
            raise HTTPException(status_code=504, detail="This search took too long. Narrow it with a date or a smaller position radius.")
        result.raise_for_status()
        rows = pq.read_table(BytesIO(result.content)).to_pylist()
        # JavaScript numbers cannot represent the full range of PostgreSQL
        # bigint values.  Keep database identifiers as decimal strings at the
        # API boundary so the browser never rounds them.
        for row in rows:
            for key, value in tuple(row.items()):
                if value is not None and key.endswith("_id"):
                    row[key] = str(value)
        return rows
    except HTTPException:
        raise
    except Exception as exc:
        # ADSS may return a query error, a transient error, or malformed data.
        # Keep the server response private while giving the UI an actionable status.
        logger.exception("ADSS query failed")
        raise HTTPException(status_code=502, detail="ADSS could not complete the data query.") from exc


@app.get("/api/health")
def health():
    return {"status": "ok"}


def date_to_mjd(value: date) -> float:
    """Convert a UTC calendar date to the corresponding MJD boundary."""
    return (value - MJD_EPOCH).days


def mjd_to_date(value: Any) -> date | None:
    """Convert an MJD value to its UTC calendar date."""
    try:
        return MJD_EPOCH + timedelta(days=float(value))
    except (TypeError, ValueError):
        return None


def configured_enrichers() -> dict[str, dict[str, str]]:
    """Describe both fast and late stages configured by the broker."""
    configured: dict[str, dict[str, str]] = {}
    for module in FAST_ENRICHER_CONFIG.split(","):
        module = module.strip()
        if module:
            name = module.rsplit(".", 1)[-1].replace("_", "-")
            configured[name] = {"phase": "fast", "module": module}
    try:
        targets = json.loads(SLOW_ENRICHER_CONFIG)
    except json.JSONDecodeError:
        targets = {}
    if isinstance(targets, dict):
        for target, module in targets.items():
            if isinstance(module, str):
                name = module.rsplit(".", 1)[-1].replace("_", "-")
                name = {"simple-classifier": "simple-transient-classifier", "lightcurve-summary": "lightcurve-summary"}.get(name, target)
                configured[name] = {"phase": "late", "module": module, "target": target}
    return configured


def enricher_report(snapshot: dict[str, Any], has_results: bool) -> list[dict[str, Any]]:
    """List configured enrichers with the activity they reported, if any."""
    reported = dict((snapshot.get("metrics") or {}).get("enricher_plugins") or {})
    report = []
    for name, details in {**configured_enrichers(), **reported}.items():
        metrics = reported.get(name) or {}
        report.append({
            "name": name,
            "phase": metrics.get("phase") or details.get("phase"),
            "version": metrics.get("version"),
            "messages": metrics.get("messages"),
            "last_elapsed_ms": metrics.get("last_elapsed_ms"),
            "reporting": bool(metrics),
            "has_results": has_results,
        })
    return report


def read_monitor_history() -> list[dict[str, Any]]:
    """Read a bounded tail of JSONL monitor samples, skipping an incomplete write."""
    try:
        with MONITOR_HISTORY_PATH.open("r", encoding="utf-8") as history:
            lines = deque(history, maxlen=MONITOR_HISTORY_MAX_SAMPLES)
    except FileNotFoundError:
        raise HTTPException(status_code=503, detail="Monitor history is not available on this server.")
    except OSError as exc:
        logger.exception("Could not read monitor history")
        raise HTTPException(status_code=503, detail="Monitor history could not be read.") from exc

    samples = []
    for line in lines:
        try:
            value = json.loads(line)
            if isinstance(value, dict) and isinstance(value.get("timestamp"), str):
                samples.append(value)
        except json.JSONDecodeError:
            # The writer can be in the middle of its newest JSONL record.
            continue
    return samples


def count_images(alert_ids: list[int]) -> int:
    return sum((CUTOUTS_DIR / str(alert_id) / "difference.fits").is_file() for alert_id in alert_ids)


async def refresh_totals() -> None:
    """Count whole tables rarely: each count takes several seconds."""
    try:
        objects = await adss_rows("SELECT COUNT(*) AS n FROM arandu.dia_object")
        alerts = await adss_rows("SELECT COUNT(*) AS n FROM arandu.alert")
        status_totals.update(objects=int(objects[0]["n"]), alerts=int(alerts[0]["n"]))
    except (HTTPException, IndexError, KeyError, TypeError, ValueError):
        logger.warning("Could not refresh the catalogue totals")


async def run_status_probe() -> dict[str, Any]:
    """Check what visitors depend on: the catalogue and the newest alert images."""
    global status_totals_at, status_totals_task
    activity: dict[str, Any] = {"last_published": None, "last_observed_mjd": None, **status_totals}
    try:
        published, observed, enriched = await asyncio.wait_for(asyncio.gather(
            adss_rows("SELECT TOP 20 a.dia_source_id AS source, a.ingested_at FROM arandu.alert AS a ORDER BY a.ingested_at DESC"),
            adss_rows("SELECT TOP 20 s.dia_source_id AS source, s.midpoint_mjd FROM arandu.dia_source AS s ORDER BY s.midpoint_mjd DESC"),
            adss_rows("SELECT TOP 1 e.enrichment_id FROM arandu.enrichment AS e"),
        ), 20)
    except (HTTPException, TimeoutError):
        return {"catalogue": False, "images_checked": 0, "images_found": 0, "has_enrichments": False, "activity": activity}
    if published:
        activity["last_published"] = published[0]["ingested_at"]
    if observed:
        activity["last_observed_mjd"] = observed[0]["midpoint_mjd"]
    alert_ids = list({int(row["source"]) for row in [*published, *observed]})
    try:
        found = await asyncio.wait_for(asyncio.to_thread(count_images, alert_ids), 10)
    except (OSError, TimeoutError):
        alert_ids, found = [], 0
    if time.monotonic() - status_totals_at > 3600:
        status_totals_at = time.monotonic()
        status_totals_task = asyncio.create_task(refresh_totals())
    return {"catalogue": True, "images_checked": len(alert_ids), "images_found": found, "has_enrichments": bool(enriched), "activity": activity}


async def status_probe() -> dict[str, Any]:
    """Share one probe a minute between all visitors."""
    global status_probe_result, status_probe_at
    async with status_probe_lock:
        if status_probe_result is None or time.monotonic() - status_probe_at > 60:
            status_probe_result = await run_status_probe()
            status_probe_at = time.monotonic()
    return {**status_probe_result, "activity": {**status_probe_result["activity"], **status_totals}}


def monitor_samples() -> list[dict[str, Any]]:
    try:
        return read_monitor_history()
    except HTTPException:
        # The portal's own checks are still useful without the monitor.
        return []


@app.get("/api/status")
async def portal_status():
    samples, probe = await asyncio.gather(asyncio.to_thread(monitor_samples), status_probe())
    enrichers = enricher_report(samples[-1] if samples else {}, probe["has_enrichments"])
    return JSONResponse(content=jsonable_encoder(build_status(samples, probe, enrichers, datetime.now(timezone.utc))), headers={"Cache-Control": "no-store, max-age=0"})


def documentation_file(relative_path: str) -> Path:
    candidate = (DOCS_DIR / relative_path).resolve()
    if not candidate.is_relative_to(DOCS_DIR) or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Documentation file not found.")
    return candidate


@app.get("/api/docs")
def documentation_index():
    if not DOCS_DIR.exists():
        return {"documents": []}
    documents = []
    # docs/order.json lists the reading order; unlisted pages follow by name.
    try:
        order = json.loads((DOCS_DIR / "order.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        order = []
    position = {path: index for index, path in enumerate(order)} if isinstance(order, list) else {}
    files = sorted(DOCS_DIR.rglob("*.md"), key=lambda file: (position.get(file.relative_to(DOCS_DIR).as_posix(), len(position)), file.as_posix()))
    for file in files:
        relative = file.relative_to(DOCS_DIR).as_posix()
        title = next((line.removeprefix("# ").strip() for line in file.read_text(encoding="utf-8").splitlines() if line.startswith("# ")), file.stem.replace("-", " ").title())
        documents.append({"path": relative, "title": title, "section": str(Path(relative).parent) if Path(relative).parent != Path(".") else "General"})
    return JSONResponse(content={"documents": documents}, headers={"Cache-Control": "no-store, max-age=0"})


@app.get("/api/docs/{document_path:path}")
def documentation_page(document_path: str):
    file = documentation_file(document_path)
    if file.suffix.lower() != ".md":
        raise HTTPException(status_code=404, detail="Documentation page not found.")
    return JSONResponse(content={"path": document_path, "markdown": file.read_text(encoding="utf-8")}, headers={"Cache-Control": "no-store, max-age=0"})


@app.get("/api/docs-assets/{asset_path:path}")
def documentation_asset(asset_path: str):
    return FileResponse(documentation_file(asset_path), headers={"Cache-Control": "no-store, max-age=0"})


@app.get("/api/cutouts/{dia_source_id}/{kind}.fits")
def cutout(dia_source_id: int, kind: str):
    """Serve a cutout through the API in both Vite and production deployments."""
    # RAPID calls this image ``reference``; older loader output used
    # ``template``. Accept both names and support either on disk.
    if kind not in {"science", "template", "reference", "difference"}:
        raise HTTPException(status_code=404, detail="Cutout not found.")
    names = [kind]
    if kind in {"template", "reference"}:
        names = ["reference", "template"]
    file = next(
        (
            candidate
            for name in names
            if (candidate := (CUTOUTS_DIR / str(dia_source_id) / f"{name}.fits").resolve()).is_file()
        ),
        None,
    )
    if file is None:
        raise HTTPException(status_code=404, detail="Cutout not found.")
    if not file.is_relative_to(CUTOUTS_DIR) or not file.is_file():
        raise HTTPException(status_code=404, detail="Cutout not found.")
    # Rally cutouts are often FITS tile-compressed binary-table HDUs. Convert
    # those to a plain image HDU because the browser renderer intentionally
    # supports the standard image form only.
    try:
        with fits.open(file, memmap=False) as hdul:
            image = next((hdu.data for hdu in hdul if getattr(hdu, "data", None) is not None and getattr(hdu.data, "ndim", 0) >= 2), None)
            if image is None:
                raise ValueError("FITS file has no image data")
            output = BytesIO()
            fits.PrimaryHDU(data=np.asarray(image)).writeto(output)
            return Response(output.getvalue(), media_type="application/fits", headers={"Cache-Control": "no-store, max-age=0"})
    except (OSError, ValueError) as exc:
        logger.exception("Could not decode FITS cutout %s", file)
        raise HTTPException(status_code=422, detail="Cutout could not be decoded.") from exc


async def refresh_calendar_range(start: date, end: date) -> None:
    """Populate daily totals from each alert's observation midpoint."""
    job = (start.isoformat(), end.isoformat())
    if job in calendar_jobs:
        return
    calendar_jobs.add(job)
    try:
        computed_on = datetime.now(timezone.utc).date().isoformat()
        rows = await adss_rows(f"""
            SELECT s.midpoint_mjd
            FROM arandu.alert AS a
            JOIN arandu.dia_source AS s ON s.dia_source_id = a.dia_source_id
            WHERE s.midpoint_mjd >= {date_to_mjd(start)}
              AND s.midpoint_mjd < {date_to_mjd(end)}
        """)
        counts = {start + timedelta(days=offset): 0 for offset in range((end - start).days)}
        # Count locally because the date is stored as MJD in the updated schema.
        for row in rows:
            day = mjd_to_date(row.get("midpoint_mjd"))
            if day in counts:
                counts[day] += 1
        for day, count in counts.items():
            key = day.isoformat()
            calendar_cache[key] = {
                "computed_on": computed_on,
                "value": {"day": key, "detections": count},
            }
    except (HTTPException, KeyError, TypeError, ValueError):
        # Keep prior completed values if the broker query is temporarily down.
        return
    finally:
        calendar_jobs.discard(job)


async def calendar_detection_count(day: date) -> int:
    """Return the number of alerts observed during one UTC calendar day."""
    rows = await adss_rows(f"""
        SELECT s.midpoint_mjd
        FROM arandu.alert AS a
        JOIN arandu.dia_source AS s ON s.dia_source_id = a.dia_source_id
        WHERE s.midpoint_mjd >= {date_to_mjd(day)}
          AND s.midpoint_mjd < {date_to_mjd(day + timedelta(days=1))}
    """)
    return len(rows)


async def run_calendar_refresh_loop() -> None:
    """Refresh the server-wide calendar cache once per UTC day."""
    while True:
        today = datetime.now(timezone.utc).date()
        try:
            await refresh_calendar_range(today - timedelta(days=CALENDAR_CACHE_LOOKBACK_DAYS), today + timedelta(days=1))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Daily calendar cache refresh failed")
        now = datetime.now(timezone.utc)
        next_run = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        await asyncio.sleep(max((next_run - now).total_seconds(), 1))


@app.get("/api/calendar")
async def calendar(start: date = Query(...), end: date = Query(...)):
    if end <= start or end - start > timedelta(days=370):
        raise HTTPException(status_code=422, detail="Choose a range from one to 370 days.")
    requested_days = [start + timedelta(days=offset) for offset in range((end - start).days)]
    missing = any(day.isoformat() not in calendar_cache for day in requested_days)
    if missing:
        # A browser can arrive before the lifespan task gets its first turn.
        # Start the requested range here so it cannot be mistaken for a
        # completed range and rendered as a page of zeroes.
        asyncio.create_task(refresh_calendar_range(start, end))
    pending = missing
    today = datetime.now(timezone.utc).date()
    days = [calendar_cache.get(day.isoformat(), {"value": {"day": day.isoformat(), "detections": 0}})["value"] for day in requested_days]

    # Today's observations continue arriving after the daily cache is built.
    # Replace only that entry with a live aggregate so the highlighted cell
    # always reflects the current ADSS result.
    if today in requested_days:
        try:
            today_index = requested_days.index(today)
            days[today_index] = {"day": today.isoformat(), "detections": await calendar_detection_count(today)}
        except (HTTPException, KeyError, TypeError, ValueError):
            # An unavailable live query should not take the calendar down; the
            # last completed cache value remains the useful fallback.
            pass

    return {"start": start, "end": end, "pending": pending, "days": days}


def separation_arcsec(ra0: float, dec0: float, ra: float, dec: float) -> float:
    """Haversine distance, which stays accurate for tiny separations."""
    ra0, dec0, ra, dec = np.deg2rad([ra0, dec0, ra, dec])
    half = np.sin((dec - dec0) / 2) ** 2 + np.cos(dec0) * np.cos(dec) * np.sin((ra - ra0) / 2) ** 2
    return float(np.rad2deg(2 * np.arcsin(np.sqrt(min(half, 1.0)))) * 3600)


@app.post("/api/search/cone")
async def cone_search(payload: ConeSearch):
    radius_deg = payload.radius_arcsec / 3600.0
    source_count = "(SELECT COUNT(*) FROM arandu.dia_source AS sc WHERE sc.dia_object_id = o.dia_object_id)"
    points_filter = f"AND {source_count} > {payload.min_points}" if payload.min_points is not None else ""
    result = await adss_rows(f"""
        SELECT TOP {payload.limit} o.dia_object_id, o.ra, o.dec,
               {source_count} AS n_dia_sources,
               o.first_dia_source_mjd AS first_dia_source_mjd_tai,
               o.last_dia_source_mjd AS last_dia_source_mjd_tai
        FROM arandu.dia_object AS o
        WHERE cone(o.ra, o.dec, {payload.ra}, {payload.dec}, {radius_deg})
          {points_filter}
    """)
    # AstroQL's cone predicate stays index-friendly.  Compute display-only
    # angular separations locally so this works across ADSS deployments.
    for item in result:
        item["separation_arcsec"] = separation_arcsec(payload.ra, payload.dec, float(item["ra"]), float(item["dec"]))
    result = await enrich_search_objects(result)
    result.sort(key=lambda item: item["separation_arcsec"])
    response: dict[str, Any] = {"objects": result}
    if payload.min_points is not None:
        response["description"] = f"Cone search with more than {payload.min_points} points"
    return response


def object_ids_from_rows(rows: list[dict[str, Any]]) -> list[int]:
    """Keep source-query object ids in their time-ranked order."""
    return list(dict.fromkeys(int(row["dia_object_id"]) for row in rows if row.get("dia_object_id") is not None))


async def objects_by_ids(object_ids: list[int]) -> list[dict[str, Any]]:
    if not object_ids:
        return []
    identifiers = ", ".join(str(item) for item in object_ids)
    rows = await adss_rows(f"""
        SELECT o.dia_object_id, o.ra, o.dec,
               (SELECT COUNT(*) FROM arandu.dia_source AS sc WHERE sc.dia_object_id = o.dia_object_id) AS n_dia_sources,
               first_dia_source_mjd AS first_dia_source_mjd_tai,
               last_dia_source_mjd AS last_dia_source_mjd_tai
        FROM arandu.dia_object AS o WHERE o.dia_object_id IN ({identifiers})
    """)
    by_id = {int(row["dia_object_id"]): row for row in rows}
    return await enrich_search_objects([by_id[item] for item in object_ids if item in by_id])


async def enrich_search_objects(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach the latest alert epoch and Arandu publication time to result rows."""
    object_ids = [int(item["dia_object_id"]) for item in objects if item.get("dia_object_id") is not None]
    if not object_ids:
        return objects
    identifiers = ", ".join(str(item) for item in object_ids)
    alert_rows = await adss_rows(f"""
        SELECT s.dia_object_id, s.dia_source_id,
               s.midpoint_mjd AS midpoint_mjd_tai, a.ingested_at
        FROM arandu.dia_source AS s
        JOIN arandu.alert AS a ON a.dia_source_id = s.dia_source_id
        WHERE s.dia_object_id IN ({identifiers}) AND a.ingested_at IS NOT NULL
        ORDER BY a.ingested_at DESC
    """)
    latest_by_object: dict[int, dict[str, Any]] = {}
    for row in alert_rows:
        object_id = int(row["dia_object_id"])
        if object_id not in latest_by_object:
            latest_by_object[object_id] = row
    for item in objects:
        latest = latest_by_object.get(int(item["dia_object_id"]))
        if latest:
            item["last_alert_dia_source_id"] = latest.get("dia_source_id")
            item["last_alert_mjd_tai"] = latest.get("midpoint_mjd_tai")
            item["last_published_at"] = latest.get("ingested_at")
    return objects


@app.post("/api/search/discovery")
async def discovery_search(payload: DiscoverySearch):
    """Search objects through a concise, allow-listed discovery language."""
    try:
        search = parse_discovery(payload.query, payload.limit)
    except QueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    description = " · ".join(search.description)
    if search.object_id is not None:
        return {"objects": await objects_by_ids([search.object_id]), "description": description, "filtered": False}
    if search.newest_only:
        # Reading the newest detections by index avoids grouping the whole table.
        rows = await adss_rows(f"""
            SELECT TOP {search.limit} dia_object_id FROM arandu.dia_source
            ORDER BY midpoint_mjd DESC
        """)
        return {"objects": await objects_by_ids(object_ids_from_rows(rows)), "description": f"newest {search.limit} detections", "filtered": False}

    rows = await adss_rows(search.sql())
    matches = {int(row["dia_object_id"]): row for row in rows if row.get("dia_object_id") is not None}
    objects = await objects_by_ids(list(matches))
    for item in objects:
        match = matches[int(item["dia_object_id"])]
        item["matched_mjd_tai"] = match["matched_mjd"]
        if search.cone:
            item["separation_arcsec"] = float(match["separation_deg"]) * 3600
    return {"objects": objects, "description": description, "filtered": bool(search.filters.keys() - {"last"})}


@app.get("/api/names/resolve")
async def resolve_name(name: str = Query(min_length=2, max_length=80)):
    """Find a name in stored alerts and outside services, then the Arandu objects there."""
    cleaned = clean_name(name)
    if cleaned is None:
        raise HTTPException(status_code=422, detail="Names use letters, numbers, spaces, and + - . * [ ] ( ) ' /")
    alert_rows, outside = await asyncio.gather(
        adss_rows(f"""
            SELECT TOP 500 s.dia_object_id, s.midpoint_mjd, a.ned_matches, a.lvs_matches, a.ss_matches
            FROM arandu.alert AS a JOIN arandu.dia_source AS s ON s.dia_source_id = a.dia_source_id
            WHERE {alert_name_condition(cleaned)} AND s.dia_object_id IS NOT NULL
        """),
        resolve_outside(cleaned),
    )
    separations: dict[int, float] = {}
    listed = []
    for row in alert_rows:
        found = alert_targets(row, cleaned)
        listed += found
        distances = [item["separation_arcsec"] for item in found if item["separation_arcsec"] is not None]
        object_id = int(row["dia_object_id"])
        separations[object_id] = min([separations.get(object_id, float("inf")), *distances])

    # An alert's catalogue entry repeats what SIMBAD or NED return for the name.
    known = [{**item, "separation_arcsec": None} for item in nearest_by_name(listed)]
    outside_names = {(item["source"], item["name"]) for item in outside["targets"]}
    targets = [*outside["targets"], *(item for item in known if (item["source"], item["name"]) not in outside_names)]
    moving = any(item["source"] == "Solar System" for item in known)
    place = next((item for item in targets if item["ra"] is not None and item["dec"] is not None), None)
    if place and not moving:
        search = parse_discovery(f"{place['ra'] % 360:.7f} {place['dec']:.7f} {NAME_RADIUS_ARCSEC}", 100)
        for row in await adss_rows(search.sql()):
            object_id = int(row["dia_object_id"])
            separations[object_id] = min(separations.get(object_id, float("inf")), float(row["separation_deg"]) * 3600)
    ordered = sorted(separations, key=separations.__getitem__)[:100]
    objects = await objects_by_ids(ordered)
    for item in objects:
        distance = separations[int(item["dia_object_id"])]
        item["separation_arcsec"] = distance if np.isfinite(distance) else None
    return {"name": cleaned, "targets": targets, "unavailable": outside["unavailable"], "radius_arcsec": NAME_RADIUS_ARCSEC, "moving": moving, "objects": objects}


@app.get("/api/objects/{object_id}/names")
async def object_names(object_id: int):
    """List names near an object, from its alerts and from outside surveys."""
    rows = await adss_rows(f"""
        SELECT TOP 100 s.ra, s.dec, a.ned_matches, a.lvs_matches, a.ss_matches
        FROM arandu.dia_source AS s JOIN arandu.alert AS a ON a.dia_source_id = s.dia_source_id
        WHERE s.dia_object_id = {object_id} ORDER BY s.midpoint_mjd DESC
    """)
    if not rows:
        return {"names": [], "unavailable": []}
    ra, dec = float(rows[0]["ra"]), float(rows[0]["dec"])
    outside = await names_at(ra, dec)
    names = [item for row in rows for item in alert_targets(row)]
    for item in outside["targets"]:
        distance = separation_arcsec(ra, dec, item["ra"], item["dec"]) if item["ra"] is not None and item["dec"] is not None else None
        names.append({**item, "separation_arcsec": distance})
    return {"names": nearest_by_name(names)[:30], "unavailable": outside["unavailable"]}


@app.get("/api/objects/{object_id}")
async def object_detail(object_id: int):
    object_rows = await adss_rows(f"SELECT * FROM arandu.dia_object WHERE dia_object_id = {object_id}")
    if not object_rows:
        raise HTTPException(status_code=404, detail="Object not found.")
    source_rows = await adss_rows(f"""
        SELECT TOP 10000 s.dia_source_id, s.midpoint_mjd AS midpoint_mjd_tai, s.ra, s.dec, s.band,
               s.psf_flux, s.psf_flux_err, s.snr, s.reliability, a.ingested_at AS published_at,
               a.cutout_science, a.cutout_reference AS cutout_template, a.cutout_difference
        FROM arandu.dia_source s LEFT JOIN arandu.alert a ON a.dia_source_id = s.dia_source_id
        WHERE s.dia_object_id = {object_id} ORDER BY s.midpoint_mjd
    """)
    enrichment_rows = await adss_rows(f"""
        SELECT e.enrichment_id, e.dia_source_id, e.enricher_name, e.version,
               e.value, e.additionals, e.enriched_at
        FROM arandu.enrichment e JOIN arandu.dia_source s USING (dia_source_id)
        WHERE s.dia_object_id = {object_id}
        ORDER BY e.enriched_at DESC
    """)
    return {"object": object_rows[0], "sources": source_rows, "enrichments": enrichment_rows}
