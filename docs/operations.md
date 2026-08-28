# Operations

Cuelight is one CLI over one SQLite file; operating it is mostly
about knowing the file is sound and being able to see what ran.

## Checking the database

```bash
cuelight --db house.db doctor
cuelight --db house.db --json doctor
```

`doctor` runs SQLite's `integrity_check` and `foreign_key_check`,
compares the applied schema version with the one this build
expects, and reports table count, audit rows and database size.
It exits `0` when everything is sound and `1` when something is
not, so a cron job or monitoring wrapper can alert on it:

```bash
cuelight --db house.db doctor || echo "house database needs attention"
```

## Metrics

```bash
cuelight --db house.db --json metrics
```

`metrics` reports aggregate operational counts for a monitoring
script or status page: schema version, database size, per-table
row counts, audit volume by action family, entity and actor, and
the most recent mutation. It is read-only.

## Structured logs

Add `--verbose` before the command to emit one JSON object per
invocation to stderr (stdout and exit codes are unchanged):

```bash
cuelight --db house.db --actor "Sam Stage" --verbose venue list
# {"actor": "Sam Stage", "command": "venue", "duration_ms": 12.4,
#  "event": "cli.invocation", "exit_code": 0, "level": "info",
#  "ts": "2026-12-25T23:00:00+0200", "version": "<installed version>"}
```

Failures carry the stable `error_code` as well. Pipe stderr to a
log collector or `jq` for filtering; without `--verbose` nothing
is logged.

## Running in Docker

```bash
docker build -t cuelight .
docker run --rm -v cuelight-data:/data cuelight --actor "Sam Stage" init
docker run --rm -v cuelight-data:/data cuelight doctor
```

The image runs as a non-root user with `CUELIGHT_DB=/data/cuelight.db`
on a volume, so the database (created `0600`) persists between
runs and no `--db` flag is needed. Back the volume up like any
other file, or use the built-in export/backup commands — see
[portability.md](portability.md).
