"""Exercise the S3 client over loopback only, without credentials or cloud resources."""

from contextlib import closing, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import os, re
from pathlib import Path
import tempfile
from threading import Thread
from unittest.mock import patch
from mirror import read_manifest, restore, sync


class Endpoint(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status, data=b""):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self):
        if not re.fullmatch(r"/local-test/sha256/[a-f0-9]{2}/[a-f0-9]{64}", self.path):
            return self.reply(400)
        if self.headers.get("If-None-Match") != "*":
            return self.reply(400)
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if sha256(data).hexdigest() != self.path.split("/")[-1]:
            return self.reply(400)
        if self.path in self.server.data:
            return self.reply(412, b"<Error><Code>PreconditionFailed</Code></Error>")
        self.server.data[self.path] = data
        self.reply(200)

    def do_GET(self):
        if self.path not in self.server.data:
            return self.reply(404)
        self.reply(200, self.server.data[self.path])


@contextmanager
def fake():
    with patch.dict(
        os.environ,
        {
            "AWS_CONFIG_FILE": os.devnull,
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
            "NO_PROXY": "*",
        },
        clear=True,
    ):
        import boto3
        from botocore.config import Config

        with HTTPServer(("127.0.0.1", 0), Endpoint) as server:
            server.data = {}
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                client = boto3.client(
                    "s3",
                    endpoint_url=f"http://127.0.0.1:{server.server_port}",
                    region_name="auto",
                    aws_access_key_id="loopback",
                    aws_secret_access_key="test-only",
                    config=Config(
                        signature_version="s3v4",
                        proxies={},
                        s3={"addressing_style": "path"},
                        retries={"total_max_attempts": 1},
                        connect_timeout=2,
                        read_timeout=5,
                        request_checksum_calculation="when_required",
                        response_checksum_validation="when_required",
                    ),
                )
                with closing(client):
                    yield client
            finally:
                server.shutdown()
                thread.join()


def check():
    base = Path(__file__).resolve().parents[2] / ".local/dev"
    rows = read_manifest(base / "media.tsv")
    source = base / "sample/payload"
    with fake() as client, tempfile.TemporaryDirectory() as tmp:
        first = sync(rows, source, client, "local-test")
        again = sync(rows, source, client, "local-test")
        assert first["created"] == again["exists"] == first["objects"]
        target = Path(tmp) / "recovered"
        assert restore(rows, target, client, "local-test")["restored"] == len(rows)
        for key in rows:
            assert (source / key).read_bytes() == (target / key).read_bytes()
        print("Offline S3 conditional PUT + GET, repeat + byte-identical restore OK", first)


if __name__ == "__main__":
    check()
