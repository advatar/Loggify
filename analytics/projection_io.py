"""Local projection files. Operators control the enclosing directory tree."""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import stat


@contextmanager
def input_file(path: Path):
    # NONBLOCK lets fstat reject a FIFO without waiting for its writer.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 512 * 1024**2:
            raise ValueError("expected a regular projection file of at most 512 MiB")
        yield stream


@contextmanager
def publish(path: Path, binary=True):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temp = ".loggify-" + secrets.token_hex(16)
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb" if binary else "w", encoding=None if binary else "utf-8") as stream:
                yield stream
            # Atomic publication fails if the destination already exists.
            os.link(temp, path.name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            os.unlink(temp, dir_fd=directory)
    finally:
        os.close(directory)
