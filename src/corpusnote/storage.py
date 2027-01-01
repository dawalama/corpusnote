"""Filesystem operations shared by pages, migrations and the compiler."""

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .errors import RejectedWrite


@contextmanager
def locked(root: Path):
    """Serialize cooperating writers, including other Python processes."""
    if root.is_symlink():
        raise RejectedWrite("symlink_escape")
    if os.name == "nt":
        import msvcrt

        path = root / ".corpusnote.lock"
        if path.is_symlink():
            raise RejectedWrite("symlink_escape")
        with path.open("a+b") as handle:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def atomic_write(path: Path, text: str, *, exclusive: bool = False) -> None:
    """Publish a complete 0600 file. Exclusive publication never replaces a file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        try:
            stream = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        except BaseException:
            os.close(fd)
            raise
        with stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            os.link(tmp, path)
        else:
            os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
