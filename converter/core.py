"""Shared pieces every converter uses: the job object, errors and process running."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import threading
import zipfile
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable

IS_WINDOWS = sys.platform == "win32"
QUALITIES = ("small", "balanced", "best")


class ConvertError(Exception):
    """A failure with a message that is meant to be read by a person."""

    def __init__(self, message: str, details: str = ""):
        super().__init__(message)
        self.details = details


class Cancelled(Exception):
    pass


class CancelToken:
    """Lets the window stop a job, including the external program it is waiting on."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = False
        self._procs: set[subprocess.Popen] = set()

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self):
        with self._lock:
            self._cancelled = True
            for proc in self._procs:
                proc.kill()

    def check(self):
        if self._cancelled:
            raise Cancelled()

    def attach(self, proc: subprocess.Popen):
        with self._lock:
            self._procs.add(proc)
            if self._cancelled:
                proc.kill()

    def detach(self, proc: subprocess.Popen):
        with self._lock:
            self._procs.discard(proc)


@dataclass
class Job:
    src: Path
    ext: str  # canonical type of the source, e.g. "jpg"
    target: str  # canonical type to produce, e.g. "png"
    out: Path  # where the result goes; siblings of this path are kept too
    scratch: Path  # thrown away afterwards
    quality: str = "balanced"
    cancel: CancelToken = field(default_factory=CancelToken)
    on_progress: Callable[[float], None] = lambda fraction: None

    def pick(self, small, balanced, best):
        return {"small": small, "balanced": balanced, "best": best}[self.quality]

    def progress(self, fraction: float):
        self.cancel.check()
        self.on_progress(max(0.0, min(1.0, fraction)))

    def pages_dir(self) -> Path:
        """Folder for results that turn into several files, like PDF pages."""
        folder = self.out.with_name(self.out.name[: -len(self.target) - 1])
        folder.mkdir(exist_ok=True)
        return folder


# --- external tools ---------------------------------------------------------

_WHEEL_BINARIES = {
    "ffmpeg": ("imageio_ffmpeg", "binaries/ffmpeg-*"),
    "pandoc": ("pypandoc", "files/pandoc*"),
    "7zz": ("py7zz", "bin/7zz*"),
}


def wheel_binary(name: str) -> Path:
    """Find a tool inside the installed Python package that ships it."""
    package, pattern = _WHEEL_BINARIES[name]
    spec = importlib.util.find_spec(package)
    if spec and spec.origin:
        for path in sorted(Path(spec.origin).parent.glob(pattern)):
            if path.suffix == ".exe" or not IS_WINDOWS:
                return path
    raise ConvertError(f"{name} is missing. Reinstalling the app should fix it.")


def tool(name: str) -> str:
    if getattr(sys, "frozen", False):
        return str(Path(sys._MEIPASS) / "bin" / (name + (".exe" if IS_WINDOWS else "")))
    return str(wheel_binary(name))


def run(
    cmd: list,
    cancel: CancelToken,
    on_line: Callable[[str], bool] | None = None,
    cwd: Path | None = None,
    check: bool = True,
) -> str:
    """Run a program without flashing a console window and return what it printed.

    on_line gets each line of output; returning True keeps the line out of the log.
    """
    env = None
    if getattr(sys, "frozen", False) and not IS_WINDOWS:
        # PyInstaller points this at its own libraries, which breaks system programs.
        env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
    proc = subprocess.Popen(
        [str(part) for part in cmd],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=cwd,
        env=env,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0,
    )
    cancel.attach(proc)
    log: deque[str] = deque(maxlen=400)
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if on_line and on_line(line):
                continue
            log.append(line)
        code = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        cancel.detach(proc)
    cancel.check()
    text = "\n".join(log).strip()
    if check and code != 0:
        lines = [line for line in text.splitlines() if line.strip()]
        raise ConvertError(lines[-1] if lines else f"{Path(str(cmd[0])).stem} failed ({code})", text)
    return text


# --- file helpers -----------------------------------------------------------


def check_office_file(path: Path):
    """Modern Office files are zip files inside. Locked ones and mislabelled old ones aren't."""
    if zipfile.is_zipfile(path):
        return
    with open(path, "rb") as file:
        if file.read(4) == b"\xd0\xcf\x11\xe0":
            raise ConvertError("This file is locked with a password, or is an older format with the wrong name.")
    raise ConvertError("Couldn't read this file. It may be damaged.")


def read_text(path: Path) -> str:
    """Read a text file that could be in any of the encodings Windows programs use."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")
