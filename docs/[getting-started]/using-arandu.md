# Using the portal

No account is needed. Everything below works in the browser.

## Find something

1. Open **Home** to see the newest alerts and where they are on the sky.
2. Type a search, or open **Discovery** and fill in the filters.
3. Select an object to open it.

Try one:

- [One night, reliable detections](/search?q=date:2026-12-08%20reliability:0.9)
- [A source by name](/search?q=COSMOS%202644994)
- [Five arcminutes around a position](/search?q=150.4357%201.9974%20300)
- [The newest 25 detections](/search?q=last:25)

[Searching](searching.md) lists every filter.

## Inspect an object

An object page shows:

- the light curve, with one colour per band. Select a point to choose that detection;
- flux, signal to noise, reliability, and publication time for the selected detection;
- known names nearby, from TNS, NED, ZTF, and other catalogues;
- enrichments and image cutouts, when they are available;
- links to AI-SCoPE, Lapa, SIMBAD, and TNS at the same position.

**Download** saves the object, its detections, and its enrichments as JSON.

## Share and export

Every search and object has its own address, so you can copy it from the browser. **CSV** on the results page saves the rows you see.

## Other pages

- **Calendar** counts detections for each UTC day. Select a day to search it.
- **Status** checks the catalogue and recent images live, and shows the last 24 hours of the alert pipeline.

For more than 100 results, use [Python](../[python]%20arandu/main.md).
