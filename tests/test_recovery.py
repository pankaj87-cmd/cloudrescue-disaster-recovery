import json
import sqlite3
import tempfile
import unittest
import time
from unittest.mock import patch
from pathlib import Path
from fastapi.testclient import TestClient
from app.engine import RecoveryEngine, RecoveryError
from app.main import create_app
from app.cloud_archive import archive, retrieve, object_key

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.engine=RecoveryEngine(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_initial_backup_is_real_sqlite(self):
        snapshot=self.engine.state["backups"][0]
        _,path=self.engine.verify_backup(snapshot["id"])
        self.assertEqual(RecoveryEngine.verify_db(path.resolve()),3)
        self.assertEqual(self.engine.status()["active"],"primary")

    def test_synced_record_survives_failover_and_failback(self):
        self.engine.write_record("Replicate me")
        self.engine.replicate()
        state=self.engine.health("primary",False)
        self.assertEqual(state["active"],"secondary")
        self.assertIn("Replicate me",[r["title"] for r in self.engine.records()])
        self.engine.write_record("Written after failover")
        self.engine.health("primary",True)
        self.engine.failback()
        self.assertEqual(self.engine.status()["active"],"primary")
        self.assertIn("Written after failover",[r["title"] for r in self.engine.records()])
        self.assertEqual(len(self.engine.state["incidents"]),1)

    def test_unsynced_record_can_be_lost(self):
        self.engine.write_record("Not replicated")
        self.engine.health("primary",False)
        self.assertNotIn("Not replicated",[r["title"] for r in self.engine.records()])

    def test_isolated_restore_preserves_live_data(self):
        initial=self.engine.state["backups"][0]
        self.engine.write_record("New live data")
        result=self.engine.restore_drill(initial["id"])
        self.assertEqual(result["records"],3)
        self.assertEqual(len(self.engine.records()),4)
        self.assertTrue(result["checksum_verified"])

    def test_checksum_rejects_corruption(self):
        snapshot=self.engine.state["backups"][0]
        path=self.root/"backups"/(snapshot["id"]+".sqlite3")
        with path.open("ab") as f:
            f.write(b"corruption")
        with self.assertRaises(RecoveryError):
            self.engine.restore_drill(snapshot["id"])

    def test_actual_missing_file_triggers_failover(self):
        self.engine.db("primary").unlink()
        self.engine.check_health()
        self.assertEqual(self.engine.active(),"secondary")
        self.assertFalse(self.engine.status()["regions"][0]["healthy"])
        self.engine.health("primary",True)
        self.assertTrue(self.engine.db("primary").exists())

    def test_dual_outage_requires_emergency_recovery(self):
        snapshot=self.engine.state["backups"][0]
        self.engine.health("primary",False)
        self.engine.health("secondary",False)
        self.assertFalse(self.engine.status()["available"])
        with self.assertRaises(RecoveryError):
            self.engine.records()
        result=self.engine.recover_from_backup(snapshot["id"],"primary")
        self.assertTrue(result["available"])
        self.assertEqual(result["active"],"primary")
        self.assertEqual(len(self.engine.records()),3)
        with self.assertRaises(RecoveryError):
            self.engine.recover_from_backup(snapshot["id"],"primary")

    def test_state_persists(self):
        self.engine.write_record("Persistent data")
        self.engine.replicate()
        self.engine.health("primary",False)
        restart=RecoveryEngine(self.root)
        self.assertEqual(restart.active(),"secondary")
        self.assertIn("Persistent data",[r["title"] for r in restart.records()])

    def test_invalid_region_and_backup(self):
        with self.assertRaises(RecoveryError):
            self.engine.health("../escape",False)
        with self.assertRaises(RecoveryError):
            self.engine.restore_drill("../escape")

class FakeS3:
    def __init__(self):
        self.objects={}
    def upload_file(self,path,bucket,key,ExtraArgs):
        self.objects[(bucket,key)]=(Path(path).read_bytes(),ExtraArgs)
    def head_object(self,Bucket,Key):
        return self.objects[(Bucket,Key)][1]
    def download_file(self,bucket,key,path):
        Path(path).write_bytes(self.objects[(bucket,key)][0])

class ArchiveTests(unittest.TestCase):
    def test_archive_roundtrip_and_integrity(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            engine=RecoveryEngine(root/"data")
            backup_id=engine.state["backups"][0]["id"]
            s3=FakeS3()
            result=archive(s3,"test-bucket",root/"data",backup_id)
            self.assertEqual(s3.objects[("test-bucket",result["key"])][1]["ServerSideEncryption"],"AES256")
            restored=retrieve(s3,"test-bucket",backup_id,root/"recovered")
            self.assertEqual(restored["records"],3)
            with self.assertRaises(RecoveryError):
                retrieve(s3,"test-bucket",backup_id,root/"recovered")
            data,meta=s3.objects[("test-bucket",result["key"])]
            s3.objects[("test-bucket",result["key"])]=(data+b"tamper",meta)
            with self.assertRaises(RecoveryError):
                retrieve(s3,"test-bucket",backup_id,root/"bad")
        with self.assertRaises(ValueError):
            object_key("../escape")

class APITests(unittest.TestCase):
    def test_scheduler_syncs_and_creates_backup(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ",{"CLOUDRESCUE_BACKUP_INTERVAL":"1"}):
            with TestClient(create_app(folder,1)) as client:
                client.post("/api/records",json={"title":"Scheduled replication"})
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    state=client.get("/api/status").json()
                    if state["regions"][1]["records"]==4 and state["backup_count"]>=2:
                        break
                    time.sleep(.2)
                else:
                    self.fail("Scheduled replication and backup did not complete.")

    def test_dashboard_api_and_pdf(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(create_app(folder,0)) as client:
            self.assertEqual(client.get("/").status_code,200)
            self.assertEqual(client.get("/static/app.js").status_code,200)
            state=client.get("/api/status").json()
            created=client.post("/api/records",json={"title":"API record"})
            self.assertEqual(created.status_code,201)
            backup=client.post("/api/backups",json={}).json()
            self.assertEqual(backup["records"],4)
            response=client.get("/api/backups/"+backup["id"]+"/download")
            self.assertEqual(response.status_code,200)
            self.assertTrue(response.content.startswith(b"SQLite format 3"))
            drill=client.post("/api/backups/"+backup["id"]+"/restore",json={})
            self.assertEqual(drill.status_code,200)
            self.assertEqual(client.post("/api/replicate",json={}).status_code,200)
            state=client.post("/api/regions/primary/health",json={"healthy":False}).json()
            self.assertEqual(state["active"],"secondary")
            self.assertIn("API record",[r["title"] for r in client.get("/api/records").json()])
            self.assertEqual(client.post("/api/regions/primary/health",json={"healthy":True}).status_code,200)
            self.assertEqual(client.post("/api/failback",json={}).json()["active"],"primary")
            report=client.get("/api/report")
            self.assertEqual(report.headers["content-type"],"application/pdf")
            self.assertTrue(report.content.startswith(b"%PDF"))
            self.assertEqual(client.post("/api/records",json={"title":"   "}).status_code,409)
            self.assertEqual(client.post("/api/backups").status_code,415)
            self.assertEqual(client.post("/api/backups",json={},headers={"Origin":"https://evil.example"}).status_code,403)

if __name__=="__main__":
    unittest.main()
