# Searching

Write a position, one or more filters, or both. Filters are combined, so each one narrows the search.

```text
150.4357 1.9974 300 date:2026-12-08 reliability:0.8
```

This finds objects within 300 arcseconds of a position, detected on 8 December 2026 with a reliability of at least 0.8. [Run it](/search?q=150.4357%201.9974%20300%20date:2026-12-08%20reliability:0.8).

## Name

Type a name by itself:

- [`COSMOS 2644994`](/search?q=COSMOS%202644994)
- [`SN 2018cow`](/search?q=SN%202018cow), or its survey names `ZTF18abcfcoo` and `ATLAS18qqn`
- [`2016 FT130`](/search?q=2016%20FT130), a Solar System object

Arandu checks the names already in its alerts, then asks other services where the name is. It lists its own objects within 10 arcseconds, and you can widen the search from there.

| Service | Names |
| --- | --- |
| TNS, through Fink | Supernovae and other reported transients |
| SIMBAD and NED | Catalogued stars, galaxies, and transients |
| ZTF, through ALeRCE | ZTF object IDs |

The name you type is sent to these services. If one does not answer, the page says so. If a name is read as something else, write `name:` before it, for example `name:M31`.

## Position

Write right ascension, declination, and an optional radius.

| Format | Example |
| --- | --- |
| Degrees, radius in arcseconds | `150.4357 1.9974 30` |
| Sexagesimal | `10:01:44.6 +01:59:50.7 30` |
| Radius in arcminutes | `150.4357 1.9974 5'` |
| Radius in degrees | `150.4357 1.9974 0.5deg` |

The default radius is 10 arcseconds and the maximum is 2 degrees. Results are sorted by distance.

## Date

There are three dates to search. All of them are in UTC.

| Filter | Meaning |
| --- | --- |
| `date:` | When Roman observed the detection |
| `first:` | When the object was first detected |
| `published:` | When the alert was stored in Arandu |

Each accepts the same values:

| Value | Example |
| --- | --- |
| One day | `date:2026-12-08` |
| A range, including both days | `date:2026-12-01..2026-12-08` |
| Since or until a day | `date:2026-12-01..` or `date:..2026-12-08` |
| MJD | `date:61382` or `date:61382.10..61382.13` |
| The last hours or days | `published:12h` or `date:7d` |

## Detection

| Filter | Meaning | Example |
| --- | --- | --- |
| `band:` | Any of these Roman filters | `band:F158,F184` |
| `snr:` | Minimum signal to noise, ignoring the sign | `snr:20` |
| `reliability:` | Minimum reliability, from 0 to 1 | `reliability:0.9` |
| `change:` | Brighter or fainter than the reference image | `change:fainter` |
| `points:` | More than this many detections of the object | `points:3` |

## Catalogue matches

RAPID alerts list nearby catalogue sources. Use `match:` to require one and `exclude:` to reject one.

| Value | Catalogue |
| --- | --- |
| `solar-system` | Known Solar System objects |
| `gaia` | Gaia |
| `ned` | NASA/IPAC Extragalactic Database |
| `star`, `galaxy` | Stars and galaxies in the Roman reference image |

These filters need a position or a date in the same search. A match means the source is nearby, not that it is the same object.

## Object, label, and limit

| Filter | Meaning | Example |
| --- | --- | --- |
| `id:` | One exact object. Used alone | `id:3821698694512905972` |
| `classification:` | A label set by an enricher | `classification:usable` |
| `last:` | At most this many results | `last:25` |

You can paste an object ID, a date, or a band without the filter name. Write `classification:` in full, because a plain word is read as a name.

## Useful searches

| Goal | Search |
| --- | --- |
| New, reliable objects | [`first:2026-12-08 reliability:0.9`](/search?q=first:2026-12-08%20reliability:0.9) |
| Possible transients near galaxies | [`date:2026-12-08 match:galaxy exclude:solar-system,star reliability:0.8`](/search?q=date:2026-12-08%20match:galaxy%20exclude:solar-system,star%20reliability:0.8) |
| Known moving objects in one night | [`date:2026-12-08 match:solar-system`](/search?q=date:2026-12-08%20match:solar-system) |
| Sources fainter than the reference | [`date:2026-12-08 change:fainter snr:20`](/search?q=date:2026-12-08%20change:fainter%20snr:20) |
| Objects with a longer light curve | [`date:2026-11-01..2026-12-08 points:3`](/search?q=date:2026-11-01..2026-12-08%20points:3) |

## How results work

- All detection filters must match the **same detection**. `points:` counts every detection of the object.
- Each object appears once, with the time of its newest matching detection.
- Without a position, the newest matches come first.
- A search returns at most 100 objects.
- If a search takes too long, add a date or use a smaller radius.
