"""Observation-only Linux gate. No process or systemd launch path."""
import fcntl
import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def host_lock(state_dir):
    """The operator must use one stable, private directory per host identity."""
    state_dir = Path(state_dir)
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError("supervisor state directory must be private")
        fd = os.open("supervisor.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                yield True
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def observe(ownership, controls):
    """Self-reported control flags cannot enable unattended execution."""
    if ownership == "verified-active":
        return "reattach"
    if ownership != "free":
        return "reconcile"
    return "observation-only"
