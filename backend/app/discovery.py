"""The portal's discovery language: validated filters and the SQL they become.

Every value that reaches SQL is a parsed number, a date, or a member of a fixed
set, apart from classification labels, which are limited to safe characters.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

MJD_EPOCH = datetime(1858, 11, 17, tzinfo=timezone.utc)
BANDS = ("F062", "F087", "F106", "F129", "F146", "F158", "F184", "F213")
MATCH_COLUMNS = {
    "solar-system": "ss_matches",
    "gaia": "gaia_matches",
    "ned": "ned_matches",
    "star": "ref_star_matches",
    "galaxy": "ref_galaxy_matches",
}
CHANGES = {"brighter": "FALSE", "fainter": "TRUE"}
FILTERS = ("id", "last", "date", "published", "first", "band", "snr", "reliability", "points", "change", "match", "exclude", "classification")

NUMBER = r"[+-]?\d+(?:\.\d+)?"
FILTER_PATTERN = re.compile(r"(?<!\S)([a-z_]+)\s*:\s*([^\s:]+)(?!\S)", re.IGNORECASE)
CONE_PATTERN = re.compile(rf"({NUMBER})\s+({NUMBER})\s+(\d+(?:\.\d+)?)(?:\s*/\s*3600)?")


class QueryError(ValueError):
    """A search the user can correct; the message is shown to them."""


@dataclass
class Discovery:
    filters: dict[str, str]
    cone: tuple[float, float, float] | None = None
    limit: int = 100
    where: list[str] = field(default_factory=list)
    joins: list[str] = field(default_factory=list)
    description: list[str] = field(default_factory=list)

    @property
    def object_id(self) -> int | None:
        return int(self.filters["id"]) if "id" in self.filters else None

    @property
    def newest_only(self) -> bool:
        return self.cone is None and set(self.filters) == {"last"}

    def sql(self) -> str:
        """Group matching detections by object: nearest first, otherwise newest first."""
        separation, order = "", "matched_mjd DESC"
        if self.cone:
            ra, dec, _ = self.cone
            separation = f", MIN(q3c_dist(s.ra, s.dec, {ra:.8f}, {dec:.8f})) AS separation_deg"
            order = "separation_deg"
        return f"""
            SELECT TOP {self.limit} s.dia_object_id, MAX(s.midpoint_mjd) AS matched_mjd{separation}
            FROM arandu.dia_source AS s {' '.join(self.joins)}
            WHERE {' AND '.join(['s.dia_object_id IS NOT NULL', *self.where])}
            GROUP BY s.dia_object_id ORDER BY {order}
        """


def _moment(text: str, *, end: bool, now: datetime) -> datetime:
    """Read a UTC date, an MJD, or an age such as 7d. A whole day used as an end is inclusive."""
    text = text.lower()
    whole_day = timedelta(days=1) if end else timedelta()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        if text in {"today", "yesterday"}:
            return midnight - timedelta(days=text == "yesterday") + whole_day
        if re.fullmatch(r"\d{1,4}[hd]", text):
            amount = int(text[:-1])
            return now - (timedelta(hours=amount) if text[-1] == "h" else timedelta(days=amount))
        if re.fullmatch(r"\d{5}", text):
            return MJD_EPOCH + timedelta(days=int(text)) + whole_day
        if re.fullmatch(r"\d{5}\.\d+", text):
            return MJD_EPOCH + timedelta(days=float(text))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return datetime.combine(date.fromisoformat(text), datetime.min.time(), timezone.utc) + whole_day
    except (ValueError, OverflowError):
        pass
    raise QueryError(f"“{text}” is not a date. Use 2026-12-08, an MJD such as 61382, or an age such as 7d.")


def time_range(text: str, now: datetime | None = None) -> tuple[datetime | None, datetime | None]:
    """Return a half-open [start, end) range."""
    now = now or datetime.now(timezone.utc)
    if ".." in text:
        first, last = text.split("..", 1)
        if not first and not last:
            raise QueryError("A date range needs a start or an end.")
        start = _moment(first, end=False, now=now) if first else None
        end = _moment(last, end=True, now=now) if last else None
    elif re.fullmatch(r"\d{1,4}[hd]", text.lower()):
        start, end = _moment(text, end=False, now=now), None
    elif re.fullmatch(r"\d{5}\.\d+", text):
        raise QueryError("Use a range with fractional MJD, for example 61382.1..61382.2.")
    else:
        start, end = _moment(text, end=False, now=now), _moment(text, end=True, now=now)
    if start and end and start >= end:
        raise QueryError("The start of a date range must come before its end.")
    return start, end


def _mjd(value: datetime) -> str:
    return f"{(value - MJD_EPOCH) / timedelta(days=1):.8f}"


def _number(name: str, text: str, low: float, high: float) -> float:
    if not re.fullmatch(r"\d+(?:\.\d+)?", text) or not low <= float(text) <= high:
        raise QueryError(f"{name}: needs a number from {low:g} to {high:g}.")
    return float(text)


def _choices(name: str, text: str, allowed: tuple[str, ...]) -> list[str]:
    known = {item.lower(): item for item in allowed}
    values = [item.strip().lower() for item in text.split(",") if item.strip()]
    if not values or any(item not in known for item in values):
        raise QueryError(f"{name}: accepts {', '.join(allowed)}.")
    return [known[item] for item in dict.fromkeys(values)]


def parse_discovery(query: str, limit: int, now: datetime | None = None) -> Discovery:
    text = re.sub(r"^\s*cone:\s*", "", query, flags=re.IGNORECASE)
    filters: dict[str, str] = {}
    for match in FILTER_PATTERN.finditer(text):
        name = match.group(1).lower()
        name = "points" if name == "min_points" else name
        if name not in FILTERS:
            raise QueryError(f"“{name}:” is not a filter. Use {', '.join(FILTERS)}.")
        if name in filters:
            raise QueryError(f"Use {name}: only once.")
        filters[name] = match.group(2)
    rest = " ".join(FILTER_PATTERN.sub(" ", text).split())
    search = Discovery(filters=filters, limit=limit)

    if rest:
        cone = CONE_PATTERN.fullmatch(rest)
        if not cone:
            raise QueryError("Use a position as RA Dec radius, for example 150.4357 1.9974 10, or filters such as date:2026-12-08.")
        ra, dec, radius = (float(value) for value in cone.groups())
        if not 0 <= ra < 360 or not -90 <= dec <= 90 or not 0 < radius <= 7200:
            raise QueryError("Use RA 0–360, Dec −90–90, and a radius up to 7200 arcsec.")
        search.cone = (ra, dec, radius)
        search.where.append(f"q3c_radial_query(s.ra, s.dec, {ra:.8f}, {dec:.8f}, {radius / 3600:.10f})")
        search.description.append(f"within {radius:g}″ of {ra:.10g}, {dec:.10g}")
    elif not filters:
        raise QueryError("Enter a position, an object ID, or a filter such as date:2026-12-08.")

    if "id" in filters:
        if len(filters) > 1 or search.cone:
            raise QueryError("Use id: by itself for an exact object lookup.")
        if not filters["id"].isdecimal() or not 0 < int(filters["id"]) < 2**63:
            raise QueryError("The number after id: must be a positive integer.")
        search.description.append(f"object ID {filters['id']}")
        return search
    if "last" in filters:
        if not filters["last"].isdecimal() or int(filters["last"]) < 1:
            raise QueryError("The number after last: must be at least one.")
        search.limit = min(int(filters["last"]), limit)
        search.description.append(f"up to {search.limit} results")

    for name, column, label in (("date", "s.midpoint_mjd", "observed"), ("first", "o.first_dia_source_mjd", "first detected"), ("published", "a.ingested_at", "published")):
        if name not in filters:
            continue
        start, end = time_range(filters[name], now)
        for operator, moment in ((">=", start), ("<", end)):
            if moment:
                value = f"'{moment:%Y-%m-%dT%H:%M:%S}'" if name == "published" else _mjd(moment)
                search.where.append(f"{column} {operator} {value}")
        search.description.append(f"{label} {filters[name]}")
    if "band" in filters:
        bands = _choices("band", filters["band"], BANDS)
        search.where.append("s.band IN ({})".format(", ".join(f"'{band}'" for band in bands)))
        search.description.append(f"in {' or '.join(bands)}")
    if "snr" in filters:
        value = _number("snr", filters["snr"], 0, 1_000_000)
        search.where.append(f"ABS(s.snr) >= {value:.4f}")
        search.description.append(f"|S/N| at least {value:g}")
    if "reliability" in filters:
        value = _number("reliability", filters["reliability"], 0, 1)
        search.where.append(f"s.reliability >= {value:.6f}")
        search.description.append(f"reliability at least {value:g}")
    if "points" in filters:
        if not filters["points"].isdecimal() or int(filters["points"]) > 1_000_000:
            raise QueryError("points: needs a whole number.")
        count = int(filters["points"])
        search.where.append(f"(SELECT COUNT(*) FROM arandu.dia_source AS c WHERE c.dia_object_id = s.dia_object_id) > {count}")
        search.description.append(f"more than {count} detections")
    if "change" in filters:
        change = _choices("change", filters["change"], tuple(CHANGES))
        if len(change) == 1:
            search.where.append(f"s.is_negative = {CHANGES[change[0]]}")
        search.description.append(f"{' or '.join(change)} than the reference")
    for name, operator in (("match", "!="), ("exclude", "=")):
        if name in filters:
            catalogues = _choices(name, filters[name], tuple(MATCH_COLUMNS))
            search.where += [f"a.{MATCH_COLUMNS[item]} {operator} '[]'" for item in catalogues]
            search.description.append(f"{'with' if name == 'match' else 'without'} a {', '.join(catalogues)} match")
    if ("match" in filters or "exclude" in filters) and not (search.cone or "date" in filters or "published" in filters):
        raise QueryError("Add a position or a date to match: and exclude:. Checking every alert takes too long.")
    if "classification" in filters:
        label = filters["classification"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", label):
            raise QueryError("Classification labels use letters, numbers, dots, dashes, and underscores.")
        search.where.append(f"s.dia_source_id IN (SELECT e.dia_source_id FROM arandu.enrichment AS e WHERE e.value->>'label' = '{label}' OR e.value->>'class' = '{label}')")
        search.description.append(f"classified as {label}")

    if {"published", "match", "exclude"} & filters.keys():
        search.joins.append("JOIN arandu.alert AS a ON a.dia_source_id = s.dia_source_id")
    if "first" in filters:
        search.joins.append("JOIN arandu.dia_object AS o ON o.dia_object_id = s.dia_object_id")
    return search
