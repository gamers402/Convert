"""Fonts: desktop fonts to web fonts and back."""

from __future__ import annotations

from pathlib import Path

from .core import ConvertError, Job

INPUTS = {"ttf", "otf", "woff", "woff2"}


def targets(ext: str, path: Path) -> dict[str, list[str]]:
    # ttf and otf store their curves differently, so a web font only unpacks to its own kind.
    desktop = []
    if ext in {"woff", "woff2"}:
        with open(path, "rb") as file:
            desktop = ["otf" if file.read(8)[4:] == b"OTTO" else "ttf"]
    return {"Popular": desktop + [t for t in ("woff2", "woff") if t != ext]}


def convert(job: Job):
    from fontTools.ttLib import TTFont, TTLibError

    try:
        with TTFont(job.src) as font:
            font.flavor = job.target if job.target.startswith("woff") else None
            font.save(job.out)
    except TTLibError as error:
        raise ConvertError("Couldn't read this font. It may be damaged.", str(error)) from error
