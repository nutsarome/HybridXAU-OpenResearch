"""Append one UTF-8 work entry to the shared project handoff. Standard library only."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

HANDOFF = Path(__file__).resolve().parents[1] / "AI_HANDOFF.md"
MARKER = "## บันทึกการทำงานร่วมกัน"
PHASES = ("START", "UPDATE", "BLOCKED", "DONE")


@contextmanager
def exclusive(file):
    # All writers use the same first-byte lock while seeking the current end.
    file.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(file, fcntl.LOCK_UN)


def append_entry(path, stage, agent, work, checks, next_step):
    fields = [" ".join(s.split()) for s in (agent, work, checks, next_step)]
    if not all(fields) or stage not in PHASES:
        raise ValueError("Specify stage, agent, work, verification and next step")
    agent, work, checks, next_step = fields
    with path.open("r+b", buffering=0) as file, exclusive(file):
        current = file.read().decode("utf-8")
        if MARKER not in current.splitlines():
            raise ValueError("Missing work log in AI_HANDOFF.md")
        now = datetime.now(timezone(timedelta(hours=7))).isoformat(
            sep=" ", timespec="seconds"
        )
        heading = f"### {now} · {agent} · {stage}"
        entry = (
            f"\n\n{heading}\n\n- งาน — {work}\n"
            f"- หลักฐาน — {checks}\n- ต่อไป — {next_step}\n"
        ).encode("utf-8")
        file.seek(0, os.SEEK_END)
        if file.write(entry) != len(entry):
            raise OSError("Incomplete log entry")
        os.fsync(file.fileno())
        return heading


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=PHASES)
    for name in ("agent", "work", "checks", "next_step"):
        parser.add_argument(name)
    args = parser.parse_args()
    heading = append_entry(HANDOFF, **vars(args))
    print(heading)


if __name__ == "__main__":
    main()
