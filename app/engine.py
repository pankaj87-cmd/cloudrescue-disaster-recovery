"""Local two-region recovery engine. All mutations are serialized in one process."""
from pathlib import Path
from datetime import datetime, timezone
import sqlite3
import hashlib
import json
import os
import threading
import time
import uuid
from contextlib import closing

REGIONS = ("primary", "secondary")

def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()

class RecoveryError(Exception):
    pass

class RecoveryEngine:
    def __init__(self, root, rto=30, rpo=60):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.backups = self.root / "backups"
        self.backups.mkdir(exist_ok=True)
        self.drills = self.root / "drills"
        self.drills.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.meta = self.root / "state.json"
        self.rto, self.rpo = rto, rpo
        if self.meta.exists():
            self.state = json.loads(self.meta.read_text())
            # Do not silently provision a missing database for existing state.
            for region in REGIONS:
                if not self.db(region).exists():
                    self.state["healthy"][region] = False
            self.save()
        else:
            with closing(sqlite3.connect(self.db("primary"))) as conn, conn:
                conn.execute("CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL)")
                conn.executemany("INSERT OR IGNORE INTO records VALUES(?,?,?)", [
                    ("demo-1", "Customer account export", now()),
                    ("demo-2", "Application configuration", now()),
                    ("demo-3", "Inventory data", now())])
            self.copy_db(self.db("primary"), self.db("secondary"))
            self.state = {"active": "primary", "healthy": {"primary": True, "secondary": True},
                          "replicated_at": now(), "last_backup": None, "backups": [], "events": [],
                          "incident": None, "incidents": [], "last_drill": None}
            self.event("system", "Both regions initialized.", "success")
            self.backup()

    def db(self, region):
        if region not in REGIONS:
            raise RecoveryError("Unknown region.")
        return self.root / (region + ".sqlite3")

    def save(self):
        tmp = self.meta.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2))
        os.replace(tmp, self.meta)

    def event(self, kind, message, level="info"):
        self.state["events"].insert(0, {"id": uuid.uuid4().hex[:12], "time": now(), "kind": kind,
                                       "message": message, "level": level})
        self.state["events"] = self.state["events"][:200]
        self.save()

    @staticmethod
    def verify_db(path):
        if not path.is_file():
            raise RecoveryError("Database file is missing.")
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
                if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RecoveryError("Database integrity check failed.")
                return conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        except sqlite3.Error as exc:
            raise RecoveryError("Invalid or unreadable database.") from exc

    def copy_db(self, source, destination):
        source, destination = source.resolve(), destination.resolve()
        self.verify_db(source)
        if source == destination:
            raise RecoveryError("Source and destination must differ.")
        tmp = destination.with_name(destination.name + ".tmp")
        tmp.unlink(missing_ok=True)
        try:
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(tmp)) as dst:
                src.backup(dst)
            count = self.verify_db(tmp)
            os.replace(tmp, destination)
            return count
        finally:
            tmp.unlink(missing_ok=True)

    def active(self):
        region = self.state["active"]
        if not self.state["healthy"][region]:
            raise RecoveryError("No active healthy region. Recover a region first.")
        return region

    def records(self):
        with self.lock:
            with closing(sqlite3.connect(self.db(self.active()).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                rows = conn.execute("SELECT id,title,created_at FROM records ORDER BY created_at DESC, id").fetchall()
            return [dict(zip(("id","title","created_at"), row)) for row in rows]

    def write_record(self, title):
        title = title.strip()
        if not 1 <= len(title) <= 120:
            raise RecoveryError("Enter a record name between 1 and 120 characters.")
        with self.lock:
            region = self.active()
            with closing(sqlite3.connect(self.db(region))) as conn, conn:
                record = {"id": uuid.uuid4().hex, "title": title, "created_at": now()}
                conn.execute("INSERT INTO records VALUES(:id,:title,:created_at)", record)
            self.event("write", f"Record saved in {region}.")
            return record

    def replicate(self, quiet=False):
        with self.lock:
            active = self.active()
            standby = "secondary" if active == "primary" else "primary"
            if not self.state["healthy"][standby]:
                raise RecoveryError("Standby region is unavailable.")
            count = self.copy_db(self.db(active), self.db(standby))
            self.state["replicated_at"] = now()
            if not quiet:
                self.event("replication", f"Replicated {count} records from {active} to {standby}.", "success")
            else:
                self.save()
            return {"records": count, "time": self.state["replicated_at"]}

    def backup(self):
        with self.lock:
            region = self.active()
            backup_id = uuid.uuid4().hex[:16]
            path = self.backups / (backup_id + ".sqlite3")
            count = self.copy_db(self.db(region), path)
            entry = {"id": backup_id, "created_at": now(), "region": region, "records": count,
                     "bytes": path.stat().st_size, "sha256": sha256(path)}
            self.state["backups"].insert(0, entry)
            self.state["last_backup"] = entry["created_at"]
            self.event("backup", f"Snapshot {backup_id} saved and validated ({count} records).", "success")
            return entry

    def verify_backup(self, backup_id):
        with self.lock:
            entry = next((b for b in self.state["backups"] if b["id"] == backup_id), None)
            if not entry:
                raise RecoveryError("Backup not found.")
            path = self.backups / (entry["id"] + ".sqlite3")
            if not path.is_file() or sha256(path) != entry["sha256"]:
                raise RecoveryError("Snapshot checksum mismatch or snapshot missing.")
            self.verify_db(path.resolve())
            return entry, path

    def restore_drill(self, backup_id):
        """Restore into an isolated recovery database, never overwrite active data."""
        with self.lock:
            entry, path = self.verify_backup(backup_id)
            start = time.monotonic()
            target = self.drills / "latest.sqlite3"
            count = self.copy_db(path, target)
            result = {"backup_id": entry["id"], "records": count, "duration_seconds": round(time.monotonic()-start, 4),
                      "completed_at": now(), "checksum_verified": True, "target": "isolated recovery workspace"}
            self.state["last_drill"] = result
            self.event("restore", f"Isolated restore verified {count} records from {backup_id}.", "success")
            return result

    def health(self, region, healthy):
        with self.lock:
            if region not in REGIONS:
                raise RecoveryError("Unknown region.")
            if healthy:
                # Rebuild a recovered standby from the healthy active database.
                if region != self.state["active"] and self.state["healthy"][self.state["active"]]:
                    self.copy_db(self.db(self.state["active"]), self.db(region))
                    self.state["replicated_at"] = now()
                else:
                    self.verify_db(self.db(region).resolve())
            self.state["healthy"][region] = healthy
            self.event("health", f"{region.title()} marked {'healthy' if healthy else 'unavailable'} in simulation.",
                       "success" if healthy else "warning")
            self.check_health()
            return self.status()

    @staticmethod
    def age(timestamp):
        if not timestamp:
            return None
        return max(0.0, (datetime.now(timezone.utc)-datetime.fromisoformat(timestamp)).total_seconds())

    def check_health(self):
        with self.lock:
            for region in REGIONS:
                if self.state["healthy"][region]:
                    try:
                        self.verify_db(self.db(region).resolve())
                    except RecoveryError:
                        self.state["healthy"][region] = False
                        self.event("health", f"{region.title()} database failed integrity/availability check.", "danger")
            active = self.state["active"]
            if self.state["healthy"][active]:
                if self.state["incident"]:
                    incident = self.state["incident"]
                    incident.update({"ended_at": now(), "destination": active,
                                     "recovery_time_seconds": round(self.age(incident["started_at"]),3)})
                    self.state["incidents"].insert(0, incident)
                    self.state["incident"] = None
                    self.event("recovery", f"{active.title()} available again.", "success")
                return
            if not self.state["incident"]:
                self.state["incident"] = {"id": uuid.uuid4().hex[:12], "source": active, "started_at": now(),
                                          "replication_age_seconds": round(self.age(self.state["replicated_at"]),3)}
                self.event("incident", f"{active.title()} unavailable; simulated incident opened.", "danger")
            target = "secondary" if active == "primary" else "primary"
            if not self.state["healthy"][target]:
                return
            self.verify_db(self.db(target).resolve())
            # No copy from the failed source: use the last replicated database.
            self.state["active"] = target
            incident = self.state["incident"]
            incident.update({"destination": target, "ended_at": now(),
                             "recovery_time_seconds": round(self.age(incident["started_at"]),3)})
            self.state["incidents"].insert(0, incident)
            self.state["incident"] = None
            self.event("failover", f"Traffic switched from {active} to {target}.", "success")

    def recover_from_backup(self, backup_id, region):
        """Emergency restore when no region is serving traffic."""
        with self.lock:
            if region not in REGIONS:
                raise RecoveryError("Unknown region.")
            if self.state["healthy"][self.state["active"]]:
                raise RecoveryError("Service available. Use isolated restore instead.")
            if any(self.state["healthy"].values()):
                self.check_health()
                raise RecoveryError("A healthy region is available; failover preferred.")
            entry, path = self.verify_backup(backup_id)
            self.copy_db(path, self.db(region))
            self.state["healthy"][region] = True
            self.state["replicated_at"] = entry["created_at"]
            self.event("recovery", f"Emergency restore from snapshot {backup_id} into {region}.", "success")
            self.check_health()
            return self.status()

    def failback(self):
        with self.lock:
            if self.state["active"] == "primary":
                raise RecoveryError("Primary is already active.")
            if not self.state["healthy"]["primary"]:
                raise RecoveryError("Bring primary online before failing back.")
            self.active()
            self.replicate()
            self.state["active"] = "primary"
            self.event("failback", "Primary refreshed; traffic switched back to primary.", "success")
            return self.status()

    def status(self):
        with self.lock:
            state = self.state
            regions = []
            for region in REGIONS:
                try:
                    count = self.verify_db(self.db(region).resolve())
                except RecoveryError:
                    count = None
                regions.append({"id": region, "healthy": state["healthy"][region],
                                "active": state["active"] == region, "records": count})
            return {"mode": "local-simulation", "active": state["active"], "regions": regions,
                    "available": state["healthy"][state["active"]], "rto_target_seconds": self.rto,
                    "rpo_target_seconds": self.rpo, "replication_age_seconds": round(self.age(state["replicated_at"]),2),
                    "replicated_at": state["replicated_at"], "last_backup": state["last_backup"],
                    "backup_count": len(state["backups"]), "backups": state["backups"][:50],
                    "events": state["events"][:50], "incident": state["incident"], "incidents": state["incidents"][:30],
                    "last_drill": state["last_drill"]}
