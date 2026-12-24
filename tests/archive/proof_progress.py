"""Local-only checkpoints for the private image, listing and subscription probes."""

import fcntl
import hashlib
import os
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def validate(token):
    require(re.fullmatch(r"[1-9][0-9]{0,8}:[0-9a-f]{64}", token), "Invalid progress marker")


@contextmanager
def cursor_file(folder, kind):
    # One writer. The local marker contains a count and a digest, no filenames.
    require(folder.resolve() == folder, "Unsafe proof directory")
    require(kind in {"original", "webp", "pages", "subscriptions"}, "Unknown progress kind")
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / (kind + ".progress")
    fd = os.open(folder, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        require(
            info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0, "Private proof folder required"
        )
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        token = None
        if path.is_symlink() or path.exists():
            meta = path.lstat()
            require(
                stat.S_ISREG(meta.st_mode)
                and meta.st_nlink == 1
                and meta.st_size <= 80
                and meta.st_uid == os.geteuid()
                and meta.st_mode & 0o077 == 0,
                "Unsafe progress file",
            )
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "r", encoding="ascii") as f:
                token = f.read(81)
            validate(token)

        def record(value):
            validate(value)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                try:
                    tmp.write(value.encode("ascii"))
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, path)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)

        yield token, record
        path.unlink(missing_ok=True)
    finally:
        os.close(fd)


def continued_readback(argv, script, folder, kind, final_prefix):
    with cursor_file(folder, kind) as (prior, record):
        digest = hashlib.sha256(script).hexdigest()
        flags = " --proof-code " + digest
        if prior is not None:
            flags += " --prior " + prior
        done = False
        with subprocess.Popen(argv(flags), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            try:
                process.stdin.write(script)
                process.stdin.close()
                for raw in process.stdout:
                    line = raw.decode("utf-8").rstrip("\n")
                    if line.startswith("Progress "):
                        record(line.removeprefix("Progress "))
                    else:
                        print(line, flush=True)
                        done = line.startswith(final_prefix)
            except BaseException:
                process.terminate()
                raise
            require(
                process.wait() == 0 and done,
                "Interrupted proof. Use the same --resume command to continue.",
            )
