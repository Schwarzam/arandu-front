"""Turn monitor samples and the portal's own checks into one honest status.

A check that could not be made is "unknown". It is never shown as an outage.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

WINDOW = timedelta(hours=24)
BUCKET = timedelta(minutes=30)
# Samples normally arrive every minute, with occasional gaps of up to 6 minutes.
STALE_AFTER = timedelta(minutes=10)

QUEUES = {
    "intake": ("raw_stream", "Alert intake", "Receives alerts from RAPID"),
    "processing": ("ingest_stream", "Processing", "Enriches alerts and saves them to the catalogue"),
    "delivery": ("delivery_stream", "Delivery", "Sends alerts to live subscribers"),
}


def parse_time(value: Any) -> datetime | None:
    try:
        result = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo else result.replace(tzinfo=timezone.utc)


def queue_ok(sample: dict[str, Any], stream: str) -> bool | None:
    value = sample.get(stream)
    if not isinstance(value, dict):
        return None
    # Redis answered: a stream that does not exist yet is just an empty queue.
    return value.get("ok") is True or "no such key" in str(value.get("error"))


def catalogue_ok(sample: dict[str, Any]) -> bool | None:
    value = sample.get("postgres")
    if not isinstance(value, dict):
        return None
    if value.get("ok") is True:
        return True
    # The monitor lost its own connection, which says nothing about the database.
    return None if "already closed" in str(value.get("error")) else False


def timeline(samples: list[tuple[datetime, dict[str, Any]]], check: Any, start: datetime) -> dict[str, Any]:
    """Summarise checks into fixed time slots, so gaps stay visible as gaps."""
    count = int(WINDOW / BUCKET)
    slots: list[list[bool]] = [[] for _ in range(count)]
    for moment, sample in samples:
        index = int((moment - start) / BUCKET)
        result = check(sample)
        if 0 <= index < count and result is not None:
            slots[index].append(result)
    known = [result for slot in slots for result in slot]
    return {
        "slots": ["unknown" if not slot else "up" if all(slot) else "partial" if any(slot) else "down" for slot in slots],
        "uptime": sum(known) / len(known) if known else None,
    }


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def build_status(samples: list[dict[str, Any]], probe: dict[str, Any], enrichers: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    timed = sorted(((moment, sample) for sample in samples if (moment := parse_time(sample.get("timestamp")))), key=lambda item: item[0])
    slot = BUCKET.total_seconds()
    end = datetime.fromtimestamp((now.timestamp() // slot + 1) * slot, timezone.utc)
    start = end - WINDOW
    recent = [item for item in timed if item[0] >= start]
    updated, latest = timed[-1] if timed else (None, {})
    fresh = updated is not None and now - updated <= STALE_AFTER

    services = []
    for key, (stream, name, purpose) in QUEUES.items():
        ok = queue_ok(latest, stream) if fresh else None
        waiting = int((latest.get(stream) or {}).get("length") or 0)
        detail = "The monitor has not reported recently." if ok is None else "The queue is not reachable." if not ok else f"{plural(waiting, 'alert')} waiting." if waiting else "Ready. Nothing is waiting."
        services.append({"key": key, "name": name, "purpose": purpose, "state": "unknown" if ok is None else "operational" if ok else "down", "detail": detail, **timeline(recent, lambda sample, stream=stream: queue_ok(sample, stream), start)})

    history = timeline(recent, catalogue_ok, start)
    reachable = probe["catalogue"]
    services.append({
        "key": "catalogue", "name": "Catalogue", "purpose": "Answers searches and object pages",
        "state": "operational" if reachable else "down",
        "detail": "Answering searches now." if reachable else "Searches are not working right now.",
        **history,
        "note": None if "unknown" not in history["slots"] else "The monitor could not check it in the last 24 hours." if history["uptime"] is None else "The monitor missed part of the last 24 hours.",
    })

    checked, found = probe["images_checked"], probe["images_found"]
    if not checked:
        state, detail = "unknown", "Images could not be checked."
    elif found == checked:
        state, detail = "operational", f"All {checked} recent alerts checked have images."
    elif found:
        state, detail = "degraded", f"{found} of {checked} recent alerts checked have images."
    else:
        state, detail = "down", f"None of the {checked} recent alerts checked have images."
    services.append({"key": "images", "name": "Images", "purpose": "Serves alert cutouts", "state": state, "detail": detail, "slots": None, "uptime": None})

    troubled = [service["name"].lower() for service in services if service["state"] in {"down", "degraded"}]
    unknown = [service for service in services if service["state"] == "unknown"]
    if not reachable:
        overall, summary = "down", "Search is not available"
    elif troubled:
        overall, summary = "degraded", f"Search works, with a problem in {' and '.join(troubled)}"
    elif unknown:
        overall, summary = "unknown", "Search works, but some services could not be checked"
    else:
        overall, summary = "operational", "Everything is working"

    count = int(WINDOW / BUCKET)
    queues = {key: [None] * count for key in QUEUES}
    for moment, sample in recent:
        index = int((moment - start) / BUCKET)
        for key, (stream, *_) in QUEUES.items():
            if 0 <= index < count and queue_ok(sample, stream):
                queues[key][index] = max(queues[key][index] or 0, int(sample[stream].get("length") or 0))

    return {
        "checked_at": now.isoformat(),
        "overall": overall,
        "summary": summary,
        "monitor": {"updated_at": updated.isoformat() if updated else None, "fresh": fresh},
        "window": {"start": start.isoformat(), "slot_minutes": int(slot / 60)},
        "services": services,
        "queues": queues,
        "activity": probe["activity"],
        "enrichers": enrichers,
    }
