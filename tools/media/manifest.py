"""Validate a private Postgres COPY manifest without loading any credentials."""

import hashlib
import os
from pathlib import Path
import re

MAX = 64 * 1024 * 1024
EDITOR_MAX = 24 * 1024 * 1024


class MirrorError(Exception):
    pass


def read_manifest(path: Path):
    entries = {}
    sizes = {}
    with path.open(encoding="ascii") as f:
        for line in f:
            match = re.fullmatch(
                r"([0-9a-f]{64}-(?:full|thumb|wp))\t([0-9a-f]{64})\t([1-9][0-9]{0,7})\n?", line
            )
            if not match:
                raise MirrorError("Invalid media manifest record")
            name, hash_value, length = match.groups()
            length = int(length)
            legacy = name.endswith("-wp")
            if legacy and name != hash_value + "-wp":
                raise MirrorError("Legacy content must use its exact digest")
            if (
                name in entries
                or length > (MAX if legacy else EDITOR_MAX)
                or sizes.setdefault(hash_value, length) != length
            ):
                raise MirrorError("Manifest contains a duplicate or contradictory record")
            entries[name] = (hash_value, length)
    if not entries:
        raise MirrorError("No media in manifest")
    return entries


def read_object(folder: Path, name: str, sha: str, size: int):
    if not re.fullmatch(r"[0-9a-f]{64}-(?:wp|full|thumb)", name) or not 0 < size <= MAX:
        raise MirrorError("Invalid object key or length")
    file = folder / name
    if name.endswith("-wp") and not file.is_symlink() and not file.exists():
        file = folder / "wp" / name[:2] / name
    if (
        file.is_symlink()
        or not file.is_file()
        or file.stat().st_size != size
        or file.resolve() != folder.resolve() / file.relative_to(folder)
    ):
        raise MirrorError("Input file unavailable or unexpected length")
    with file.open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise MirrorError("Local checksum mismatch")
    return data


def destination(new_dir: Path):
    try:
        new_dir.mkdir(mode=0o700, parents=False, exist_ok=False)
    except OSError:
        raise MirrorError("Restore requires a new, empty directory") from None
    return new_dir


def write_new(file: Path, data: bytes):
    fd = os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
