"""One hxlab run at a time: stack and build share persistent worktrees."""
import contextlib
import fcntl

from hxlab import paths
from hxlab.cli import UserError


@contextlib.contextmanager
def locked():
    f = open(paths.data_dir() / "lock", "w")
    try:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UserError("another hxlab run is active (sync, stack, build or up); try again when it finishes")
        yield
    finally:
        f.close()
