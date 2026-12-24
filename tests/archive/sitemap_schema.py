"""Optional offline XSD check for the loopback sitemap rehearsal."""

import subprocess
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

# Exact bytes of the sitemaps.org 0.9 and Google News 0.9, Image/Video 1.1 schemas.
# The schemas themselves are local inputs, never copied into the repository.
DIGESTS = {
    "siteindex": "68d166ae92a07d5e8dbb0290d28c74aba24d896b721c0d3b1cee78c6aee9781e",
    "sitemap": "fbec77e84467050d5667394a57cc5cdfe1239d80aca1d61e9e0827173c3d9df9",
    "sitemap-news": "550ff18ef2b38c2847363c57c0cbd060d7635d07a09b0402e530db40d6aff928",
    "sitemap-image": "ad08899ba146cd61bf4c8d860653d9176d626123dc3e5c1155ec2522c5b5326f",
    "sitemap-video": "1c9efc3a4ac8f1e893367c294bcda5864d3e8e4491cca4386b8dcbffd33a0006",
}


def empty_news(path, body):
    # The generic URL set schema requires one URL. Google explicitly allows
    # an empty news sitemap after expiry. verify_index also checks the clock.
    if path != "/news-sitemap.xml":
        return False
    root = ET.fromstring(body)
    return (
        root.tag == "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset"
        and not len(root)
        and not (root.text or "").strip()
        and set(root.attrib) <= {"{http://www.w3.org/2001/XMLSchema-instance}schemaLocation"}
    )


@contextmanager
def schemas(folder):
    if folder is None:
        yield None
        return
    with TemporaryDirectory(prefix="sitemap-xsd-") as temp:
        imports = ['<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">']
        for name, digest in DIGESTS.items():
            filename = name + ".xsd"
            raw = (folder / filename).read_bytes()
            if sha256(raw).hexdigest() != digest:
                raise ValueError("Unexpected schema checksum for " + filename)
            (Path(temp) / filename).write_bytes(raw)
            if name != "siteindex":
                ns = ET.fromstring(raw).attrib["targetNamespace"]
                imports.append(f'<xs:import namespace="{ns}" schemaLocation="{filename}"/>')
        (Path(temp) / "urlset.xsd").write_text("\n".join(imports) + "\n</xs:schema>")

        def validate(path, body):
            if any(token in body for token in (b"<!DOCTYPE", b"<!ENTITY", b"\0")):
                raise ValueError("Unexpected XML declaration in " + path)
            if empty_news(path, body):
                print("Empty news sitemap checked separately from XSD")
                return
            schema = "siteindex.xsd" if path == "/sitemap_index.xml" else "urlset.xsd"
            result = subprocess.run(
                ["xmllint", "--nonet", "--noout", "--schema", schema, "-"],
                cwd=temp,
                input=body,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
            )
            if result.returncode:
                raise ValueError(f"XSD check failed for {path} (exit {result.returncode})")

        yield validate
