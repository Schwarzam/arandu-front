from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
from collections import deque
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import pyarrow.parquet as pq
from pydantic import BaseModel, Field

ADSS_BASE_URL = os.getenv("ADSS_BASE_URL", "https://ai-scope.cbpf.br").rstrip("/")
ORIGINS = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if x.strip()]
DOCS_DIR = Path(os.getenv("DOCS_DIR", "docs")).resolve()
CALENDAR_CACHE_LOOKBACK_DAYS = int(os.getenv("CALENDAR_CACHE_LOOKBACK_DAYS", "370"))
# Local development reads the monitor directly from the host. Docker Compose
# overrides this with its read-only /monitor-data bind mount.
MONITOR_HISTORY_PATH = Path(os.getenv("MONITOR_HISTORY_PATH", "/home/schwarz/arandu/data/monitor-history.jsonl"))
MONITOR_HISTORY_MAX_SAMPLES = max(1, int(os.getenv("MONITOR_HISTORY_MAX_SAMPLES", "1440")))
CUTOUTS_DIR = Path(os.getenv("CUTOUTS_DIR", "/mnt/data/arandu/cutouts")).resolve()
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
logger = logging.getLogger(__name__)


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


class DiscoverySearch(BaseModel):
    query: str = Field(min_length=1, max_length=256)
    limit: int = Field(default=100, ge=1, le=500)


async def adss_rows(query: str) -> list[dict[str, Any]]:
    """Run an allow-listed public portal query through ADSS."""
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            result = await client.post(
                f"{ADSS_BASE_URL}/adss/sync",
                data={"query": query, "mode": "astroql"},
            )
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
        raise HTTPException(status_code=502, detail="ADSS could not complete the data query.") from exc


@app.get("/api/health")
def health():
    return {"status": "ok"}


def monitor_ok(snapshot: dict[str, Any]) -> bool:
    """Return whether every primary dependency reported healthy in a sample."""
    return all(
        snapshot.get(name, {}).get("exists") is True if name == "cutouts"
        else snapshot.get(name, {}).get("ok") is True
        for name in ("raw_stream", "ingest_stream", "postgres", "cutouts")
    )


def monitor_is_fresh(snapshot: dict[str, Any]) -> bool:
    try:
        timestamp = datetime.fromisoformat(snapshot["timestamp"].replace("Z", "+00:00"))
        return datetime.now(timezone.utc) - timestamp <= timedelta(minutes=3)
    except (KeyError, TypeError, ValueError):
        return False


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


def enrich_status(snapshot: dict[str, Any]) -> dict[str, Any]:
    metrics = dict(snapshot.get("metrics") or {})
    plugins = dict(metrics.get("enricher_plugins") or {})
    configured = configured_enrichers()
    for name, details in configured.items():
        plugins.setdefault(name, {**details, "status": "configured"})
    metrics["enricher_plugins"] = plugins
    return metrics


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


@app.get("/api/status")
def monitor_status():
    samples = read_monitor_history()
    if not samples:
        raise HTTPException(status_code=503, detail="Monitor history does not contain any valid samples yet.")

    latest = dict(samples[-1])
    latest["metrics"] = enrich_status(latest)
    history = [
        {
            "timestamp": sample["timestamp"],
            "services": {
                "alerts": sample.get("raw_stream", {}).get("ok") is True,
                "processing": sample.get("ingest_stream", {}).get("ok") is True,
                "catalog": sample.get("postgres", {}).get("ok") is True,
                "cutouts": sample.get("cutouts", {}).get("exists") is True,
                "delivery": sample.get("delivery_stream", {}).get("ok") is True,
            },
            "queue": {
                "alerts": sample.get("raw_stream", {}).get("length", 0),
                "processing": sample.get("ingest_stream", {}).get("length", 0),
                "delivery": sample.get("delivery_stream", {}).get("length", 0),
            },
        }
        for sample in samples
    ]
    return JSONResponse(content={
        "latest": latest,
        "history": history,
        "sample_count": len(samples),
        "all_services_healthy": monitor_ok(latest) and monitor_is_fresh(latest),
        "monitor_stale": not monitor_is_fresh(latest),
    }, headers={"Cache-Control": "no-store, max-age=0"})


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
    for file in sorted(DOCS_DIR.rglob("*.md")):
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
    if kind not in {"science", "template", "difference"}:
        raise HTTPException(status_code=404, detail="Cutout not found.")
    file = (CUTOUTS_DIR / str(dia_source_id) / f"{kind}.fits").resolve()
    if not file.is_relative_to(CUTOUTS_DIR) or not file.is_file():
        raise HTTPException(status_code=404, detail="Cutout not found.")
    return FileResponse(file, media_type="application/fits", headers={"Cache-Control": "no-store, max-age=0"})


async def refresh_calendar_range(start: date, end: date) -> None:
    """Populate daily totals from the broker's alert ingestion timestamp."""
    job = (start.isoformat(), end.isoformat())
    if job in calendar_jobs:
        return
    calendar_jobs.add(job)
    try:
        computed_on = datetime.now(timezone.utc).date().isoformat()
        start_timestamp = datetime.combine(start, datetime.min.time(), timezone.utc).isoformat()
        end_timestamp = datetime.combine(end, datetime.min.time(), timezone.utc).isoformat()
        rows = await adss_rows(f"""
            SELECT DATE_TRUNC('day', ingested_at) AS day, COUNT(*) AS detections
            FROM arandu.alert
            WHERE ingested_at >= '{start_timestamp}'
              AND ingested_at < '{end_timestamp}'
            GROUP BY DATE_TRUNC('day', ingested_at)
        """)
        counts = {start + timedelta(days=offset): 0 for offset in range((end - start).days)}
        for row in rows:
            value = row.get("day")
            if isinstance(value, datetime):
                day = value.astimezone(timezone.utc).date() if value.tzinfo else value.date()
            else:
                day = datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
            if day in counts:
                counts[day] = int(row.get("detections") or 0)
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
    """Return the number of alerts ingested during one UTC calendar day."""
    start_timestamp = datetime.combine(day, datetime.min.time(), timezone.utc).isoformat()
    end_timestamp = datetime.combine(day + timedelta(days=1), datetime.min.time(), timezone.utc).isoformat()
    rows = await adss_rows(f"""
        SELECT COUNT(*) AS detections
        FROM arandu.alert
        WHERE ingested_at >= '{start_timestamp}'
          AND ingested_at < '{end_timestamp}'
    """)
    return int(rows[0].get("detections") or 0) if rows else 0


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


@app.post("/api/search/cone")
async def cone_search(payload: ConeSearch):
    radius_deg = payload.radius_arcsec / 3600.0
    result = await adss_rows(f"""
        SELECT TOP {payload.limit} o.dia_object_id, o.ra, o.dec, o.n_dia_sources,
               o.first_dia_source_mjd_tai, o.last_dia_source_mjd_tai
        FROM arandu.dia_object AS o
        WHERE cone(o.ra, o.dec, {payload.ra}, {payload.dec}, {radius_deg})
    """)
    # AstroQL's cone predicate stays index-friendly.  Compute display-only
    # angular separations locally so this works across ADSS deployments.
    ra0, dec0 = np.deg2rad([payload.ra, payload.dec])
    for item in result:
        ra, dec = np.deg2rad([float(item["ra"]), float(item["dec"])])
        cosine = np.sin(dec0) * np.sin(dec) + np.cos(dec0) * np.cos(dec) * np.cos(ra - ra0)
        item["separation_arcsec"] = float(np.rad2deg(np.arccos(np.clip(cosine, -1, 1))) * 3600)
    result = await enrich_search_objects(result)
    result.sort(key=lambda item: item["separation_arcsec"])
    return {"objects": result}


def object_ids_from_rows(rows: list[dict[str, Any]]) -> list[int]:
    """Keep source-query object ids in their time-ranked order."""
    return list(dict.fromkeys(int(row["dia_object_id"]) for row in rows if row.get("dia_object_id") is not None))


def enrichment_label(value: Any) -> str | None:
    if isinstance(value, dict) and value.get("label") is not None:
        return str(value["label"])
    return None


async def objects_by_ids(object_ids: list[int]) -> list[dict[str, Any]]:
    if not object_ids:
        return []
    identifiers = ", ".join(str(item) for item in object_ids)
    rows = await adss_rows(f"""
        SELECT dia_object_id, ra, dec, n_dia_sources, first_dia_source_mjd_tai, last_dia_source_mjd_tai
        FROM arandu.dia_object WHERE dia_object_id IN ({identifiers})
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
        SELECT s.dia_object_id, s.dia_source_id, s.midpoint_mjd_tai, a.ingested_at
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
    query = payload.query.strip()
    cone_match = re.fullmatch(r"(?:cone:\s*)?([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?", query, flags=re.IGNORECASE)
    if cone_match:
        ra, dec, radius, divisor = (float(value) if value is not None else None for value in cone_match.groups())
        radius_arcsec = radius / (divisor or 1)
        if not 0 <= ra < 360 or not -90 <= dec <= 90 or not 0 < radius_arcsec <= 7200:
            raise HTTPException(status_code=422, detail="Use RA 0–360, Dec −90–90, and a radius up to 7200 arcsec.")
        return await cone_search(ConeSearch(ra=ra, dec=dec, radius_arcsec=radius_arcsec, limit=payload.limit))

    directive_pattern = re.compile(r"(classification|last)\s*:\s*([A-Za-z0-9_.-]+)", flags=re.IGNORECASE)
    directives = {match.group(1).lower(): match.group(2) for match in directive_pattern.finditer(query)}
    if directives and not directive_pattern.sub("", query).strip():
        if len(directives) != len(list(directive_pattern.finditer(query))):
            raise HTTPException(status_code=422, detail="Use each search filter at most once.")
        last_value = directives.get("last")
        if last_value is not None and not last_value.isdecimal():
            raise HTTPException(status_code=422, detail="The number after last: must be an integer.")
        count = min(int(last_value) if last_value is not None else payload.limit, payload.limit)
        if count < 1:
            raise HTTPException(status_code=422, detail="The number after last: must be at least one.")
        classification = directives.get("classification")
        if not classification:
            rows = await adss_rows(f"""
                SELECT TOP {count} dia_object_id FROM arandu.dia_source
                ORDER BY midpoint_mjd_tai DESC
            """)
            return {"objects": await objects_by_ids(object_ids_from_rows(rows)), "description": f"Newest {count} detections"}
        rows = await adss_rows(f"""
            SELECT TOP {count * 40} s.dia_object_id, e.value
            FROM arandu.enrichment e JOIN arandu.dia_source s USING (dia_source_id)
            ORDER BY s.midpoint_mjd_tai DESC
        """)
        matched_rows = [row for row in rows if enrichment_label(row.get("value")) == classification]
        description = f"Objects classified as {classification}"
        if "last" in directives:
            description = f"Newest {count} matching observations · {description}"
        result_rows = matched_rows[:count] if "last" in directives else matched_rows
        return {"objects": await objects_by_ids(object_ids_from_rows(result_rows)[:payload.limit]), "description": description}

    raise HTTPException(status_code=422, detail="Try a cone such as 0.1 0.1 10/3600, classification:<label>, or last:<count>.")


@app.get("/api/objects/{object_id}")
async def object_detail(object_id: int):
    object_rows = await adss_rows(f"SELECT * FROM arandu.dia_object WHERE dia_object_id = {object_id}")
    if not object_rows:
        raise HTTPException(status_code=404, detail="Object not found.")
    source_rows = await adss_rows(f"""
        SELECT TOP 10000 s.dia_source_id, s.midpoint_mjd_tai, s.ra, s.dec, s.band,
               s.psf_flux, s.psf_flux_err, s.snr, s.reliability, a.ingested_at AS published_at,
               a.cutout_science, a.cutout_template, a.cutout_difference
        FROM arandu.dia_source s LEFT JOIN arandu.alert a ON a.dia_source_id = s.dia_source_id
        WHERE s.dia_object_id = {object_id} ORDER BY s.midpoint_mjd_tai
    """)
    enrichment_rows = await adss_rows(f"""
        SELECT e.enrichment_id, e.dia_source_id, e.enricher_name, e.version,
               e.value, e.additionals, e.enriched_at
        FROM arandu.enrichment e JOIN arandu.dia_source s USING (dia_source_id)
        WHERE s.dia_object_id = {object_id}
        ORDER BY e.enriched_at DESC
    """)
    return {"object": object_rows[0], "sources": source_rows, "enrichments": enrichment_rows}
