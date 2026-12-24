# Pipeline

## Flow

`producer → Redis → enricher → Redis → worker → AI-SCOPE`

![Pipeline flow](pipeline-flow.png)

1. The producer adds each RAPID alert, in [Avro format](https://github.com/Schwarzam/arandu/blob/main/arandu/producer.py#L121-L329), to `rapid:alerts`.
2. The enricher reads the raw stream, runs the modules configured in `ENRICHER_PLUGINS`, and adds the alert and enrichment metadata to `rapid:alerts:enriched`.
3. The worker reads the enriched stream, decodes the Avro payload, and writes the records to the AI-SCOPE database.
4. AI-SCOPE stores and manages the data, including database indexes and query services.
5. The data can be accessed through the Arandu website or the Python client.

## Redis

Redis provides two work queues:

- `rapid:alerts`
- `rapid:alerts:enriched`

The enricher and worker use Redis consumer groups.

A message is acknowledged only after the next stage completes successfully. If a consumer stops before acknowledging a message, the pending message can be reclaimed by another consumer.

Redis is not used as the data archive. Processed stream entries are deleted after processing. The resulting records are stored in AI-SCOPE.

## Enrichers

Enrichers are Python modules configured through `ENRICHER_PLUGINS`.

They run in order for each alert. An enricher receives the alert and can read information from:

- the alert payload;
- the alert history stored in AI-SCOPE;
- or both.

Each enricher returns the alert and an enrichment result. A result can contain:

- name;
- version;
- value;
- additional fields.

The worker stores these results in the `arandu.enrichment` table in AI-SCOPE.

A detection can have results from multiple enrichers and multiple versions of the same enricher.

## Worker

The worker reads messages from `rapid:alerts:enriched` and decodes the enriched Avro payload.

It writes or updates the corresponding records in AI-SCOPE, including:

- `dia_object`;
- `dia_source`;
- `dia_forced_source`;
- solar-system records;
- orbit records;
- alert records;
- enrichment records.

When FITS cutout storage is enabled, the worker also writes the corresponding cutout files.

The Redis message is acknowledged only after the database transaction commits.

Replayed messages do not create duplicate records because inserts ignore existing primary keys.

## AI-SCOPE

AI-SCOPE provides the database and data-access layer used by Arandu.

The Arandu tables are stored in PostgreSQL within the AI-SCOPE infrastructure. AI-SCOPE is responsible for database operations such as:

- storage;
- indexes;
- query execution;
- database access;
- user permissions;
- TAP and API access;
- database monitoring.

The database uses PostgreSQL 17 with `pgsphere` and `q3c` for astronomical coordinate operations and spatial queries.

Arandu writes alert and enrichment records to this database through the worker. Other Arandu components query the same data through the AI-SCOPE services.

## Data access

The portal and the [Python client](../[python]%20arandu/main.md) read the same data through AI-SCOPE. Neither keeps a separate alert database.
