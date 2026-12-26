# Optional AWS off-site snapshot archive

AWS credentials and resources are **not required** for the default CloudRescue lab.

The optional CLI archives already verified local database snapshots into an existing private S3 bucket. It validates checksums and database integrity before upload and after retrieval, requests server-side AES-256 encryption, and never overwrites a local restored file.

## Before using real AWS

- Only use an account and a bucket you are authorized to use. Resource creation, storage and transfer can incur charges.
- Have the bucket owner or account administrator create a bucket with public access blocked, encryption enabled and preferably versioning and an appropriate lifecycle/retention policy.
- Obtain an approved AWS identity using a temporary role/profile with scoped permissions. Never put credentials in the repository, screenshots, chat or .env files.
- Restrict permissions to the intended bucket and prefix. For small single-request objects, the archive workflow requires permission to put objects and retrieve objects (including the HEAD operation). Larger transfers could need further permissions.
- The application itself remains local; archival does not establish real cross-region failover.

An administrator can adapt this IAM policy example to their specific private bucket. Replace the placeholder only with an authorized bucket name:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject"],
      "Resource": "arn:aws:s3:::YOUR-PRIVATE-BUCKET/cloudrescue/snapshots/*"
    }
  ]
}
```

Install optional dependencies in the project's virtual environment:

```bash
python -m pip install -r requirements-aws.txt
```

Use the full snapshot ID from `/api/status` or the dashboard snapshot download filename:

```bash
python -m app.cloud_archive upload --bucket YOUR-PRIVATE-BUCKET --backup-id FULL_SNAPSHOT_ID
python -m app.cloud_archive download --bucket YOUR-PRIVATE-BUCKET --backup-id FULL_SNAPSHOT_ID --output-dir archive-restore
```

When the S3 object is retrieved, its SHA-256 metadata is compared against the downloaded content, and SQLite integrity is checked. This detects accidental corruption but does not establish authenticity if an attacker can replace both object and metadata. The restored file is not installed into the active region automatically.

The optional archive path was tested via an in-memory S3 test double; no actual S3 resources were created or accessed. Validate the identity, encryption settings, permissions, and charges with the account administrator before a real deployment.
