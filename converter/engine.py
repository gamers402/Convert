"""Works out what a file is, what it can become, and does it safely.

Results are built in a temporary folder and only moved into place once they are
finished, so a failed or cancelled job never leaves half a file, and an existing
file is never overwritten.
"""

from __future__ import annotations

import shutil
import tempfile
import threading
import uuid
from pathlib import Path
from collections.abc import Callable

from . import archives, data, documents, fonts, images, media
from .core import Cancelled, CancelToken, ConvertError, Job

BACKENDS = (images, media, documents, data, archives, fonts)

ALIASES = {
    "jpeg": "jpg", "jpe": "jpg", "jfif": "jpg", "mpo": "jpg", "tif": "tiff", "heif": "heic", "hif": "heic",
    "dib": "bmp", "pnm": "ppm", "rgb": "sgi", "bw": "sgi", "j2k": "jp2", "jpx": "jp2", "jpf": "jp2",
    "j2c": "jp2", "sun": "ras", "fit": "fits",
    "mpeg": "mpg", "mpe": "mpg", "m2v": "mpg", "mts": "m2ts", "qt": "mov", "oga": "ogg", "aif": "aiff",
    "aifc": "aiff", "ram": "ra", "dff": "wav",
    "markdown": "md", "mdown": "md", "mkd": "md", "htm": "html", "xhtml": "html", "text": "txt", "log": "txt",
    "latex": "tex", "asciidoc": "adoc", "mediawiki": "wiki", "docm": "docx", "dotx": "docx", "ott": "odt",
    "pptm": "pptx", "ppsx": "pptx", "pps": "ppt", "dot": "doc", "oxps": "xps", "prc": "mobi",
    "yml": "yaml", "ndjson": "jsonl", "xlsm": "xlsx", "xltx": "xlsx", "tab": "tsv",
    "tgz": "tar.gz", "tbz2": "tar.bz2", "tbz": "tar.bz2", "txz": "tar.xz", "tzst": "tar.zst", "lha": "lzh",
}  # fmt: skip

_reserved: set[Path] = set()
_place_lock = threading.Lock()


def split_name(path: Path) -> tuple[str, str]:
    """("holiday", "jpg") for holiday.JPEG, and ("backup", "tar.gz") for backup.tgz."""
    name = path.name
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        return name, ""
    ext = ext.lower()
    if stem.lower().endswith(".tar") and ext in {"gz", "bz2", "xz", "zst"}:
        return stem[:-4], f"tar.{ext}"
    return stem, ALIASES.get(ext, ext)


def backend_for(ext: str):
    return next((b for b in BACKENDS if ext in b.INPUTS), None)


def is_supported(path: Path) -> bool:
    return backend_for(split_name(path)[1]) is not None


def targets_for(path: Path) -> dict[str, list[str]]:
    """What a file can become, grouped for the menu. Empty when it isn't supported."""
    ext = split_name(path)[1]
    backend = backend_for(ext)
    if not backend:
        return {}
    try:
        groups = backend.targets(ext, path)
    except OSError:
        return {}
    return {name: names for name, names in groups.items() if names}


def convert(
    src: Path,
    target: str,
    folder: Path | None = None,
    quality: str = "balanced",
    cancel: CancelToken | None = None,
    on_progress: Callable[[float], None] = lambda fraction: None,
) -> Path:
    """Convert one file and return the finished file, or folder if there are several."""
    src = Path(src).resolve()
    folder = Path(folder).resolve() if folder else src.parent
    cancel = cancel or CancelToken()
    cancel.check()
    if not src.is_file():
        raise ConvertError("This file isn't there anymore.")
    if not any(target in names for names in targets_for(src).values()):
        raise ConvertError(f"Can't turn {split_name(src)[1].upper() or 'this file'} into {target.upper()}.")

    stem, ext = split_name(src)
    suffix = "" if target == "folder" else f".{target}"
    # Not tempfile: on Windows it locks the folder down, and results would inherit that.
    stage = folder / f".convert-{uuid.uuid4().hex[:12]}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        stage.mkdir()
    except OSError as error:
        raise ConvertError("Can't save there. Try another folder.", str(error)) from error
    name = reserve(folder, stem, suffix)
    scratch = Path(tempfile.mkdtemp(prefix="convert-"))
    try:
        job = Job(src, ext, target, stage / f"{name}{suffix}", scratch, quality, cancel, on_progress)
        backend_for(ext).convert(job)
        cancel.check()
        made = [p for p in stage.iterdir() if p.is_dir() or p.stat().st_size]
        if not made:
            raise ConvertError("Nothing came out of that one. The file may be empty or damaged.")
        placed = {p.name: place(p, folder) for p in made}
        return placed.get(f"{name}{suffix}") or placed.get(name) or next(iter(placed.values()))
    except (ConvertError, Cancelled):
        raise
    except MemoryError as error:
        raise ConvertError("This file is too big to fit in memory.") from error
    except OSError as error:
        if getattr(error, "winerror", None) == 112 or error.errno == 28:
            raise ConvertError("The disk is full.") from error
        raise ConvertError(f"Something went wrong: {error}", repr(error)) from error
    except Exception as error:
        cancel.check()
        raise ConvertError(f"Something went wrong: {error}", repr(error)) from error
    finally:
        with _place_lock:
            _reserved.discard(folder / f"{name}{suffix}")
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(scratch, ignore_errors=True)


def reserve(folder: Path, stem: str, suffix: str) -> str:
    """Pick a name nothing else has, including jobs that are still running."""
    with _place_lock:
        number = 0
        while True:
            name = f"{stem} ({number})" if number else stem
            wanted = folder / f"{name}{suffix}"
            taken = wanted.exists() or wanted in _reserved
            if suffix[1:] in documents.LINKS_PICTURES:
                taken = taken or (folder / f"{name}_media").exists()
            if not taken:
                _reserved.add(wanted)
                return name
            number += 1


def place(made: Path, folder: Path) -> Path:
    with _place_lock:
        final = folder / made.name
        number = 1
        while final.exists():
            stem, suffix = (made.name, "") if made.is_dir() else (made.stem, made.suffix)
            final = folder / f"{stem} ({number}){suffix}"
            number += 1
        return made.rename(final)
