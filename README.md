# CloudRescue

**Automated Cloud-Based Disaster Recovery System — a working local recovery laboratory with optional AWS S3 off-site archiving.**

CloudRescue demonstrates recovery engineering using real SQLite snapshots, two independently stored region databases, verified restoration, health-triggered traffic switching, controlled failback, and an operational dashboard. It is designed as a reproducible CSE / cloud portfolio project.

> **Scope:** the primary and secondary regions are simulated locally. CloudRescue does not provision EC2, Route 53, RDS, CloudWatch, or a real cross-region failover network. Its backup, replication, restoration, data integrity checks and API are real local operations. Optional S3 object archiving uses the AWS SDK when explicitly configured. Do not expose this unauthenticated laboratory to the public internet.

## Key capabilities

- FastAPI REST API with interactive OpenAPI documentation.
- Two persistent SQLite databases representing primary and recovery regions.
- Real scheduled snapshots and replica synchronization; manually create, download and test snapshots.
- SHA-256 backup integrity and SQLite database integrity verification.
- Automatic switching when a region is simulated offline or its database is missing/unreadable on a health check.
- Controlled failback that refreshes the primary from the currently active region.
- Sample application records to demonstrate continuity and intentionally unsynchronized data loss.
- Isolated restore drills that never overwrite live data; emergency recovery endpoint when both regions are down.
- RTO target and measured transition timing, replication age as an RPO **proxy**, event log, and PDF report.
- Optional encrypted S3 archive upload and verified download; no credentials embedded.
- Docker Compose, unit/integration tests, and GitHub Actions CI configuration.

## Architecture

```mermaid
flowchart TD
    U[Dashboard / client] --> API[FastAPI recovery control plane]
    API --> R{Active-region selector}
    R -->|Normal| P[(Primary SQLite)]
    R -->|Failover| S[(Secondary SQLite)]
    P <-->|Explicit or scheduled sync| S
    API --> H[Health and backup scheduler]
    R --> B[Verified snapshots]
    H --> B
    B --> D[(Isolated restore database)]
    B -. Optional AWS SDK archive .-> AWS[(Private AWS S3 bucket)]
    API --> L[Persistent events and incident metrics]
    L --> PDF[PDF recovery report]
```

## Installation — macOS, Linux, Windows

Python 3.11+ (tested with Python 3.12).

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1` (use `python` instead of `python3` if needed). Open **http://127.0.0.1:8000**. Interactive API docs: **http://127.0.0.1:8000/docs**.

Alternatively, if Docker Desktop or Docker Engine with Compose is installed:

```bash
docker compose up --build
```

The Docker port is bound only to your local machine. Docker persists the application data in a named volume. Stop the service with `docker compose down` (without `-v` to retain data).

## Demonstrate disaster recovery

1. Open the dashboard; both local region databases start healthy, and the primary serves records.
2. Add a test record in **Application data workspace**. Click **Sync replicas** to replicate the data.
3. Click **Create backup**; a real SQLite snapshot and checksum are saved.
4. Click **Simulate primary failure**. Confirm that the recovery region is active and your replicated record is visible.
5. Add another record while secondary is active. Click **Recover primary**, then **Fail back**. The primary is refreshed with the newest active records.
6. Click **Test restore** on a snapshot. It is restored in a separate SQLite database; live data stays intact.
7. Download a snapshot or **Export PDF** to inspect measurable recovery history.

Try an additional test: add a record and simulate a primary failure **before syncing**. If background synchronization has not occurred, the record will not be on the standby. This demonstrates the real trade-off of asynchronous replication.

### Recovery concepts

| Term | How CloudRescue demonstrates it |
| --- | --- |
| RTO | Target: 30 seconds; dashboard displays elapsed time from detected local incident start to recovery. It excludes any delay before detection and is not a production SLA. |
| RPO | Target: 60 seconds. Replication age is a time-based proxy; inspect actual records to verify data loss. |
| Failover | Change the live API's serving database to the healthy standby. |
| Failback | Refresh primary from active secondary, then switch back. |
| DR drill | Copy and validate a snapshot in an isolated restore workspace. |
| Off-site backup | Optionally archive a verified snapshot to an authorized private S3 bucket. |

## Optional AWS S3 archive

The local project works entirely offline after dependencies are installed. AWS is optional and may incur charges. Use your own authorized bucket and the standard AWS credential chain; do not hard-code or share keys. See [AWS guide](docs/aws-archive.md) for setup, permissions, and caveats.

## Configuration

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `CLOUDRESCUE_DATA` | `data` | Persistent local storage |
| `CLOUDRESCUE_INTERVAL` | `30` | Health/sync polling interval in seconds (0 disables background jobs) |
| `CLOUDRESCUE_BACKUP_INTERVAL` | `300` | Scheduled backup interval, checked at polling time |

Start one Uvicorn worker only: the engine uses an in-process lock. Snapshot files accumulate; monitor the data directory, and archive/clean it outside the running lab according to your own retention requirements.

## Developer guide

```text
cloudrescue/
├── app/
│   ├── engine.py          # Persistent recovery and backup operations
│   ├── main.py            # REST API, scheduler, PDF reporting
│   ├── cloud_archive.py   # Optional S3 archive CLI
│   └── static/           # HTML, CSS, JavaScript dashboard
├── tests/                # Automated recovery, API and archive tests
├── docs/                 # Architecture, AWS and demo guide
├── .github/workflows/    # Continuous integration
├── Dockerfile
├── compose.yaml
└── requirements*.txt
```

Run tests:

```bash
python -m unittest discover -s tests -v
```

API highlights:

| Method | Route | Purpose |
| --- | --- | --- |
| GET | /api/status | Regions, backup metadata and incidents |
| GET, POST | /api/records | Read / write active application data |
| POST | /api/replicate | Copy active DB onto standby |
| POST | /api/backups | Create verified backup |
| GET | /api/backups/{id}/download | Download verified snapshot |
| POST | /api/backups/{id}/restore | Isolated restore drill |
| POST | /api/regions/{region}/health | Simulate health change (JSON: healthy) |
| POST | /api/backups/{id}/recover | Restore when both regions are offline (JSON: region) |
| POST | /api/failback | Safely return traffic to primary |
| GET | /api/report | Download generated PDF report |

All mutation endpoints require an application/json request, for example `{}` for a backup. For a dual-region outage test, use the API docs to set both region health flags false, then invoke emergency recovery with a valid snapshot ID. Avoid emergency recovery when actual service is healthy; the engine rejects it.

## Limitations and production roadmap

This is a single-machine, single-process educational implementation, not a production DR service. The local databases share a physical storage failure domain. Authentication, authorization, TLS, remote health probes, robust concurrent coordination, secrets management, monitoring, immutable backups, retention policy enforcement and true cloud infrastructure isolation must be added before production use. RTO measurements are local and RPO is a proxy. The S3 module is tested with a simulated client; it needs a real authorized account for live validation. Container build and GitHub Actions run should be verified in their target environments. Browser smoke-test instructions are supplied; the build environment did not have a working Chromium executable for a browser test.

Future work: actual cross-region compute and managed database replication, health checks and traffic routing, identity and access management, CloudWatch alarms, scheduled recovery drills and infrastructure as code.

See [engineering notes](docs/engineering.md) for recovery behavior, test cases, and a portfolio walkthrough.
