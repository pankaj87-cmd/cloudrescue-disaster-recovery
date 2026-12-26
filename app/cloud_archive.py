"""Optional AWS S3 off-site archive. Run explicitly; never provisions AWS resources."""
import argparse
import json
import re
import tempfile
from pathlib import Path
from .engine import sha256, RecoveryEngine, RecoveryError

def object_key(backup_id):
    if not re.fullmatch("[a-f0-9]{16}", backup_id):
        raise ValueError("Invalid backup ID.")
    return "cloudrescue/snapshots/" + backup_id + ".sqlite3"

def archive(client, bucket, data_dir, backup_id):
    root = Path(data_dir)
    key = object_key(backup_id)
    state = json.loads((root/"state.json").read_text())
    snapshot = next((item for item in state["backups"] if item["id"] == backup_id), None)
    if not snapshot:
        raise RecoveryError("Backup ID not present in local manifest.")
    path = (root/"backups"/(backup_id+".sqlite3")).resolve()
    if not path.exists() or sha256(path) != snapshot["sha256"]:
        raise RecoveryError("Local snapshot checksum mismatch.")
    RecoveryEngine.verify_db(path)
    client.upload_file(str(path), bucket, key, ExtraArgs={
        "ServerSideEncryption": "AES256",
        "ContentType": "application/octet-stream",
        "Metadata": {"sha256": snapshot["sha256"]}
    })
    return {"bucket":bucket,"key":key,"sha256":snapshot["sha256"]}

def retrieve(client, bucket, backup_id, output_dir):
    key = object_key(backup_id)
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output/(backup_id+".sqlite3")
    if target.exists():
        raise RecoveryError("Destination exists; choose a new output directory.")
    head = client.head_object(Bucket=bucket, Key=key)
    expected = head.get("Metadata",{}).get("sha256","")
    if not re.fullmatch("[a-f0-9]{64}",expected):
        raise RecoveryError("Archive is missing its SHA-256 metadata.")
    with tempfile.TemporaryDirectory(dir=output) as temp:
        pending = Path(temp)/"snapshot.sqlite3"
        client.download_file(bucket,key,str(pending))
        if sha256(pending) != expected:
            raise RecoveryError("S3 archive checksum mismatch.")
        records = RecoveryEngine.verify_db(pending)
        # Exclusive creation: never overwrite existing files.
        with target.open("xb") as stream:
            with pending.open("rb") as source:
                import shutil
                shutil.copyfileobj(source,stream)
    return {"file":str(target),"records":records,"sha256":expected}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["upload","download"])
    parser.add_argument("--bucket",required=True,help="A pre-existing, authorized private S3 bucket")
    parser.add_argument("--backup-id",required=True)
    parser.add_argument("--data-dir",default="data")
    parser.add_argument("--output-dir",default="archive-restore")
    args=parser.parse_args()
    try:
        import boto3
    except ImportError:
        parser.error("Install optional requirements-aws.txt to enable AWS archiving.")
    client=boto3.client("s3")
    result=archive(client,args.bucket,args.data_dir,args.backup_id) if args.action=="upload" else retrieve(client,args.bucket,args.backup_id,args.output_dir)
    print(json.dumps(result,indent=2))

if __name__=="__main__":
    main()
