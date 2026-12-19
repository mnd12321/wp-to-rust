"""Optional private R2 copy and restore. 'plan' is offline. No bucket creation or deletion."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from botocore.exceptions import ClientError, ConnectionClosedError, ReadTimeoutError
from manifest import MAX, MirrorError, destination, read_manifest, read_object, write_new


def remote_key(sha):
    if not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
        raise MirrorError("Invalid digest")
    return f"sha256/{sha[:2]}/{sha}"


def fetch(client, bucket, sha, size):
    key = remote_key(sha)
    try:
        response = client.get_object(Bucket=bucket, Key=key)
        with closing(response["Body"]) as stream:
            if response.get("ContentLength") != size or not 0 < size <= MAX:
                raise MirrorError("Unexpected remote object size")
            data = stream.read(size + 1)
    except MirrorError:
        raise
    except Exception:
        raise MirrorError("Could not verify remote object") from None
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise MirrorError("Remote checksum mismatch")
    return data


def mirror_one(client, bucket, digest, body: bytes):
    # Adapted from the Fable review. Verify even a successful first write.
    key = remote_key(digest)
    if not 0 < len(body) <= MAX or hashlib.sha256(body).hexdigest() != digest:
        raise MirrorError("Local checksum mismatch")
    try:
        client.put_object(Bucket=bucket, Key=key, Body=body, IfNoneMatch="*")
        outcome = "created"
    except ClientError as exc:
        if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
            raise MirrorError("Remote write refused") from None
        outcome = "exists"
    except (ReadTimeoutError, ConnectionClosedError):
        outcome = "reconciled"
    except Exception:
        raise MirrorError("Remote write failed") from None
    fetch(client, bucket, digest, len(body))
    return outcome


def sync(rows, folder, client=None, bucket=None):
    unique = {}
    for name, (sha, size) in rows.items():
        read_object(folder, name, sha, size)
        unique.setdefault(sha, (name, size))
    counts = {"files": len(rows), "objects": len(unique), "bytes": sum(x[1] for x in unique.values())}
    if client is not None:
        for sha, (name, size) in unique.items():
            result = mirror_one(client, bucket, sha, read_object(folder, name, sha, size))
            counts[result] = counts.get(result, 0) + 1
    return counts


def restore(rows, folder, client, bucket):
    target = destination(folder)
    for name, (sha, size) in rows.items():
        data = fetch(client, bucket, sha, size)
        write_new(target / name, data)
        read_object(target, name, sha, size)
    return {"restored": len(rows)}


def private_client():
    # Read these four variables only when an operator starts an online action.
    import boto3
    from botocore.config import Config

    account, bucket, public, secret = (
        os.environ.get("ECON_R2_" + key, "")
        for key in ["ACCOUNT_ID", "BUCKET", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY"]
    )
    if (
        not re.fullmatch(r"[a-f0-9]{32}", account)
        or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket)
        or not (public and secret)
    ):
        raise MirrorError("Incomplete private R2 configuration")
    os.environ.update(
        AWS_EC2_METADATA_DISABLED="true",
        AWS_CONFIG_FILE=os.devnull,
        AWS_SHARED_CREDENTIALS_FILE=os.devnull,
    )
    client = boto3.session.Session().client(
        "s3",
        endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        aws_access_key_id=public,
        aws_secret_access_key=secret,
        region_name="auto",
        verify=True,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            proxies={},
            retries={"total_max_attempts": 1},
            connect_timeout=5,
            read_timeout=45,
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    return client, bucket


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "copy", "restore"])
    parser.add_argument("manifest", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    if (
        args.manifest.is_symlink()
        or args.manifest.name.startswith(".env")
        or args.directory.is_symlink()
    ):
        raise MirrorError("Unexpected input paths")
    rows = read_manifest(args.manifest)
    if args.action == "plan":
        if args.online:
            raise MirrorError("Plan is always offline")
        result = sync(rows, args.directory)
    else:
        if not args.online:
            raise MirrorError("Online access not selected")
        client, bucket = private_client()
        with closing(client):
            op = sync if args.action == "copy" else restore
            result = op(rows, args.directory, client, bucket)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except MirrorError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Could not complete media operation")
