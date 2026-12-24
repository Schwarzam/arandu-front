"""Names from other astronomy services, and names already attached to alerts.

Only fixed hosts are contacted. A service that fails is reported by name so the
portal can keep working without it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree

import httpx

SESAME_URL = "https://cds.unistra.fr/cgi-bin/nph-sesame/-ox/SNV"
FINK_URL = "https://api.ztf.fink-portal.org/api/v1/resolver"
ALERCE_URL = "https://api.alerce.online/ztf/v1/objects/"
SESAME = "SIMBAD and NED"
TNS = "TNS via Fink"
ZTF = "ZTF via ALeRCE"
TIMEOUT_SECONDS = 12
CACHE_SECONDS = 24 * 3600
CACHE_ENTRIES = 2000

NAME_PATTERN = re.compile(r"(?=.*[A-Za-z])[\w +\-.*\[\]()'/]{2,80}", re.ASCII)
TNS_NAME = re.compile(r"(?:(?:AT|SN)\s*)?(\d{4}(?:[A-Z]|[a-z]{2,5}))", re.IGNORECASE)
ZTF_NAME = re.compile(r"ZTF\d{2}[a-z]{7}", re.IGNORECASE)
SURVEY_NAME = re.compile(r"(?:ZTF|ATLAS|Gaia|PS|ASASSN|BGEM|GOTO|WFST|MASTER)[-\w. +]*\d[-\w. +]*", re.IGNORECASE)

logger = logging.getLogger(__name__)
cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
# Protect the outside services from bursts of portal traffic.
outside_requests = asyncio.Semaphore(8)

Target = dict[str, Any]


def clean_name(name: str) -> str | None:
    name = " ".join(name.split())
    return name if NAME_PATTERN.fullmatch(name) else None


def number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def target(source: str, name: str, *, kind: Any = None, redshift: Any = None, ra: Any = None, dec: Any = None, separation: Any = None) -> Target:
    short = quote(name, safe="")
    url = None
    if source == TNS:
        url = f"https://www.wis-tns.org/object/{quote(re.sub(r'^(AT|SN) ?', '', name), safe='')}"
    elif source == ZTF:
        url = f"https://alerce.online/object/{short}"
    elif source == "SIMBAD":
        url = f"https://simbad.cds.unistra.fr/simbad/sim-id?Ident={short}"
    elif source.startswith("NED"):
        url = f"https://ned.ipac.caltech.edu/byname?objname={short}"
    elif source == "Solar System":
        url = f"https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html#/?sstr={short}"
    return {"source": source, "name": name, "type": str(kind) if kind else None, "redshift": number(redshift), "ra": number(ra), "dec": number(dec), "separation_arcsec": number(separation), "url": url}


def parse_sesame(xml: str) -> list[Target]:
    """Prefer SIMBAD and NED; VizieR only repeats names from catalogue tables."""
    found = []
    for resolver in ElementTree.fromstring(xml).iter("Resolver"):
        label = resolver.get("name", "")
        source = "SIMBAD" if "Simbad" in label else "NED" if "NED" in label else "VizieR"
        ra, dec = number(resolver.findtext("jradeg")), number(resolver.findtext("jdedeg"))
        name = " ".join((resolver.findtext("oname") or "").split()).removeprefix("NAME ")
        if name and ra is not None and dec is not None:
            found.append(target(source, name, kind=resolver.findtext("otype"), redshift=resolver.findtext("z/v"), ra=ra, dec=dec))
    return [item for item in found if item["source"] != "VizieR"] or found[:1]


def parse_fink(rows: Any) -> list[Target]:
    found: dict[str, Target] = {}
    for row in rows if isinstance(rows, list) else []:
        name = row.get("d:fullname")
        if name:
            found.setdefault(name, target(TNS, name, kind=row.get("d:type") if row.get("d:type") not in {"nan", "None"} else None, redshift=row.get("d:redshift"), ra=row.get("d:ra"), dec=row.get("d:declination")))
    return list(found.values())


async def ask_sesame(client: httpx.AsyncClient, name: str) -> list[Target]:
    response = await client.get(f"{SESAME_URL}?{quote(name, safe='')}")
    response.raise_for_status()
    return parse_sesame(response.text)


async def ask_fink(client: httpx.AsyncClient, name: str, *, survey: bool) -> list[Target]:
    response = await client.post(FINK_URL, json={"resolver": "tns", "name": name, "reverse": survey})
    response.raise_for_status()
    return parse_fink(response.json())


async def ask_tns_name(client: httpx.AsyncClient, name: str) -> list[Target]:
    match = TNS_NAME.fullmatch(name)
    if match:
        suffix = match.group(1)
        suffix = suffix[:4] + (suffix[4:].upper() if len(suffix) == 5 else suffix[4:].lower())
        for prefix in ("SN", "AT"):
            found = await ask_fink(client, f"{prefix} {suffix}", survey=False)
            if found:
                return found
        return []
    return await ask_fink(client, name, survey=True)


async def ask_alerce_name(client: httpx.AsyncClient, name: str) -> list[Target]:
    response = await client.get(f"{ALERCE_URL}ZTF{name[3:].lower()}")
    if response.status_code == 404:
        return []
    response.raise_for_status()
    item = response.json()
    return [target(ZTF, item["oid"], ra=item.get("meanra"), dec=item.get("meandec"))]


async def ask_position(client: httpx.AsyncClient, ra: float, dec: float, radius_arcsec: float) -> tuple[list[Target], bool]:
    """Find ZTF objects at a position, then the TNS names reported for them."""
    response = await client.get(ALERCE_URL, params={"ra": ra, "dec": dec, "radius": radius_arcsec, "page_size": 5})
    response.raise_for_status()
    ztf = [target(ZTF, item["oid"], ra=item.get("meanra"), dec=item.get("meandec")) for item in response.json().get("items", [])]
    reported = await asyncio.gather(*(ask_fink(client, item["name"], survey=True) for item in ztf[:3]), return_exceptions=True)
    names = {item["name"]: item for result in reported if isinstance(result, list) for item in result}
    return [*names.values(), *ztf], not any(isinstance(result, BaseException) for result in reported)


async def collect(kind: str, key: str, requests: dict[str, Awaitable[Any]]) -> dict[str, Any]:
    """Run requests together. Only complete answers are cached."""
    async def run(service: str, request: Awaitable[Any]) -> tuple[str, Any]:
        try:
            async with outside_requests:
                return service, await asyncio.wait_for(request, TIMEOUT_SECONDS)
        except Exception as exc:  # Any outside failure only hides that service.
            logger.warning("%s lookup failed: %s", service, type(exc).__name__)
            return service, None

    targets: list[Target] = []
    unavailable: list[str] = []
    for service, result in await asyncio.gather(*(run(*item) for item in requests.items())):
        complete = result is not None
        if isinstance(result, tuple):
            result, complete = result
        targets += result or []
        if not complete:
            unavailable.append(service if service != ZTF or result is None else TNS)
    answer = {"targets": targets, "unavailable": unavailable}
    if not unavailable:
        if len(cache) >= CACHE_ENTRIES:
            cache.pop(next(iter(cache)))
        cache[(kind, key)] = (time.monotonic(), answer)
    return answer


def cached(kind: str, key: str) -> dict[str, Any] | None:
    entry = cache.get((kind, key))
    return entry[1] if entry and time.monotonic() - entry[0] < CACHE_SECONDS else None


async def resolve_outside(name: str) -> dict[str, Any]:
    key = name.lower()
    if answer := cached("name", key):
        return answer
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=True) as client:
        requests: dict[str, Awaitable[Any]] = {}
        if TNS_NAME.fullmatch(name) or SURVEY_NAME.fullmatch(name):
            requests[TNS] = ask_tns_name(client, name)
        requests[SESAME] = ask_sesame(client, name)
        if ZTF_NAME.fullmatch(name):
            requests[ZTF] = ask_alerce_name(client, name)
        return await collect("name", key, requests)


async def names_at(ra: float, dec: float, radius_arcsec: float = 3) -> dict[str, Any]:
    key = f"{ra:.5f},{dec:.5f},{radius_arcsec:g}"
    if answer := cached("position", key):
        return answer
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=True) as client:
        return await collect("position", key, {ZTF: ask_position(client, ra, dec, radius_arcsec)})


# Names that RAPID already attached to each alert.
MATCH_NAMES = {"ned_matches": ("NED", "prefName"), "lvs_matches": ("NED-LVS", "prefName"), "ss_matches": ("Solar System", "designation")}


def alert_name_condition(name: str) -> str:
    """SQL for alerts that list this exact name. The name must come from clean_name."""
    conditions = []
    for column, (_, key) in MATCH_NAMES.items():
        for spelling in dict.fromkeys((name, name.upper())):
            value = json.dumps([{key: spelling}]).replace("'", "''")
            conditions.append(f"a.{column} @> '{value}'")
    return "(" + " OR ".join(conditions) + ")"


def alert_targets(row: dict[str, Any], name: str | None = None) -> list[Target]:
    found = []
    for column, (source, key) in MATCH_NAMES.items():
        for match in row.get(column) or []:
            label = match.get(key)
            if label and (name is None or label.lower() == name.lower()):
                found.append(target(source, label, kind=match.get("type"), redshift=match.get("z"), ra=match.get("ra"), dec=match.get("dec"), separation=match.get("sep")))
    return found


def nearest_by_name(targets: list[Target]) -> list[Target]:
    """Keep the closest entry for each source and name, nearest first."""
    best: dict[tuple[str, str], Target] = {}
    distance = lambda item: item["separation_arcsec"] if item["separation_arcsec"] is not None else float("inf")
    for item in targets:
        key = (item["source"], item["name"])
        if key not in best or distance(item) < distance(best[key]):
            best[key] = item
    return sorted(best.values(), key=distance)
