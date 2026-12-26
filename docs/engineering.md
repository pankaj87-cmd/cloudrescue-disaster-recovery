# Engineering notes · CloudRescue

## Recovery behavior

The API reads and writes the active region's independent SQLite database. SQLite's backup API creates consistent local copies. Copies are verified before atomic replacement, and health/backup/restore operations share a process-wide reentrant lock. A JSON manifest stores active region, health simulation flags, metadata, incidents and bounded audit events. Snapshot hashes are recorded in the manifest.

When the active region is marked unhealthy (or its database fails verification on a health check), CloudRescue opens an incident. If the standby is healthy, the selector switches immediately to its last replica. It does **not** copy data from the failed region. If both are unavailable, the API fails closed. A verified snapshot can then recover an offline target through the emergency endpoint.

Rejoining a standby refreshes it from the healthy active database. Failback synchronizes the secondary's data to the healthy primary before making primary active.

The control plane and data databases share one device, so this model does not survive a real host/storage loss. Optional S3 archiving holds an off-device copy but is not a running standby. The JSON manifest is not an externally immutable audit ledger and process crashes between a DB write and metadata update may leave incomplete metadata. Do not share the live data directory across workers or instances.

## Automated validation

- Snapshot creation and readable SQLite contents.
- Replicated records survive failover.
- Writes on the recovery database survive failback.
- Unsynchronized records may be unavailable post-failover.
- Isolated restore does not overwrite active data.
- Corrupt snapshot rejected.
- Deleted primary database detected and recovered.
- Both regions unavailable and emergency restore.
- Persistent state across engine restart.
- Invalid region and backup identifiers rejected.
- Optional S3 archive round trip, checksum rejection and no overwrite via fake client.
- API flows, report response, file download, unsafe cross-origin mutation rejection.

## Portfolio walkthrough

Explain the problem before describing the implementation:

1. Traditional backups alone do not guarantee application availability. Recovery also needs a way to switch traffic and validate usable data.
2. The project models two regions with real independent data stores. The control plane monitors availability and switches traffic when a failure is detected.
3. A verified backup and restore drill establish recoverability. An explicit replication step demonstrates the difference between RTO and RPO.
4. The dashboard records measured recovery events and provides a PDF report.
5. The next step is genuine cloud deployment with independently failing regions and production-grade identity, monitoring, and orchestration.

Be precise in interviews: this is a **working local disaster recovery laboratory with optional AWS S3 archiving**, not a deployed cross-region AWS system. Show the live local demo, the test suite, and the architectural roadmap.

### Optional browser test

With dependencies installed, run this from the repository root:

```bash
python -m pip install playwright
python -m playwright install chromium
python tests/browser_smoke.py
```

The smoke test exercises the dashboard controls, a PDF download and narrow-screen overflow. This development environment could not launch Chromium, so the interactive UI test remains to be verified; API tests and JavaScript syntax checks passed.
