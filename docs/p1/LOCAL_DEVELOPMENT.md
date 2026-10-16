# Local development

Testing is currently paused, and the old development and qualification containers have been removed. Use these instructions only when local application work resumes. Starting services is an explicit action; reading this guide does not require doing so.

## Requirements

Use Docker with Compose, access to the image registries and Python package sources, and a free local API port (8000 by default). Host Python is not required for the basic Compose stack.

Run commands from the repository root. Keep an existing `.env` file: its credentials may be needed to reopen retained PostgreSQL volumes. If no `.env` exists, create one:

```sh
cp -n .env.example .env
```

Review the local credentials and settings before starting. The example values are for local development. Changing `.env` does not change passwords already stored in an existing database.

## Start and inspect the application

```sh
docker compose up --build -d --wait
docker compose ps -a
docker compose logs --tail 100 api postgres opensearch migrate
```

The stack includes PostgreSQL, OpenSearch, migrations, artifact-volume initialization, the API, projection/indexing workers, the reconciler and snapshot applier. Migration and initialization containers exit after completing their work; that is expected. Add `--profile ingestion` before `up` when object-backed ingestion is needed.

The API is available at [localhost:8000](http://localhost:8000). See [interactive API documentation](http://localhost:8000/docs), [liveness](http://localhost:8000/health/live) and [readiness](http://localhost:8000/health/ready). Customer operations require authorized tenant/source provisioning; consult [item acceptance](ITEM_ACCEPTANCE.md) and [operations](OPERATIONS.md).

The current source expects schema revision **0071**. Build the application image and let the migration service upgrade the database before using matching API/workers.

## Stop without deleting data

```sh
docker compose down
```

Ordinary shutdown retains named volumes. Adding `--volumes` deletes persistent data and is not part of routine cleanup.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Cannot reach Docker | Start the intended Docker engine and inspect the selected context with `docker context ls` |
| Image or dependency download fails | Registry, package-source and proxy connectivity |
| API port is occupied | Change `API_PORT` in `.env` |
| Migration fails | Inspect the `migrate` logs and confirm image/schema compatibility |
| Database authentication fails after editing `.env` | Restore the original credentials or deliberately rotate the stored role passwords |
| API or workers are unhealthy | Inspect dependency readiness and service logs before restarting work |

## Qualification tools

The opt-in test profile and pilot tools remain in the repository for future qualification. They are not part of routine startup, and no test campaign should be inferred from this guide. See the [pilot runbook](API_FIRST_PILOT.md) when qualification is explicitly resumed.

The [original bootstrap record](LOCAL_DEVELOPMENT_HISTORY.md) documents the initial foundation slice; its service and API limitations are historical.
