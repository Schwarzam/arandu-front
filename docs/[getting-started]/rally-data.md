# Roman RAPID Rally data

The portal catalogue now contains real Roman RAPID Rally alert data. It was loaded with `scripts/load_rally_database.py` in the Arandu repository.

## What the loader does

The loader reads Avro alert packets from a Rally archive, normally below:

```text
<rally-root>/<dataset>/packet/*/1/packets/*.avro
```

For each alert it:

1. adapts the RAPID v00.10 field names to the existing Arandu model;
2. writes the normalized alert, source, object, and enrichment-related records through `worker.ingest_batch`;
3. keeps the original Avro packet in `arandu.rally_alert`, including a binary payload and JSON-safe copy of the alert;
4. saves science, template, and difference FITS cutouts by DIA source ID, unless cutouts are disabled.

The raw Rally table is useful because it preserves packet fields that do not have columns in the normalized Arandu tables. The loader also creates the regular Arandu tables if they do not exist.

## Loading a dataset

Run the command from the Arandu repository:

```bash
python3 scripts/load_rally_database.py \
  --rally-root /home/astrodados4/downloads/RAPID_RALLY \
  --dataset cosmos \
  --cutout-dir /mnt/data/ncutouts \
  --batch-size 100
```

The default dataset is `cosmos`. The loader reads files in sorted order and reports progress after each batch. Existing rows in `arandu.rally_alert` are protected by the `dia_source_id` primary key, so rerunning a range does not duplicate the raw packet rows.

Useful options:

- `--max-alerts N` loads at most N alerts; omit it to load the full dataset.
- `--start-file N` and `--start-record N` resume from a packet file and record index.
- `--no-cutouts` skips writing FITS files and skips cutout ingestion.
- `--cutout-dir PATH` chooses where cutouts are stored.

## Finding the loaded data

Use Discovery to search by sky position, classification, recent observations, or an exact DIA object ID such as `id:123456789`. Select a result to inspect its light curve, enrichments, and cutouts.

The raw Rally records can be queried separately through the data service as `arandu.rally_alert`. Its main fields are `dia_source_id`, `dataset`, `source_file`, `record_index`, `schema_name`, `event_mjd`, `payload`, `alert_json`, and `ingested_at`.
