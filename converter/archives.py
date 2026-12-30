"""Archives: unpack with 7-Zip, then pack again as something else."""

from __future__ import annotations

import os
import re
import tarfile
from pathlib import Path

from .core import ConvertError, Job, run, tool

TARS = {"tar": "w", "tar.gz": "w:gz", "tar.bz2": "w:bz2", "tar.xz": "w:xz"}
COMICS = {"cbr", "cb7"}
INPUTS = (
    {"zip", "7z", "rar", "iso", "cab", "arj", "lzh", "wim", "tar.zst", "gz", "bz2", "xz", "zst", "jar"}
    | set(TARS)
    | COMICS
)


def targets(ext: str, path: Path) -> dict[str, list[str]]:
    popular = ["folder", "zip", "7z", "tar.gz", "tar", "tar.xz", "tar.bz2"]
    if ext in COMICS:
        popular.insert(0, "cbz")
    return {"Popular": [t for t in popular if t != ext]}


def convert(job: Job):
    if job.target == "folder":
        files = job.out
        files.mkdir()
    else:
        files = job.scratch / "files"
    unpack(job, job.src, files, 0.0, 0.5 if job.target != "folder" else 1.0)
    inner = list(files.iterdir())
    if job.ext.startswith("tar.") and len(inner) == 1 and tarfile.is_tarfile(inner[0]):
        # 7-Zip peels one layer at a time: a .tar.gz first turns into a .tar
        tar = inner[0].rename(job.scratch / "inner.tar")
        unpack(job, tar, files, 0.3, 0.2)
    if job.target == "folder":
        return
    if job.target in TARS:
        with tarfile.open(job.out, TARS[job.target]) as tar:
            for entry in sorted(files.iterdir()):
                tar.add(entry, entry.name, filter=lambda info: job.cancel.check() or info)
        return
    kind = "zip" if job.target == "cbz" else job.target
    level = f"-mx={job.pick(9, 5, 5)}"
    seven_zip(job, ["a", f"-t{kind}", level, job.out, "." + os.sep + "*"], 0.5, 0.5, files)


def unpack(job: Job, archive: Path, into: Path, start: float, share: float):
    # An empty -p makes a locked archive fail instead of waiting for someone to type.
    seven_zip(job, ["x", "-y", "-p", f"-o{into}", "--", archive], start, share)


def seven_zip(job: Job, args: list, start: float, share: float, cwd: Path | None = None):
    def on_line(line: str) -> bool:
        match = re.match(r"\s*(\d+)%", line)
        if match:
            job.progress(start + share * int(match[1]) / 100)
        return bool(match)

    try:
        run([tool("7zz"), *args[:1], "-bso0", "-bsp1", *args[1:]], job.cancel, on_line, cwd)
    except ConvertError as error:
        if "password" in error.details.lower():
            raise ConvertError("This archive is locked with a password.", error.details) from None
        raise ConvertError("Couldn't read this archive. It may be damaged.", error.details) from None
