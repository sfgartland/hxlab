"""Read the probe's local log, and record feedback notes into it."""
import json
import os
import time
from typing import Iterator

from hxlab import paths, switch

_skipped = 0


def events(since: int | None = None) -> Iterator[dict]:
    global _skipped
    _skipped = 0
    for f in sorted(paths.log_dir().glob("*.jsonl")):
        for line in f.read_text(errors="replace").splitlines():
            e = _parse(line)
            if e is None:
                continue
            if since is None or e.get("t", 0) >= since:
                yield e


def _parse(line: str) -> dict | None:
    """Parse one log line; a crash can leave a partial event with the next one glued on after it."""
    global _skipped
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        pass
    _skipped += 1
    start = line.rfind('{"t":', 1)
    if start > 0:
        try:
            return json.loads(line[start:])
        except json.JSONDecodeError:
            pass
    return None


def skipped_lines() -> int:
    return _skipped


def append(event: dict) -> None:
    path = paths.log_dir() / time.strftime("%Y-%m.jsonl", time.gmtime())  # UTC, like the probe
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (json.dumps(event) + "\n").encode())  # one write per line
    finally:
        os.close(fd)


def feedback(text: str) -> dict:
    cur = switch.current()
    e = {"t": int(time.time()), "ev": "feedback", "ch": cur.parent.name if cur else "",
         "b": cur.name if cur else "", "text": text}
    append(e)
    return e
