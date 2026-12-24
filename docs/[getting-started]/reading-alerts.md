# Reading an alert

## Object, detection, alert

- A **detection** (`dia_source`) is one change measured in one difference image.
- An **object** (`dia_object`) groups detections at the same position.
- An **alert** is the message for one detection. It adds the image cutouts and nearby catalogue matches.

IDs can be longer than JavaScript and some spreadsheets can store exactly. Keep them as text or 64-bit integers.

## Main values

| Field | Meaning |
| --- | --- |
| `midpoint_mjd` | Middle of the exposure, as a Modified Julian Date |
| `band` | Roman filter, such as `F158` |
| `psf_flux`, `psf_flux_err` | Flux measured in the difference image, and its error |
| `snr` | Signal to noise. It can be negative |
| `is_negative` | True when the source is fainter than in the reference image |
| `reliability` | Score from 0 to 1. Higher values are more likely to be real |
| `ingested_at` | When Arandu stored the alert, in UTC |

Flux here is a **difference**, not the total brightness of the source. A negative value means it became fainter than the reference.

## Cutouts

| Image | Shows |
| --- | --- |
| Science | The new observation |
| Template | The reference image |
| Difference | What changed between them |

A cutout can be unavailable even when the alert exists.

## Nearby names

An object page lists known names close to the object, with the type, redshift, and distance when available. They come from the catalogue matches in its alerts, and from ZTF and TNS within 3 arcseconds.

A nearby name can belong to the host galaxy or to an unrelated source. Many Roman detections are too faint to have a name anywhere else.

## Before follow-up

1. Check the reliability and the difference image.
2. Look for more than one detection, ideally in different exposures or bands.
3. Exclude known Solar System objects with `exclude:solar-system`.
4. Open the SIMBAD and TNS links on the object page.

[Searching](searching.md) has filters for the first three steps.
