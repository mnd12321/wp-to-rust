"""Cold placement requires a reviewed hash list, a separate restored copy and a live destination check."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from ingest import HEX, check_bytes
from target import TransferError


def read_exact(root, relative, size):
    # Restrict reads to an explicit snapshot or restore tree; never follow links.
    path = root / relative
    if (
        root.is_symlink()
        or path.absolute() != path.resolve()
        or not path.is_relative_to(root)
        or any(part in (".", "..") or part.startswith(".") for part in Path(relative).parts)
        or not path.is_file()
        or path.stat().st_size != size
    ):
        raise TransferError("Snapshot member unavailable or invalid")
    with path.open("rb") as source:
        return source.read(size + 1)


@dataclass(frozen=True)
class Approval:
    digests: frozenset
    receipt: str
    restored: Path

    @classmethod
    def read(cls, manifest, stamp, restored):
        if (
            manifest.name != "archive-approval.json"
            or not manifest.is_file()
            or manifest.resolve() != manifest.absolute()
            or not restored.is_dir()
            or restored.resolve() != restored.absolute()
            or not HEX.fullmatch(stamp)
        ):
            raise TransferError("Missing archived-media recovery evidence")
        body = manifest.read_bytes()
        data = json.loads(body)
        if (
            set(data) != {"catalog", "digests", "verified_independent_backup"}
            or data["catalog"] != stamp
            or data["verified_independent_backup"] is not True
            or not isinstance(data["digests"], list)
            or not data["digests"]
            or any(not isinstance(k, str) or not HEX.fullmatch(k) for k in data["digests"])
            or len(set(data["digests"])) != len(data["digests"])
        ):
            raise TransferError("Recovery evidence is incomplete or outdated")
        return cls(frozenset(data["digests"]), hashlib.sha256(body).hexdigest(), restored)

    def permits(self, r, receipt):
        return (
            r.digest in self.digests and r.action in ("review", "original") and self.receipt == receipt
        )

    def prove(self, r, source):
        if r.digest not in self.digests:
            return None
        if not self.permits(r, self.receipt):
            raise TransferError("At least one active reference needs these bytes on disk")
        # The caller supplies an exported snapshot which has been restored and
        # independently verified. The Rust receiver additionally verifies its read-only mount.
        backup = read_exact(self.restored, r.digest + "-wp", r.size)
        check_bytes(r, backup)
        check_bytes(r, source(r))
        return self.receipt
